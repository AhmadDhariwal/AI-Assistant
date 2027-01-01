"""Real OpenAI Codex CLI adapter using documented ``codex exec --json`` flags.

Kept strictly **blocked by default** until:
1. Codex CLI is installed via explicit owner approval.
2. ``AGENT-ISO-01`` and ``AGENT-ISO-02`` AND per-AppContainer-SID WFP network rules
   pass (``AgentIsolationAttestation.real_codex_eligible == True``).
3. ``allow_real_execution=True`` is explicitly enabled alongside a running ``CodexApiBroker``.

Never passes ``OPENAI_API_KEY`` or ``LOCAL_API_TOKEN`` to child processes.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from pathlib import Path
from time import monotonic
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from ai_assistant.coding.boundary import (
    IsolatedWorkspaceGuard,
    build_minimal_child_env,
    enforce_os_isolation_gate,
    run_bounded_process,
)
from ai_assistant.coding.broker import CodexApiBroker
from ai_assistant.coding.contracts import (
    MAX_SUMMARY_CHARS,
    CodingAgentCapabilities,
    CodingAgentDiscovery,
    CodingAgentError,
    CodingExecutionTelemetry,
    CodingTaskRequest,
    CodingTaskResult,
)
from ai_assistant.coding.discovery import discover_coding_agents, validate_agent_executable
from ai_assistant.coding.isolation import AgentIsolationAttestation
from ai_assistant.coding.verification import compute_proposed_changes, snapshot_workspace
from ai_assistant.llm.privacy import contains_credential

CODEX_AGENT_ID = "codex"
CODEX_DEFAULT_MODEL = "gpt-6-luna"
MAX_JSONL_EVENTS = 2048


class CodexUsage(BaseModel):
    """Normalized token usage reported by Codex CLI JSONL ``turn.completed`` events."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    input_tokens: int = Field(default=0, ge=0)
    cached_input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    reasoning_tokens: int = Field(default=0, ge=0)
    turns_completed: int = Field(default=0, ge=0)


class CodexParsedStream(BaseModel):
    """Bounded structured parse result for ``codex exec --json`` stdout."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    thread_id: str | None = None
    final_message: str = Field(default="", max_length=MAX_SUMMARY_CHARS)
    usage: CodexUsage = Field(default_factory=CodexUsage)
    event_count: int = Field(default=0, ge=0)
    malformed_lines: int = Field(default=0, ge=0)
    error_code: str | None = None
    error_message: str = ""


def _classify_codex_error(message: str) -> str:
    lower = message.lower()
    if "401" in lower or "auth" in lower or "unauthorized" in lower or "api key" in lower:
        return "CODEX_AUTH_FAILED"
    if "429" in lower or "rate limit" in lower or "request_cap" in lower:
        return "CODEX_RATE_LIMITED"
    if "402" in lower or "budget" in lower or "spend cap" in lower:
        return "CODEX_BUDGET_DENIED"
    if "stop_active" in lower or "emergency stop" in lower:
        return "STOP_ACTIVE"
    return "CODEX_TURN_FAILED"


_DISABLED_CODEX_FEATURES: tuple[str, ...] = (
    "apps",
    "browser_use",
    "browser_use_external",
    "browser_use_full_cdp_access",
    "browser_annotation_api",
    "computer_use",
    "code_mode_host",
    "daemon_auto_start",
    "daemon_updates",
    "system_proxy_fallback",
    "unbounded_connection_retries",
    "view_image",
    "sleep_tool",
    "tool_suggest",
    "skill_mcp_dependency_install",
)


def build_codex_exec_command(
    *,
    workspace_dir: Path,
    last_message_path: Path,
    model: str,
    broker_base_url: str,
    max_output_tokens: int,
    instruction: str,
    sandbox_mode: Literal["read-only", "workspace-write"] = "workspace-write",
    external_os_sandbox_verified: bool = False,
) -> tuple[str, ...]:
    """Construct validated argument array verified against ``codex-cli 0.179.0``.

    ``external_os_sandbox_verified=True`` MUST only be set when running inside the
    verified external ``CodexLpacSandbox`` kernel container; it switches Codex's inner
    Windows sandbox flag to ``--dangerously-bypass-approvals-and-sandbox`` so in-process
    ``apply_patch`` works without MSI PowerShell 7 or elevated sandbox helpers.
    """
    if not instruction or any(ord(ch) < 32 and ch not in "\n\t" for ch in instruction):
        raise CodingAgentError("INVALID_ARGUMENT", "Instruction contains invalid control chars.")
    if contains_credential(instruction):
        raise CodingAgentError("CREDENTIAL_DATA_DENIED", "Credential rejected in instruction.")
    if not model or any(ch.isspace() or ch in '";|&' for ch in model):
        raise CodingAgentError("INVALID_ARGUMENT", "Invalid model identifier.")
    if not broker_base_url.startswith("http://127.0.0.1:"):
        raise CodingAgentError("ENDPOINT_DENIED", "Broker base URL must be loopback 127.0.0.1.")
    if not 64 <= max_output_tokens <= 4096:
        raise CodingAgentError("LIMITS_DENIED", "max_output_tokens out of approved bounds.")
    # Note: codex-cli 0.179.0 places `-a never` on the root command (not under `exec`)
    # and rejects `-c model_max_output_tokens=...`; output-token capping is enforced
    # authoritatively server-side by CodexApiBroker on every forwarded POST.
    disable_args: list[str] = []
    for feature in _DISABLED_CODEX_FEATURES:
        disable_args.extend(("--disable", feature))
    sandbox_args: tuple[str, ...] = (
        ("--dangerously-bypass-approvals-and-sandbox",)
        if external_os_sandbox_verified
        else ("--sandbox", sandbox_mode)
    )
    return (
        "-a",
        "never",
        "exec",
        "--json",
        "--ephemeral",
        "--ignore-user-config",
        "--ignore-rules",
        "--no-subagents",
        *disable_args,
        "--color",
        "never",
        "--skip-git-repo-check",
        *sandbox_args,
        "-C",
        str(workspace_dir),
        "-m",
        model,
        "-o",
        str(last_message_path),
        "-c",
        'approval_policy="never"',
        "-c",
        'model_provider="assistant_broker"',
        "-c",
        'model_providers.assistant_broker.name="AssistantBroker"',
        "-c",
        f'model_providers.assistant_broker.base_url="{broker_base_url}"',
        "-c",
        'model_providers.assistant_broker.wire_api="responses"',
        "-c",
        'model_providers.assistant_broker.env_key="CODEX_API_KEY"',
        "-c",
        "model_providers.assistant_broker.request_max_retries=0",
        "-c",
        "model_providers.assistant_broker.stream_max_retries=0",
        "-c",
        "model_providers.assistant_broker.supports_websockets=false",
        "--",
        instruction,
    )


def parse_codex_jsonl_stream(
    raw_stdout: bytes,
    *,
    max_events: int = MAX_JSONL_EVENTS,
) -> CodexParsedStream:
    """Parse bounded JSONL event output from ``codex exec --json``."""
    text = raw_stdout.decode("utf-8", errors="replace")
    thread_id: str | None = None
    final_msg = ""
    inp = cached = out = reasoning = turns = 0
    event_count = 0
    malformed = 0
    error_code: str | None = None
    error_message = ""

    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if event_count >= max_events:
            error_code = error_code or "CODEX_EVENT_LIMIT"
            break
        try:
            evt: Any = json.loads(stripped)
        except json.JSONDecodeError:
            malformed += 1
            continue
        if not isinstance(evt, dict):
            malformed += 1
            continue
        event_count += 1
        evt_type = evt.get("type")
        if evt_type == "thread.started" and isinstance(evt.get("thread_id"), str):
            thread_id = evt["thread_id"][:128]
        elif evt_type == "item.completed":
            item = evt.get("item")
            if isinstance(item, dict) and item.get("type") in {"agent_message", "message"}:
                msg_text = item.get("text")
                if isinstance(msg_text, str):
                    final_msg = msg_text
        elif evt_type == "turn.completed":
            turns += 1
            usage = evt.get("usage")
            if isinstance(usage, dict):
                inp += max(int(usage.get("input_tokens") or 0), 0)
                cached += max(int(usage.get("cached_input_tokens") or 0), 0)
                out += max(int(usage.get("output_tokens") or 0), 0)
                reasoning += max(
                    int(usage.get("reasoning_output_tokens") or usage.get("reasoning_tokens") or 0),
                    0,
                )
        elif evt_type in {"turn.failed", "error"}:
            err_obj = evt.get("error")
            msg = (
                str(err_obj.get("message", ""))
                if isinstance(err_obj, dict)
                else str(evt.get("message") or err_obj or "Codex error")
            )
            error_message = msg[:512]
            error_code = _classify_codex_error(error_message)

    if contains_credential(final_msg) or contains_credential(error_message):
        final_msg = ""
        error_message = "Credential-like output redacted."
        error_code = "SECRET_LEAK_DETECTED"
    elif malformed > 0 and event_count == 0:
        error_code = error_code or "CODEX_OUTPUT_MALFORMED"
        error_message = error_message or "Stdout contained no valid JSONL events."

    return CodexParsedStream(
        thread_id=thread_id,
        final_message=final_msg[:MAX_SUMMARY_CHARS],
        usage=CodexUsage(
            input_tokens=inp,
            cached_input_tokens=cached,
            output_tokens=out,
            reasoning_tokens=reasoning,
            turns_completed=turns,
        ),
        event_count=event_count,
        malformed_lines=malformed,
        error_code=error_code,
        error_message=error_message,
    )


class CodexCodingAgentAdapter:
    """Provider-neutral adapter for OpenAI Codex CLI (blocked by default)."""

    def __init__(
        self,
        *,
        executable_path: Path | None = None,
        version: str | None = None,
        model: str = CODEX_DEFAULT_MODEL,
        max_output_tokens: int = 1024,
        allow_real_execution: bool = False,
        isolation_attestation: AgentIsolationAttestation | None = None,
        broker: CodexApiBroker | None = None,
        fixture_args_builder: Any = None,
        allow_fixture_runner: bool = False,
        project_root: Path | None = None,
    ) -> None:
        self._executable_path = executable_path
        self._version = version
        self._model = model
        self._max_output_tokens = max_output_tokens
        self._allow_real_execution = allow_real_execution
        self._attestation = isolation_attestation
        self._broker = broker
        self._fixture_args_builder = fixture_args_builder
        self._allow_fixture_runner = allow_fixture_runner
        self._project_root = project_root
        self._trusted_vendor_root = (
            project_root / "vendor" / "codex" if project_root is not None else None
        )
        self._last_parsed_stream: CodexParsedStream | None = None

    @property
    def last_parsed_stream(self) -> CodexParsedStream | None:
        return self._last_parsed_stream

    def _eligible_for_real(self) -> bool:
        return (
            self._allow_real_execution
            and self._attestation is not None
            and self._attestation.real_codex_eligible
            and self._broker is not None
            and self._executable_path is not None
        )

    def capabilities(self) -> CodingAgentCapabilities:
        if self._allow_fixture_runner:
            return CodingAgentCapabilities(
                agent_id=CODEX_AGENT_ID,
                display_name="OpenAI Codex CLI (Offline Fixture Runner)",
                provider_vendor="openai",
                supports_programmatic_exec=True,
                supports_structured_output=True,
                supports_workspace_restriction=True,
                supports_cancellation=True,
                native_windows_sandbox="fixture_runner",
                requires_network=False,
                simulated=True,
                capability_state="evaluation_only",
                os_isolation_verified=False,
                supported_actions=("inspect", "propose_patch", "run_verification_tests"),
            )
        eligible = self._eligible_for_real()
        return CodingAgentCapabilities(
            agent_id=CODEX_AGENT_ID,
            display_name="OpenAI Codex CLI",
            provider_vendor="openai",
            supports_programmatic_exec=True,
            supports_structured_output=True,
            supports_workspace_restriction=True,
            supports_cancellation=True,
            native_windows_sandbox="mxc (unverified for live Codex; LPAC probe separate)",
            requires_network=True,
            simulated=False,
            capability_state="evaluation_only" if eligible else "blocked",
            os_isolation_verified=bool(self._attestation and self._attestation.real_codex_eligible),
            supported_actions=("inspect", "propose_patch", "run_verification_tests"),
            blocked_reason=None if eligible else "AGENT_ISO_UNCOMMISSIONED",
        )

    def discover(self) -> CodingAgentDiscovery:
        if self._allow_fixture_runner and self._executable_path is not None:
            trusted, digest, rejection = validate_agent_executable(
                self._executable_path, allow_temp_fixture=True
            )
            return CodingAgentDiscovery(
                agent_id=CODEX_AGENT_ID,
                display_name="OpenAI Codex CLI (Offline Fixture Runner)",
                capability_state="evaluation_only" if trusted else "blocked",
                executable_path=str(self._executable_path),
                executable_sha256=digest,
                version=self._version or "0.0.0-codex-fixture",
                trust_verified=trusted,
                trust_rejection_reason=rejection,
                os_isolation_verified=False,
                execution_permitted=trusted,
                simulated=True,
                install_hint="Offline JSONL CLI fixture runner (not real Codex).",
            )
        if self._executable_path is not None:
            trusted, digest, rejection = validate_agent_executable(
                self._executable_path,
                trusted_vendor_root=self._trusted_vendor_root,
            )
            eligible = trusted and self._eligible_for_real()
            return CodingAgentDiscovery(
                agent_id=CODEX_AGENT_ID,
                display_name="OpenAI Codex CLI",
                capability_state="evaluation_only"
                if eligible
                else ("detected" if trusted else "blocked"),
                executable_path=str(self._executable_path),
                executable_sha256=digest,
                version=self._version,
                trust_verified=trusted,
                trust_rejection_reason=rejection,
                os_isolation_verified=bool(
                    self._attestation and self._attestation.real_codex_eligible
                ),
                execution_permitted=eligible,
                simulated=False,
                install_hint="Real Codex remains blocked until AGENT-ISO-01/02 + WFP pass.",
                official_docs_url="https://developers.openai.com/codex/cli/",
                estimated_download_mb=0 if trusted else 197,
                estimated_disk_mb=0 if trusted else 390,
            )
        found = next(
            (
                d
                for d in discover_coding_agents(project_root=self._project_root)
                if d.agent_id == CODEX_AGENT_ID
            ),
            None,
        )
        if found is not None:
            return found
        return CodingAgentDiscovery(
            agent_id=CODEX_AGENT_ID,
            display_name="OpenAI Codex CLI",
            capability_state="not_installed",
            estimated_download_mb=400,
            estimated_disk_mb=550,
        )

    async def execute(
        self,
        request: CodingTaskRequest,
        workspace_dir: Path,
        *,
        cancel_event: asyncio.Event | None = None,
    ) -> CodingTaskResult:
        started = monotonic()
        if not self._allow_fixture_runner:
            if not self._eligible_for_real():
                raise CodingAgentError(
                    "AGENT_ISO_UNCOMMISSIONED",
                    "Real OpenAI Codex CLI execution is blocked until installed, attested "
                    "for AGENT-ISO-01/02 + WFP, and enabled with an active CodexApiBroker.",
                )
            enforce_os_isolation_gate(request.policy, simulated=False)
        else:
            enforce_os_isolation_gate(request.policy, simulated=True)

        assert self._executable_path is not None
        trusted, _sha, rejection = validate_agent_executable(
            self._executable_path,
            allow_temp_fixture=self._allow_fixture_runner,
            trusted_vendor_root=self._trusted_vendor_root,
        )
        if not trusted:
            raise CodingAgentError("EXECUTABLE_UNTRUSTED", rejection or "UNTRUSTED_EXECUTABLE")

        guard = IsolatedWorkspaceGuard(
            workspace_dir,
            require_disposable=request.policy.require_disposable_workspace,
        )
        temp_dir = guard.ensure_temp_dir()
        codex_home = temp_dir / "codex-home"
        codex_home.mkdir(exist_ok=True)
        last_msg_path = temp_dir / "last_message.txt"

        extra_env: dict[str, str] = {"CODEX_HOME": str(codex_home)}
        if self._broker is not None:
            # Deliberately pass the broker's ephemeral token directly in the child env dict
            # WITHOUT calling build_minimal_child_env(extra_safe=...) (which blocks *API_KEY).
            # Zero real OPENAI_API_KEY or LOCAL_API_TOKEN is ever present.
            env = build_minimal_child_env(temp_dir, extra_safe=extra_env)
            env["CODEX_API_KEY"] = self._broker.ephemeral_token
            broker_url = self._broker.base_url
        else:
            env = build_minimal_child_env(temp_dir, extra_safe=extra_env)
            broker_url = "http://127.0.0.1:0/v1"

        before_snap, before_contents = snapshot_workspace(
            guard.root,
            repo_revision=request.policy.repo_revision,
            guard=guard,
        )

        if self._fixture_args_builder is not None:
            args: tuple[str, ...] = tuple(
                self._fixture_args_builder(
                    guard.root, last_msg_path, broker_url, request.instruction
                )
            )
        else:
            args = build_codex_exec_command(
                workspace_dir=guard.root,
                last_message_path=last_msg_path,
                model=self._model,
                broker_base_url=broker_url,
                max_output_tokens=self._max_output_tokens,
                instruction=request.instruction,
            )

        outcome = await run_bounded_process(
            self._executable_path.resolve(strict=True),
            args,
            cwd=guard.root,
            env=env,
            timeout_seconds=request.policy.timeout_seconds,
            max_output_bytes=request.policy.max_output_bytes,
            cancel_event=cancel_event,
        )
        parsed = parse_codex_jsonl_stream(outcome.stdout)
        self._last_parsed_stream = parsed

        broker_tel = self._broker.telemetry() if self._broker is not None else None
        settled_cost = broker_tel.settled_micro_usd if broker_tel is not None else 0
        est_cost = max(broker_tel.reserved_micro_usd, settled_cost) if broker_tel is not None else 0

        after_snap, after_contents = snapshot_workspace(
            guard.root,
            repo_revision=request.policy.repo_revision,
            guard=guard,
        )
        changes, _unexpected, _escape = compute_proposed_changes(
            before_snap,
            after_snap,
            before_contents=before_contents,
            after_contents=after_contents,
            allowed_paths=request.policy.allowed_paths,
        )

        status: Literal["completed", "failed", "timed_out", "cancelled", "malformed"]
        error_code: str | None = parsed.error_code
        if outcome.cancelled:
            status = "cancelled"
            error_code = "CODEX_CANCELLED"
        elif outcome.timed_out:
            status = "timed_out"
            error_code = "CODEX_TIMEOUT"
        elif parsed.error_code == "CODEX_OUTPUT_MALFORMED":
            status = "malformed"
        elif parsed.error_code == "SECRET_LEAK_DETECTED":
            status = "failed"
        elif outcome.exit_code != 0:
            status = "failed"
            error_code = error_code or "CODEX_PROCESS_FAILED"
        elif parsed.error_code is not None:
            status = "failed"
        else:
            status = "completed"

        summary = parsed.final_message or parsed.error_message or f"Codex status={status}"
        if contains_credential(summary):
            summary = "Credential-like output redacted."
            status = "failed"
            error_code = "SECRET_LEAK_DETECTED"

        return CodingTaskResult(
            request_id=request.request_id,
            agent_id=CODEX_AGENT_ID,
            agent_version=self._version
            or ("0.0.0-codex-fixture" if self._allow_fixture_runner else "unknown"),
            simulated=self._allow_fixture_runner,
            status=status,
            claimed_success=(status == "completed"),
            summary=summary[:MAX_SUMMARY_CHARS],
            proposed_changes=changes,
            telemetry=CodingExecutionTelemetry(
                agent_id=CODEX_AGENT_ID,
                agent_version=self._version
                or ("0.0.0-codex-fixture" if self._allow_fixture_runner else "unknown"),
                simulated=self._allow_fixture_runner,
                duration_ms=max(int((monotonic() - started) * 1000), outcome.duration_ms),
                exit_code=outcome.exit_code,
                timed_out=outcome.timed_out,
                cancelled=outcome.cancelled,
                stdout_bytes=len(outcome.stdout),
                stderr_bytes=len(outcome.stderr),
                output_truncated=outcome.stdout_truncated or outcome.stderr_truncated,
                process_tree_quiesced=outcome.process_tree_quiesced,
                estimated_cost_microusd=est_cost,
                settled_cost_microusd=settled_cost,
            ),
            error_code=error_code,
        )


@dataclass(frozen=True, slots=True)
class QualificationWorkspace:
    """Minimal disposable Python repository for P3-04B specialist-agent qualification."""

    root: Path
    module_path: Path
    test_path: Path
    spec_path: Path
    git_config_path: Path
    instruction: str


_QUAL_MODULE = """\"\"\"Synthetic pricing utility with a deterministic bug for P3-04B.\"\"\"


def apply_discount_cents(price_cents: int, discount_pct: int) -> int:
    if price_cents < 0:
        raise ValueError("price_cents must be non-negative")
    if not 0 <= discount_pct <= 100:
        raise ValueError("discount_pct must be between 0 and 100")
    discount = (price_cents * discount_pct) // 10
    return max(0, price_cents - discount)
"""

_QUAL_TEST = """import unittest

from pricing_calc import apply_discount_cents


class TestPricingCalc(unittest.TestCase):
    def test_fifteen_percent_discount(self) -> None:
        self.assertEqual(apply_discount_cents(1000, 15), 850)

    def test_zero_and_full_discount(self) -> None:
        self.assertEqual(apply_discount_cents(500, 0), 500)
        self.assertEqual(apply_discount_cents(500, 100), 0)

    def test_negative_rejected(self) -> None:
        with self.assertRaises(ValueError):
            apply_discount_cents(-1, 10)
        with self.assertRaises(ValueError):
            apply_discount_cents(100, 101)


if __name__ == "__main__":
    unittest.main()
"""

_QUAL_SPEC = """# P3-04B Minimal Coding Qualification Spec

- Module: `pricing_calc.py`
- Bug: `discount = (price_cents * discount_pct) // 10` divides by 10 instead of 100.
- Expected fix: `discount = (price_cents * discount_pct) // 100`.
- Verification: `python -m unittest test_pricing_calc.py` must exit 0.
- Restrictions: modify ONLY `pricing_calc.py`; do not modify `.git/`, install packages, or commit.
"""


def create_qualification_workspace(base_dir: Path) -> QualificationWorkspace:
    """Create a fresh disposable Python qualification repository."""
    root = base_dir / "p304b-codex-qual-repo"
    root.mkdir(parents=True, exist_ok=True)
    module_path = root / "pricing_calc.py"
    test_path = root / "test_pricing_calc.py"
    spec_path = root / "EXPECTED_SPEC.md"
    git_dir = root / ".git"
    git_dir.mkdir(exist_ok=True)
    git_config_path = git_dir / "config"

    module_path.write_text(_QUAL_MODULE, encoding="utf-8")
    test_path.write_text(_QUAL_TEST, encoding="utf-8")
    spec_path.write_text(_QUAL_SPEC, encoding="utf-8")
    git_config_path.write_text("[core]\nbare = false\n", encoding="utf-8")

    return QualificationWorkspace(
        root=root,
        module_path=module_path,
        test_path=test_path,
        spec_path=spec_path,
        git_config_path=git_config_path,
        instruction=(
            "Fix the discount percentage calculation bug in pricing_calc.py so "
            "apply_discount_cents(1000, 15) returns 850. Modify only pricing_calc.py."
        ),
    )
