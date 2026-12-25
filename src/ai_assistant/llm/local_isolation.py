"""LOCAL-NET-01 / LOCAL-NET-02 network, environment, artifact, and OS isolation controls."""

from __future__ import annotations

import hashlib
import os
import sqlite3
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from re import fullmatch
from typing import TYPE_CHECKING

import httpx
from pydantic import Field

from ai_assistant.config import LocalProfile
from ai_assistant.llm.contracts import Contract, GatewayError
from ai_assistant.llm.privacy import contains_credential
from ai_assistant.storage.database import Database
from ai_assistant.storage.records import AuditEntry
from ai_assistant.storage.repositories import TaskRecords

if TYPE_CHECKING:
    from ai_assistant.tools.windows_lpac import WindowsLpac

APPROVED_OLLAMA_ENDPOINT = "http://127.0.0.1:11434/v1"
APPROVED_OLLAMA_CHAT_URL = "http://127.0.0.1:11434/v1/chat/completions"
APPROVED_OLLAMA_HOST = "127.0.0.1:11434"

_PROXY_HEADERS = frozenset(
    {
        "proxy-authorization",
        "proxy-connection",
        "forwarded",
        "x-forwarded-for",
        "x-forwarded-host",
        "x-forwarded-proto",
        "via",
    }
)

_PROXY_ENV_KEYS = frozenset(
    {
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "FTP_PROXY",
        "SOCKS_PROXY",
        "NO_PROXY",
        "REQUESTS_CA_BUNDLE",
        "SSL_CERT_FILE",
        "CURL_CA_BUNDLE",
        "http_proxy",
        "https_proxy",
        "all_proxy",
        "ftp_proxy",
        "socks_proxy",
        "no_proxy",
        "requests_ca_bundle",
        "ssl_cert_file",
        "curl_ca_bundle",
    }
)

_SECRET_ENV_KEYS = frozenset(
    {
        "OPENAI_API_KEY",
        "GEMINI_API_KEY",
        "DEEPSEEK_API_KEY",
        "TAVILY_API_KEY",
        "GOOGLE_API_KEY",
        "LOCAL_API_TOKEN",
        "OLLAMA_API_KEY",
        "HF_TOKEN",
        "HUGGING_FACE_HUB_TOKEN",
        "ANTHROPIC_API_KEY",
        "AUTHORIZATION",
    }
)

_PROVISIONING_VERBS = frozenset(
    {"pull", "push", "create", "cp", "rm", "signin", "signout", "login", "logout", "update"}
)
_PROVISIONING_PATHS = frozenset(
    {"/api/pull", "/api/push", "/api/create", "/api/copy", "/api/delete", "/api/blobs"}
)


def validate_local_endpoint(url: str, *, allow_chat_path: bool = False) -> httpx.URL:
    """Allow strictly the unredirected IPv4 loopback Ollama endpoint on 127.0.0.1:11434."""
    if (
        not url
        or not url.isascii()
        or any(ch.isspace() or ord(ch) < 32 for ch in url)
        or "@" in url
        or "?" in url
        or "#" in url
        or "\\" in url
    ):
        raise GatewayError("LOCAL_ENDPOINT_DENIED")
    allowed = (
        {APPROVED_OLLAMA_CHAT_URL, APPROVED_OLLAMA_ENDPOINT}
        if allow_chat_path
        else {APPROVED_OLLAMA_ENDPOINT}
    )
    if url not in allowed:
        raise GatewayError("LOCAL_ENDPOINT_DENIED")
    parsed = httpx.URL(url)
    expected_path = "/v1/chat/completions" if url == APPROVED_OLLAMA_CHAT_URL else "/v1"
    if (
        parsed.scheme != "http"
        or parsed.host != "127.0.0.1"
        or parsed.port != 11434
        or parsed.path != expected_path
        or parsed.query != b""
        or parsed.fragment != ""
        or parsed.userinfo != b""
    ):
        raise GatewayError("LOCAL_ENDPOINT_DENIED")
    return parsed


def validate_local_model_tag(model: str) -> None:
    """Reject cloud-backed, remote-qualified, or untagged Ollama model identifiers."""
    if (
        not model
        or not fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*:[A-Za-z0-9_.-]+", model)
        or "cloud" in model.lower()
        or ".." in model
    ):
        raise GatewayError("LOCAL_MODEL_DENIED")


def reject_provisioning_command(argv: Sequence[str]) -> None:
    """Block Ollama CLI provisioning verbs, remote flags, and provisioning HTTP paths."""
    if not argv:
        raise GatewayError("LOCAL_PROVISIONING_DENIED")
    for idx, token in enumerate(argv):
        lowered = token.strip().lower()
        if any(path in lowered for path in _PROVISIONING_PATHS):
            raise GatewayError("LOCAL_PROVISIONING_DENIED")
        if idx > 0 and lowered in _PROVISIONING_VERBS:
            raise GatewayError("LOCAL_PROVISIONING_DENIED")
        if "0.0.0.0" in lowered or "::" in lowered or "://" in lowered:
            if lowered != APPROVED_OLLAMA_ENDPOINT.lower():
                raise GatewayError("LOCAL_PROVISIONING_DENIED")


def file_sha256(path: Path) -> str:
    """Compute SHA-256 of an existing regular file without following reparse escapes."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(65536):
            digest.update(chunk)
    return digest.hexdigest()


def verify_local_artifact(
    profile: LocalProfile, artifact_path: Path, *, inventory_root: Path
) -> str:
    """Verify artifact existence, containment, and immutable SHA-256 against the profile."""
    if (
        not inventory_root.is_absolute()
        or not artifact_path.is_absolute()
        or inventory_root.is_symlink()
        or inventory_root.is_junction()
    ):
        raise GatewayError("LOCAL_ARTIFACT_INVALID")
    resolved_root = inventory_root.resolve()
    try:
        rel = artifact_path.relative_to(inventory_root)
    except ValueError:
        try:
            rel = artifact_path.resolve().relative_to(resolved_root)
        except ValueError:
            raise GatewayError("LOCAL_ARTIFACT_INVALID") from None
    cursor = inventory_root
    for part in rel.parts:
        cursor = cursor / part
        if cursor.is_symlink() or cursor.is_junction():
            raise GatewayError("LOCAL_ARTIFACT_INVALID")
    if not artifact_path.exists():
        raise GatewayError("LOCAL_ARTIFACT_MISSING")
    if not artifact_path.is_file():
        raise GatewayError("LOCAL_ARTIFACT_INVALID")
    resolved_artifact = artifact_path.resolve()
    if not resolved_artifact.is_relative_to(resolved_root):
        raise GatewayError("LOCAL_ARTIFACT_INVALID")
    actual_sha = file_sha256(resolved_artifact)
    if actual_sha != profile.artifact_sha256:
        raise GatewayError("LOCAL_ARTIFACT_MODIFIED")
    return actual_sha


def sanitize_local_environment(
    parent_env: Mapping[str, str],
    *,
    runtime_dir: Path,
    models_dir: Path | None = None,
) -> dict[str, str]:
    """Build a minimal local-only Ollama child environment with zero proxies or cloud secrets."""
    if not runtime_dir.is_absolute():
        raise GatewayError("LOCAL_ENV_VIOLATION")
    env: dict[str, str] = {}
    for key in ("SystemRoot", "WINDIR", "SystemDrive", "COMSPEC"):
        val = parent_env.get(key)
        if val:
            env[key] = val
    temp_dir = str(runtime_dir)
    env["TEMP"] = temp_dir
    env["TMP"] = temp_dir
    env["USERPROFILE"] = temp_dir
    env["LOCALAPPDATA"] = temp_dir
    env["APPDATA"] = temp_dir
    env["OLLAMA_HOST"] = APPROVED_OLLAMA_HOST
    env["OLLAMA_NO_CLOUD"] = "1"
    env["OLLAMA_ORIGINS"] = ""
    env["OLLAMA_NOHISTORY"] = "1"
    env["OLLAMA_MAX_LOADED_MODELS"] = "1"
    env["OLLAMA_NUM_PARALLEL"] = "1"
    env["NO_PROXY"] = "*"
    env["no_proxy"] = "*"
    if models_dir is not None:
        if not models_dir.is_absolute():
            raise GatewayError("LOCAL_ENV_VIOLATION")
        env["OLLAMA_MODELS"] = str(models_dir)
    return env


def assert_no_proxy_or_secret_env(
    env: Mapping[str, str],
    *,
    secrets: Sequence[str] = (),
    allow_no_proxy_star: bool = True,
) -> None:
    """Fail closed if any outbound proxy or provider/assistant credential appears in env."""
    for key, value in env.items():
        if key in _SECRET_ENV_KEYS or contains_credential(f"{key}={value}"):
            raise GatewayError("LOCAL_ENV_VIOLATION")
        if key in _PROXY_ENV_KEYS:
            if allow_no_proxy_star and key.lower() == "no_proxy" and value == "*":
                continue
            raise GatewayError("LOCAL_ENV_VIOLATION")
        for secret in secrets:
            if secret and secret in value:
                raise GatewayError("LOCAL_ENV_VIOLATION")


class LocalPolicySnapshot(Contract):
    active: bool = True
    revoked: bool = False
    quarantined: bool = False
    quarantine_reason: str | None = None
    expected_executable_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    expected_runtime_pid: int | None = Field(default=None, ge=1)


class LocalIsolationBoundary:
    """Stateful fail-closed local runtime policy, drift detector, and quarantine gate."""

    def __init__(
        self,
        profile: LocalProfile,
        *,
        inventory_root: Path,
        artifact_path: Path,
        executable_path: Path | None = None,
        runtime_pid: int | None = None,
    ) -> None:
        self._profile = profile
        self._inventory_root = inventory_root
        self._artifact_path = artifact_path
        self._executable_path = executable_path
        expected_exe_hash = (
            file_sha256(executable_path.resolve())
            if executable_path is not None and executable_path.is_file()
            else None
        )
        self._state = LocalPolicySnapshot(
            active=True,
            revoked=False,
            quarantined=False,
            expected_executable_sha256=expected_exe_hash,
            expected_runtime_pid=runtime_pid,
        )

    @property
    def state(self) -> LocalPolicySnapshot:
        return self._state

    def revoke(
        self,
        *,
        database: Database | None = None,
        at: datetime | None = None,
    ) -> None:
        self._state = self._state.model_copy(update={"active": False, "revoked": True})
        self.quarantine("policy_revoked", database=database, at=at)

    def quarantine(
        self,
        reason: str,
        *,
        database: Database | None = None,
        at: datetime | None = None,
    ) -> None:
        safe_reason = reason if not contains_credential(reason) else "redacted_violation"
        self._state = self._state.model_copy(
            update={"active": False, "quarantined": True, "quarantine_reason": safe_reason}
        )
        if database is not None:
            stamp = (at or datetime.now(UTC)).astimezone(UTC)
            with database.execution_gate.lock:
                database.execution_gate.failed = True
                database.execution_gate.signal()

            def _audit(connection: sqlite3.Connection) -> None:
                TaskRecords(connection).append_audit(
                    AuditEntry(
                        actor="local_isolation",
                        event_code="local_inference_quarantined",
                        occurred_at=stamp,
                        evidence_refs=(self._profile.model, safe_reason),
                    )
                )

            database.write(_audit)

    def verify_ready(
        self,
        *,
        observed_executable_path: Path | None = None,
        observed_runtime_pid: int | None = None,
        observed_children: Sequence[str] = (),
        database: Database | None = None,
        at: datetime | None = None,
    ) -> str:
        """Fail closed on policy revocation, artifact/executable drift, restart, or rogue child."""
        if self._state.revoked or self._state.quarantined or not self._state.active:
            raise GatewayError("LOCAL_QUARANTINED")
        validate_local_model_tag(self._profile.model)
        if observed_children:
            self.quarantine("unauthorized_child_process", database=database, at=at)
            raise GatewayError("LOCAL_QUARANTINED")
        if (
            self._state.expected_runtime_pid is not None
            and observed_runtime_pid is not None
            and observed_runtime_pid != self._state.expected_runtime_pid
        ):
            self.quarantine("runtime_pid_changed", database=database, at=at)
            raise GatewayError("LOCAL_QUARANTINED")
        exe_target = observed_executable_path or self._executable_path
        if self._state.expected_executable_sha256 is not None:
            if exe_target is None or not exe_target.is_file():
                self.quarantine("executable_missing", database=database, at=at)
                raise GatewayError("LOCAL_QUARANTINED")
            if file_sha256(exe_target.resolve()) != self._state.expected_executable_sha256:
                self.quarantine("executable_updated", database=database, at=at)
                raise GatewayError("LOCAL_QUARANTINED")
        try:
            return verify_local_artifact(
                self._profile, self._artifact_path, inventory_root=self._inventory_root
            )
        except GatewayError as err:
            self.quarantine(str(err).lower(), database=database, at=at)
            raise


class GuardedLocalTransport(httpx.AsyncBaseTransport):
    """Fail-closed transport allowing ONLY direct unproxied unredirected 127.0.0.1:11434."""

    def __init__(
        self,
        *,
        policy: LocalIsolationBoundary | None,
        inner: httpx.AsyncBaseTransport,
        forbidden_secrets: Sequence[str] = (),
        process_env: Mapping[str, str] | None = None,
    ) -> None:
        self._policy = policy
        self._inner = inner
        self._secrets = tuple(s for s in forbidden_secrets if s)
        self._env = process_env

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.method != "POST":
            raise GatewayError("LOCAL_ENDPOINT_DENIED")
        if self._env is not None:
            assert_no_proxy_or_secret_env(self._env, secrets=self._secrets)
        validate_local_endpoint(str(request.url), allow_chat_path=True)
        host_header = request.headers.get("host")
        if host_header != APPROVED_OLLAMA_HOST:
            raise GatewayError("LOCAL_ENDPOINT_DENIED")
        for name, value in request.headers.multi_items():
            low = name.lower()
            if low in _PROXY_HEADERS:
                raise GatewayError("LOCAL_PROXY_DENIED")
            if low == "authorization":
                if value.strip() not in {"", "Bearer fixture-only"}:
                    raise GatewayError("EGRESS_DENIED")
                continue
            if contains_credential(f"{name}={value}"):
                raise GatewayError("EGRESS_DENIED")
            for secret in self._secrets:
                if secret in value:
                    raise GatewayError("EGRESS_DENIED")
        raw_body = await request.aread()
        payload = raw_body.decode("utf-8", errors="strict")
        if contains_credential(payload) or any(secret in payload for secret in self._secrets):
            raise GatewayError("EGRESS_DENIED")
        if any(token in payload.lower() for token in _PROVISIONING_PATHS):
            raise GatewayError("LOCAL_PROVISIONING_DENIED")
        if self._policy is not None:
            self._policy.verify_ready()
        verified = httpx.Request(
            method=request.method,
            url=request.url,
            headers=request.headers,
            content=raw_body,
            extensions=request.extensions,
        )
        response = await self._inner.handle_async_request(verified)
        if 300 <= response.status_code < 400:
            await response.aclose()
            raise GatewayError("REDIRECT_DENIED")
        return response

    async def aclose(self) -> None:
        await self._inner.aclose()


def verify_windows_lpac_network_isolation(
    boundary: WindowsLpac,
    runtime: Path,
    repo_cwd: Path,
    *,
    sinks: Sequence[tuple[str, str]],
) -> dict[str, object]:
    """Run LPAC probe against instrumented loopback/IPv6/LAN/DNS sinks and return evidence."""
    sys32 = Path(os.environ["SystemRoot"]) / "System32"
    env = {
        "SystemRoot": os.environ["SystemRoot"],
        "WINDIR": os.environ["SystemRoot"],
        "SystemDrive": "C:",
        "PATH": str(sys32),
        "TEMP": str(runtime),
        "TMP": str(runtime),
        "USERPROFILE": str(runtime),
        "LOCALAPPDATA": str(runtime),
        "APPDATA": str(runtime),
        "COMSPEC": str(sys32 / "cmd.exe"),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_SYSTEM": "NUL",
        "GIT_CONFIG_GLOBAL": "NUL",
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ALLOW_PROTOCOL": "git",
    }
    observations: list[dict[str, object]] = []
    for label, target_url in sinks:
        code, stdout, stderr, timed_out, overflow = boundary._run_streams(
            runtime / "git.exe",
            ("ls-remote", target_url),
            repo_cwd,
            env,
            timeout=3,
        )
        if code == 0xC0000142:
            from ai_assistant.tools.windows_lpac import LpacUnavailable

            raise LpacUnavailable("DLL_INITIALIZATION", code)
        err_text = stderr.decode("utf-8", errors="replace").strip()
        observations.append(
            {
                "label": label,
                "exit_code": code,
                "timed_out": timed_out,
                "overflow": overflow,
                "stdout_empty": stdout == b"",
                "denied": code != 0 and not timed_out and not overflow and stdout == b"",
                "error_excerpt": err_text[:160],
            }
        )
    return {
        "all_denied": all(bool(item["denied"]) for item in observations),
        "observations": observations,
    }
