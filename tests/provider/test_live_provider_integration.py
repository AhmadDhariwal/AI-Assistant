"""Offline security, configuration, transport, and durable ledger tests for P1-08.1."""

import asyncio
import csv
import ctypes
import json
import os
import selectors
import struct
import subprocess
from base64 import urlsafe_b64encode
from ctypes import wintypes
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import sleep
from uuid import uuid4

import httpx
import pytest

from ai_assistant.api.app import create_app
from ai_assistant.config import (
    ConfigurationError,
    Settings,
    load_dotenv_settings,
    load_live_qualification_settings,
    read_trusted_dotenv,
)
from ai_assistant.domain.conversations import ConversationManager
from ai_assistant.llm.adapters import WireEvidence, exchange
from ai_assistant.llm.contracts import (
    Classification,
    Content,
    Destination,
    GatewayError,
    Message,
    ModelRequest,
)
from ai_assistant.llm.gateway import ModelGateway, RunAuthorization
from ai_assistant.llm.live_harness import (
    CASES,
    LiveHarness,
    run_authorized_provider_qualification,
)
from ai_assistant.llm.live_harness import (
    main as harness_main,
)
from ai_assistant.llm.pricing import Meter
from ai_assistant.llm.profiles import (
    PROFILE_REVISIONS,
    get_reviewed_profile,
    resolve_reviewed_profile,
)
from ai_assistant.storage.conversations import ConversationRepository
from ai_assistant.storage.database import Database, DatabaseError, open_durable_live_ledger
from ai_assistant.storage.ledger import OPERATIONAL_CEILING
from ai_assistant.storage.records import Conversation, TurnIntake
from ai_assistant.storage.repositories import Conflict

TOKEN = urlsafe_b64encode(bytes(range(32))).decode().rstrip("=")
SYNTHETIC_OPENAI_KEY = "sk-synthetic-openai-live-fixture-0001"
SYNTHETIC_GEMINI_KEY = "AIzaSyntheticGeminiLiveFixtureKey0001"
NOW = datetime(2026, 12, 11, 14, 0, tzinfo=UTC)


class _PollingSelector(selectors.SelectSelector):
    def select(self, timeout: float | None = None):  # type: ignore[override]
        if not self.get_map():
            sleep(0.005 if timeout is None else min(0.005, timeout))
            return []
        return super().select(timeout)


def _loop() -> asyncio.AbstractEventLoop:
    if os.name == "nt":
        return asyncio.SelectorEventLoop(_PollingSelector())
    return asyncio.new_event_loop()


@pytest.fixture(autouse=True)
def _offline_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "CI",
        "APP_ENV",
        "LOCAL_API_TOKEN",
        "OPENAI_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "DEFAULT_MODEL_PROVIDER",
        "DEFAULT_MODEL_NAME",
        "ENABLE_LIVE_PROVIDERS",
        "CLOUD_TEST_PROFILE",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(
        httpx.AsyncHTTPTransport,
        "handle_async_request",
        lambda *_: pytest.fail("Unexpected real network call in offline test."),
    )


@pytest.fixture
def protected(tmp_path: Path) -> Path:
    if os.name != "nt":
        pytest.skip("File-backed storage security checks require Windows NTFS.")
    system = Path(os.environ["SystemRoot"]) / "System32"
    owner = subprocess.run(
        [str(system / "whoami.exe"), "/user", "/fo", "csv", "/nh"],
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    sid = next(csv.reader(line for line in owner.stdout.splitlines() if line.strip()))[1]
    subprocess.run(
        [
            str(system / "icacls.exe"),
            str(tmp_path),
            "/inheritance:r",
            "/grant:r",
            f"*{sid}:(OI)(CI)F",
        ],
        check=True,
        capture_output=True,
        timeout=10,
    )
    return tmp_path


def _write_dotenv(directory: Path, *, local_api_token: str = "", extra: str = "") -> Path:
    env_file = directory / ".env"
    env_file.write_text(
        "\n".join(
            [
                "APP_ENV=local",
                "APP_HOST=127.0.0.1",
                "APP_PORT=8000",
                "APP_LOG_LEVEL=INFO",
                f"LOCAL_API_TOKEN={local_api_token}",
                f"OPENAI_API_KEY={SYNTHETIC_OPENAI_KEY}",
                f"GEMINI_API_KEY={SYNTHETIC_GEMINI_KEY}",
                "DEFAULT_MODEL_PROVIDER=",
                "DEFAULT_MODEL_NAME=",
                "DATABASE_URL=sqlite:///./data/assistant.db",
                "ALLOW_DESKTOP_ACTIONS=false",
                "ALLOW_BROWSER_AUTOMATION=false",
                "MONTHLY_BUDGET_USD=30",
                r"ALLOWLISTED_WORKSPACE_ROOT=D:\AI-Assistant\workspace",
                r"ISOLATED_TEST_REPOSITORY=D:\AI-Assistant\workspace\demo-project",
                extra,
            ]
        ).strip()
        + "\n",
        encoding="utf-8",
    )
    return env_file


def _openai_chat_transport(captured: list[dict[str, object]]) -> httpx.MockTransport:
    count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal count
        count += 1
        assert request.method == "POST"
        assert str(request.url) == "https://api.openai.com/v1/chat/completions"
        assert request.headers["authorization"] == f"Bearer {SYNTHETIC_OPENAI_KEY}"
        body = json.loads(request.content)
        captured.append(body)
        assert body["model"] == "gpt-6-luna"
        assert body["service_tier"] == "default"
        assert body["store"] is False
        assert body["reasoning_effort"] == "none"
        assert body["max_completion_tokens"] == 512

        if "tools" in body and any(
            t.get("function", {}).get("name") == "report_plan" for t in body["tools"]
        ):
            msg = {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_plan_1",
                        "type": "function",
                        "function": {
                            "name": "report_plan",
                            "arguments": json.dumps(
                                {"steps": ["list sample colors", "sort alphabetically"]}
                            ),
                        },
                    }
                ],
            }
            finish = "tool_calls"
        elif "tools" in body and not any(m.get("role") == "tool" for m in body["messages"]):
            msg = {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_lookup_1",
                        "type": "function",
                        "function": {
                            "name": "fixture_lookup",
                            "arguments": json.dumps({"key": "sample"}),
                        },
                    }
                ],
            }
            finish = "tool_calls"
        else:
            msg = {"role": "assistant", "content": "Synthetic blue square summary."}
            finish = "stop"

        return httpx.Response(
            200,
            headers={"x-request-id": f"req-oa-{count}"},
            json={
                "id": f"chatcmpl-{count}",
                "object": "chat.completion",
                "created": 0,
                "model": "gpt-6-luna",
                "choices": [{"index": 0, "message": msg, "finish_reason": finish}],
                "usage": {
                    "prompt_tokens": 25,
                    "completion_tokens": 12,
                    "total_tokens": 37,
                    "prompt_tokens_details": {"cached_tokens": 0},
                    "completion_tokens_details": {"reasoning_tokens": 0},
                },
            },
        )

    return httpx.MockTransport(handler)


def _openai_responses_transport(captured: list[dict[str, object]]) -> httpx.MockTransport:
    count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal count
        count += 1
        assert request.method == "POST"
        assert str(request.url) == "https://api.openai.com/v1/responses"
        assert request.headers["authorization"] == f"Bearer {SYNTHETIC_OPENAI_KEY}"
        body = json.loads(request.content)
        captured.append(body)
        assert body["model"] == "gpt-6.1-terra"
        assert body["service_tier"] == "default"
        assert body["store"] is False
        assert body["max_output_tokens"] == 512

        if "tools" in body and any(t.get("name") == "report_plan" for t in body["tools"]):
            output = [
                {
                    "type": "function_call",
                    "id": "fc_plan_1",
                    "call_id": "call_plan_1",
                    "name": "report_plan",
                    "arguments": json.dumps({"steps": ["read colors", "sort alphabetically"]}),
                    "status": "completed",
                }
            ]
        elif "tools" in body and not any(
            item.get("type") == "function_call_output" for item in body["input"]
        ):
            output = [
                {
                    "type": "function_call",
                    "id": "fc_lookup_1",
                    "call_id": "call_lookup_1",
                    "name": "fixture_lookup",
                    "arguments": json.dumps({"key": "sample"}),
                    "status": "completed",
                }
            ]
        else:
            output = [
                {
                    "type": "message",
                    "id": "msg_1",
                    "role": "assistant",
                    "status": "completed",
                    "content": [
                        {
                            "type": "output_text",
                            "text": "Synthetic blue square summary.",
                            "annotations": [],
                        }
                    ],
                }
            ]

        return httpx.Response(
            200,
            headers={"x-request-id": f"req-oa-resp-{count}"},
            json={
                "id": f"resp_{count}",
                "object": "response",
                "created_at": 0,
                "status": "completed",
                "model": "gpt-6.1-terra",
                "output": output,
                "usage": {
                    "input_tokens": 30,
                    "input_tokens_details": {"cached_tokens": 0},
                    "output_tokens": 10,
                    "output_tokens_details": {"reasoning_tokens": 0},
                    "total_tokens": 40,
                },
            },
        )

    return httpx.MockTransport(handler)


def _gemini_transport(
    captured: list[dict[str, object]], *, timeout_on_call: int | None = None
) -> httpx.MockTransport:
    count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal count
        count += 1
        assert request.method == "POST"
        assert (
            str(request.url)
            == "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent"
        )
        assert request.headers["x-goog-api-key"] == SYNTHETIC_GEMINI_KEY
        assert SYNTHETIC_GEMINI_KEY not in str(request.url)
        if timeout_on_call == count:
            raise httpx.ReadTimeout("Synthetic network timeout after send")
        body = json.loads(request.content)
        captured.append(body)
        assert body["generationConfig"]["maxOutputTokens"] == 512

        tools = body.get("tools", [])
        decls = tools[0]["functionDeclarations"] if tools else []
        if decls and decls[0]["name"] == "report_plan":
            part = {
                "functionCall": {
                    "name": "report_plan",
                    "args": {"steps": ["list sample colors", "sort alphabetically"]},
                }
            }
        elif decls and not any(
            "functionResponse" in p for c in body["contents"] for p in c.get("parts", [])
        ):
            part = {"functionCall": {"name": "fixture_lookup", "args": {"key": "sample"}}}
        else:
            part = {"text": "Synthetic blue square summary."}

        return httpx.Response(
            200,
            json={
                "responseId": f"gem-resp-{count}",
                "candidates": [
                    {"content": {"role": "model", "parts": [part]}, "finishReason": "STOP"}
                ],
                "usageMetadata": {
                    "promptTokenCount": 24,
                    "candidatesTokenCount": 9,
                    "thoughtsTokenCount": 2,
                    "cachedContentTokenCount": 0,
                    "totalTokenCount": 35,
                },
            },
        )

    return httpx.MockTransport(handler)


def test_trusted_dotenv_loads_keys_without_mutating_environ(protected: Path) -> None:
    env_file = _write_dotenv(protected, local_api_token="")
    parsed = read_trusted_dotenv(env_file)
    assert parsed["openai_api_key"] == SYNTHETIC_OPENAI_KEY
    assert parsed["gemini_api_key"] == SYNTHETIC_GEMINI_KEY
    assert "OPENAI_API_KEY" not in os.environ
    assert "GEMINI_API_KEY" not in os.environ

    # Blank LOCAL_API_TOKEN still blocks ordinary server startup.
    with pytest.raises(ConfigurationError) as blank_error:
        load_dotenv_settings(env_file)
    assert blank_error.value.__context__ is None

    # Valid LOCAL_API_TOKEN loads inert settings (live disabled by default, redacted).
    valid_env = _write_dotenv(protected, local_api_token=TOKEN)
    inert = load_dotenv_settings(valid_env)
    assert not inert.enable_live_providers
    assert inert.default_model_provider == ""

    # Qualification loader uses ephemeral token when blank and enables only the reviewed profile.
    openai_profile = get_reviewed_profile("openai-gpt-6-luna-standard-2026-12", NOW)
    live_settings = load_live_qualification_settings(
        env_file, profile=openai_profile.qualification_profile
    )
    assert live_settings.enable_live_providers
    assert live_settings.provider_credential("openai").get_secret_value() == SYNTHETIC_OPENAI_KEY
    with pytest.raises(ConfigurationError):
        live_settings.provider_credential("gemini")

    for diagnostic in (repr(live_settings), live_settings.model_dump_json()):
        assert SYNTHETIC_OPENAI_KEY not in diagnostic
        assert SYNTHETIC_GEMINI_KEY not in diagnostic

    # Malformed non-empty LOCAL_API_TOKEN still fails closed even in qualification loader.
    malformed_env = _write_dotenv(protected, local_api_token="malformed-token")
    with pytest.raises(ConfigurationError):
        load_live_qualification_settings(
            malformed_env, profile=openai_profile.qualification_profile
        )


def _create_junction(source: Path, target: Path) -> None:
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.DeviceIoControl.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.c_void_p,
    ]
    prefix = ("\\??\\" + str(target)).encode("utf-16-le")
    display = str(target).encode("utf-16-le")
    strings = prefix + b"\0\0" + display + b"\0\0"
    mount = struct.pack("<HHHH", 0, len(prefix), len(prefix) + 2, len(display)) + strings
    packet = struct.pack("<IHH", 0xA0000003, len(mount), 0) + mount
    source.mkdir()
    handle = kernel.CreateFileW(str(source), 0x40000000, 0, None, 3, 0x02200000, None)
    if handle in {None, ctypes.c_void_p(-1).value}:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        returned = wintypes.DWORD()
        memory = ctypes.create_string_buffer(packet)
        if not kernel.DeviceIoControl(
            handle, 0x000900A4, memory, len(packet), None, 0, ctypes.byref(returned), None
        ):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel.CloseHandle(handle)


def test_trusted_dotenv_rejects_unsafe_paths_acls_links_and_ci(
    protected: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    openai_profile = get_reviewed_profile("openai-gpt-6-luna-standard-2026-12", NOW)
    env_file = _write_dotenv(protected, local_api_token=TOKEN)

    with pytest.raises(ConfigurationError):
        read_trusted_dotenv(Path(".env"))
    with pytest.raises(ConfigurationError):
        read_trusted_dotenv(protected / "missing.env")

    # Reject NTFS directory junctions / reparse points in ancestor path.
    junction_target = protected / "junction_target"
    junction_target.mkdir()
    _write_dotenv(junction_target, local_api_token=TOKEN)
    junction_dir = protected / "junction_dir"
    _create_junction(junction_dir, junction_target)
    try:
        with pytest.raises(ConfigurationError):
            read_trusted_dotenv(junction_dir / ".env")
    finally:
        junction_dir.rmdir()

    # Reject symlinks when symlink privilege is available.
    symlink_env = protected / "link.env"
    try:
        os.symlink(env_file, symlink_env)
    except OSError as error:
        if error.winerror not in {5, 1314} or os.environ.get("P106_REQUIRE_SYMLINKS") == "1":
            raise
    else:
        try:
            with pytest.raises(ConfigurationError):
                read_trusted_dotenv(symlink_env)
        finally:
            symlink_env.unlink()

    hardlink_env = protected / "hard.env"
    os.link(env_file, hardlink_env)
    with pytest.raises(ConfigurationError):
        read_trusted_dotenv(hardlink_env)
    hardlink_env.unlink()

    # Reject permissive ACL granting Users read access.
    bad_dir = protected / "permissive"
    bad_dir.mkdir()
    bad_env = _write_dotenv(bad_dir, local_api_token=TOKEN)
    system = Path(os.environ["SystemRoot"]) / "System32"
    subprocess.run(
        [str(system / "icacls.exe"), str(bad_env), "/grant", "*S-1-5-32-545:(R)"],
        check=True,
        capture_output=True,
        timeout=10,
    )
    with pytest.raises(ConfigurationError):
        read_trusted_dotenv(bad_env)

    # Reject unknown key, duplicate key, and NUL bytes.
    unknown_env = protected / "unknown.env"
    unknown_env.write_text(f"LOCAL_API_TOKEN={TOKEN}\nUNEXPECTED_KEY=1\n", encoding="utf-8")
    with pytest.raises(ConfigurationError):
        read_trusted_dotenv(unknown_env)

    dup_env = protected / "dup.env"
    dup_env.write_text(f"LOCAL_API_TOKEN={TOKEN}\nAPP_ENV=local\nAPP_ENV=test\n", encoding="utf-8")
    with pytest.raises(ConfigurationError):
        read_trusted_dotenv(dup_env)

    nul_env = protected / "nul.env"
    nul_env.write_bytes(b"APP_ENV=local\x00\n")
    with pytest.raises(ConfigurationError):
        read_trusted_dotenv(nul_env)

    # CI environment permanently blocks live qualification even if .env says APP_ENV=local.
    monkeypatch.setenv("CI", "true")
    with pytest.raises(ConfigurationError):
        load_live_qualification_settings(env_file, profile=openai_profile.qualification_profile)


def test_http_chat_app_rejects_live_providers_settings(protected: Path) -> None:
    env_file = _write_dotenv(protected, local_api_token=TOKEN)
    openai_profile = get_reviewed_profile("openai-gpt-6-luna-standard-2026-12", NOW)
    live_settings = load_live_qualification_settings(
        env_file, profile=openai_profile.qualification_profile
    )
    with Database.open() as db, pytest.raises(ConfigurationError):
        create_app(live_settings, db)


def test_reviewed_profiles_pricing_bounds_and_long_context() -> None:
    assert len(PROFILE_REVISIONS) == 6
    assert "deepseek-flash-nonthinking-2026-12" in PROFILE_REVISIONS
    for profile in (item for revisions in PROFILE_REVISIONS.values() for item in revisions):
        assert profile.qualification_profile.spend_cap_micro_usd <= 250_000
        assert profile.qualification_profile.max_retries == 0
        resolve_reviewed_profile(profile.destination, profile.pricing)

    luna = get_reviewed_profile("openai-gpt-6-luna-standard-2026-12", NOW)
    # Short context (1000 input + 500 output): (1000*100_000 + 500*500_000)/1M = 350 micro-USD.
    assert luna.pricing.tariff.charge(Meter(input_tokens=1000, output_tokens=500)) == 350
    # Long context (> 272_000 input): 2x input (200_000/1M) + 1.5x output (750_000/1M).
    assert (
        luna.pricing.tariff.charge(Meter(input_tokens=300_000, output_tokens=1000))
        == (300_000 * 200_000 + 1000 * 750_000 + 999_999) // 1_000_000
    )

    flash_lite = get_reviewed_profile("gemini-3.5-flash-lite-standard-2026-12", NOW)
    assert (
        flash_lite.pricing.tariff.charge(
            Meter(input_tokens=24, output_tokens=11, reasoning_output_tokens=2)
        )
        == (24 * 300_000 + 11 * 2_500_000 + 999_999) // 1_000_000
    )

    mutated = luna.pricing.model_copy(
        update={"revision": luna.pricing.revision.model_copy(update={"source": "tampered"})}
    )
    with pytest.raises(GatewayError, match="UNKNOWN_PRICING"):
        resolve_reviewed_profile(luna.destination, mutated)


def test_durable_live_ledger_persistence_across_providers_and_uncertain_hold(
    protected: Path,
) -> None:
    env_file = _write_dotenv(protected, local_api_token=TOKEN)
    openai_profile = get_reviewed_profile("openai-gpt-6-luna-standard-2026-12", NOW)
    gemini_profile = get_reviewed_profile("gemini-3.5-flash-lite-standard-2026-12", NOW)

    openai_settings = load_live_qualification_settings(
        env_file, profile=openai_profile.qualification_profile
    )
    gemini_settings = load_live_qualification_settings(
        env_file, profile=gemini_profile.qualification_profile
    )

    # In-memory DB cannot be used for open_durable_live_ledger or paid_live.
    mem_settings = Settings(local_api_token=TOKEN, app_env="test", database_url=":memory:")
    with pytest.raises(DatabaseError):
        with open_durable_live_ledger(mem_settings, project_root=protected):
            pytest.fail("unreachable")
    with Database.open() as mem_db:
        mem_gateway = ModelGateway(mem_db, clock=lambda: NOW)
        mem_gateway.ledger.write(lambda r: r.ensure_rate(openai_profile.pricing.revision))
        chat_id = uuid4()
        turn_id = uuid4()
        item = Content(
            text="Synthetic", scope="LIVE-03", classes=frozenset({Classification.SYNTHETIC_TEST})
        )
        req = ModelRequest(
            owner="owner",
            subject=turn_id,
            purpose="LIVE-03",
            messages=(Message(role="user", content=item),),
        )
        permit = RunAuthorization(
            id=uuid4(),
            owner="owner",
            subject=turn_id,
            approval_ref=uuid4(),
            profile=openai_profile.qualification_profile,
            price_revision=openai_profile.pricing.revision.id,
            cases=frozenset({"LIVE-03"}),
            deadline=NOW + timedelta(seconds=30),
            opt_in=True,
        )
        with asyncio.Runner(loop_factory=_loop) as runner:
            with pytest.raises(GatewayError, match="IN_MEMORY_LEDGER_DENIED"):
                runner.run(
                    mem_gateway.paid_live(
                        req,
                        openai_profile.destination,
                        (),
                        openai_profile.pricing,
                        permit,
                        openai_settings,
                        expected_version=2,
                    )
                )
        assert chat_id != turn_id

    # Session 1: OpenAI LIVE-01..03 on durable SQLite ledger.
    oa_bodies: list[dict[str, object]] = []
    with open_durable_live_ledger(openai_settings, project_root=protected) as db:
        with asyncio.Runner(loop_factory=_loop) as runner:
            oa_results = runner.run(
                run_authorized_provider_qualification(
                    db,
                    openai_settings,
                    openai_profile,
                    approval_ref=uuid4(),
                    clock=lambda: NOW,
                    inner_transport=_openai_chat_transport(oa_bodies),
                )
            )
    assert len(oa_results) == 3 and all(r.status == "PASS" for r in oa_results)
    assert len(oa_bodies) == 4
    oa_settled = sum(a.charge_micro_usd for r in oa_results for a in r.live_attempts)
    assert oa_settled > 0

    # Session 2: Reopen durable ledger for Gemini LIVE-01..03 and one timeout (UNCERTAIN hold).
    gg_bodies: list[dict[str, object]] = []
    with open_durable_live_ledger(gemini_settings, project_root=protected) as db:
        with asyncio.Runner(loop_factory=_loop) as runner:
            gg_results = runner.run(
                run_authorized_provider_qualification(
                    db,
                    gemini_settings,
                    gemini_profile,
                    approval_ref=uuid4(),
                    clock=lambda: NOW,
                    inner_transport=_gemini_transport(gg_bodies),
                )
            )
            # Re-verify idempotent ensure_rate rejects tariff mutation.
            tampered_rate = gemini_profile.pricing.revision.model_copy(
                update={"source": "tampered-source"}
            )
            with pytest.raises(Conflict):
                ModelGateway(db, clock=lambda: NOW).ledger.write(
                    lambda r: r.ensure_rate(tampered_rate)
                )

            # Inject a timeout to verify UNCERTAIN hold is preserved.
            timeout_results = runner.run(
                run_authorized_provider_qualification(
                    db,
                    gemini_settings,
                    gemini_profile,
                    approval_ref=uuid4(),
                    cases=("LIVE-03",),
                    clock=lambda: NOW,
                    inner_transport=_gemini_transport([], timeout_on_call=1),
                )
            )
    assert len(gg_results) == 3 and all(r.status == "PASS" for r in gg_results)
    assert gg_results[0].live_attempts[0].request_id == "gem-resp-1"
    assert timeout_results[0].status == "FAIL"
    assert timeout_results[0].live_attempts[0].settlement == "UNCERTAIN"
    expected_hold = gemini_profile.pricing.tariff.bound(
        gemini_profile.qualification_profile.input_tokens,
        gemini_profile.qualification_profile.output_tokens,
    )
    assert timeout_results[0].live_attempts[0].held_micro_usd == expected_hold
    gg_settled = sum(a.charge_micro_usd for r in gg_results for a in r.live_attempts)

    # Session 3: Reopen DB and confirm prior settlements + UNCERTAIN hold persist across restart.
    with open_durable_live_ledger(gemini_settings, project_root=protected) as db:
        balance = ModelGateway(db, clock=lambda: NOW).ledger.read(lambda r: r.balance("2026-12"))
        assert balance.settled == oa_settled + gg_settled
        assert balance.held == expected_hold
        assert balance.settled + balance.held + balance.available == OPERATIONAL_CEILING


def test_openai_responses_live_transport_shape_for_terra(protected: Path) -> None:
    env_file = _write_dotenv(protected, local_api_token=TOKEN)
    terra_profile = get_reviewed_profile("openai-gpt-6.1-terra-standard-2026-12", NOW)
    settings = load_live_qualification_settings(
        env_file, profile=terra_profile.qualification_profile
    )
    bodies: list[dict[str, object]] = []
    with open_durable_live_ledger(settings, project_root=protected) as db:
        with asyncio.Runner(loop_factory=_loop) as runner:
            results = runner.run(
                run_authorized_provider_qualification(
                    db,
                    settings,
                    terra_profile,
                    approval_ref=uuid4(),
                    clock=lambda: NOW,
                    inner_transport=_openai_responses_transport(bodies),
                )
            )
    assert len(results) == 3 and all(r.status == "PASS" for r in results)
    assert len(bodies) == 4


def test_live_transport_security_controls_and_denials(
    protected: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_file = _write_dotenv(protected, local_api_token=TOKEN)
    luna = get_reviewed_profile("openai-gpt-6-luna-standard-2026-12", NOW)
    settings = load_live_qualification_settings(env_file, profile=luna.qualification_profile)

    # 1. Fixture headers (x-fixture-no-send, x-fixture-billing-month) are ignored in live mode.
    def fake_429(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            headers={"x-fixture-no-send": "proven", "x-request-id": "req-429"},
            json={"error": {"message": "rate limit"}},
        )

    with open_durable_live_ledger(settings, project_root=protected) as db:
        with asyncio.Runner(loop_factory=_loop) as runner:
            res_429 = runner.run(
                run_authorized_provider_qualification(
                    db,
                    settings,
                    luna,
                    approval_ref=uuid4(),
                    cases=("LIVE-03",),
                    clock=lambda: NOW,
                    inner_transport=httpx.MockTransport(fake_429),
                )
            )
            assert res_429[0].status == "FAIL"
            assert res_429[0].live_attempts[0].settlement == "UNCERTAIN"

            # 2. Redirect responses are denied and retain UNCERTAIN hold.
            res_302 = runner.run(
                run_authorized_provider_qualification(
                    db,
                    settings,
                    luna,
                    approval_ref=uuid4(),
                    cases=("LIVE-03",),
                    clock=lambda: NOW,
                    inner_transport=httpx.MockTransport(
                        lambda _: httpx.Response(302, headers={"location": "https://192.0.2.1/"})
                    ),
                )
            )
            assert res_302[0].status == "FAIL"
            assert "REDIRECT_DENIED" in (res_302[0].reason or "")
            assert res_302[0].live_attempts[0].settlement == "UNCERTAIN"

            # 3. Exhausted spend cap rejects before send.
            tiny_profile = luna.qualification_profile.model_copy(update={"spend_cap_micro_usd": 1})
            tiny_settings = load_live_qualification_settings(env_file, profile=tiny_profile)
            tiny_reviewed = luna.model_copy(update={"qualification_profile": tiny_profile})
            with pytest.raises(GatewayError, match="BUDGET_DENIED"):
                runner.run(
                    run_authorized_provider_qualification(
                        db,
                        tiny_settings,
                        tiny_reviewed,
                        approval_ref=uuid4(),
                        cases=("LIVE-03",),
                        clock=lambda: NOW,
                        inner_transport=httpx.MockTransport(lambda _: pytest.fail("must not send")),
                    )
                )

            # 4. Credential in prompt is denied before reservation.
            gateway = ModelGateway(db, clock=lambda: NOW)
            gateway.ledger.write(lambda r: r.ensure_rate(luna.pricing.revision))
            conversations = ConversationManager(db)
            repo = ConversationRepository(db)
            chat = Conversation(
                id=uuid4(), owner_id="owner", title="Secret test", created_at=NOW, updated_at=NOW
            )
            repo.create(chat)
            turn = repo.queue_turn(
                TurnIntake(
                    conversation_id=chat.id,
                    owner_id="owner",
                    request_key="secret-test",
                    expected_revision=1,
                    content="Synthetic",
                    received_at=NOW,
                )
            )
            conversations.claim_generation("owner", chat.id, turn.id, 2, NOW)
            permit = RunAuthorization(
                id=uuid4(),
                owner="owner",
                subject=turn.id,
                approval_ref=uuid4(),
                profile=luna.qualification_profile,
                price_revision=luna.pricing.revision.id,
                cases=frozenset({"LIVE-03"}),
                deadline=NOW + timedelta(seconds=30),
                opt_in=True,
            )
            gateway.register_run(permit, luna.pricing)
            leaked = Content(
                text=f"Leak {SYNTHETIC_OPENAI_KEY}",
                scope="LIVE-03",
                classes=frozenset({Classification.SYNTHETIC_TEST}),
            )
            with pytest.raises(GatewayError, match="EGRESS_DENIED"):
                runner.run(
                    gateway.paid_live(
                        ModelRequest(
                            owner="owner",
                            subject=turn.id,
                            purpose="LIVE-03",
                            messages=(Message(role="user", content=leaked),),
                        ),
                        luna.destination,
                        (),
                        luna.pricing,
                        permit,
                        settings,
                        expected_version=3,
                        inner_transport=httpx.MockTransport(lambda _: pytest.fail("must not send")),
                    )
                )

            # 5. Ollama cannot use live=True.
            with pytest.raises(GatewayError, match="REAL_TRANSPORT_DISABLED"):
                runner.run(
                    exchange(
                        Destination(provider="ollama", model="fixture:small"),
                        ModelRequest(
                            owner="owner",
                            subject=turn.id,
                            purpose="LIVE-03",
                            messages=(
                                Message(
                                    role="user",
                                    content=Content(
                                        text="hello",
                                        scope="s",
                                        classes=frozenset({Classification.SYNTHETIC_TEST}),
                                    ),
                                ),
                            ),
                        ),
                        (None, ("hello",), None),
                        64,
                        before_send=lambda _: None,
                        evidence=WireEvidence(),
                        gate=gateway._gate.lock,
                        credential=settings.provider_credential("openai"),
                        live=True,
                    )
                )

            # 6. CI=true blocks paid_live and execute_live even with fully opted-in objects.
            monkeypatch.setenv("CI", "true")
            with pytest.raises(GatewayError, match="CI_LIVE_DISABLED"):
                runner.run(
                    LiveHarness(gateway).execute_live(
                        "LIVE-03",
                        permit,
                        luna.pricing,
                        settings,
                        expected_version=3,
                        inner_transport=httpx.MockTransport(lambda _: pytest.fail("must not send")),
                    )
                )


def test_live_harness_cli_list_profiles_and_guards(
    protected: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert harness_main(["--list-profiles"]) == 0
    out = json.loads(capsys.readouterr().out)
    keys = {entry["key"] for entry in out["profiles"]}
    assert "openai-gpt-6-luna-standard-2026-12" in keys
    assert "gemini-3.5-flash-lite-standard-2026-12" in keys

    env_file = _write_dotenv(protected, local_api_token=TOKEN)
    # Missing --confirm-live-spend fails closed.
    assert (
        harness_main(
            [
                "--execute",
                "--profile",
                "openai-gpt-6-luna-standard-2026-12",
                "--env-file",
                str(env_file),
                "--project-root",
                str(protected),
                "--approval-ref",
                str(uuid4()),
            ]
        )
        == 1
    )
    capsys.readouterr()

    # CI=true fails closed even with --confirm-live-spend.
    monkeypatch.setenv("CI", "true")
    assert (
        harness_main(
            [
                "--execute",
                "--profile",
                "openai-gpt-6-luna-standard-2026-12",
                "--env-file",
                str(env_file),
                "--project-root",
                str(protected),
                "--approval-ref",
                str(uuid4()),
                "--confirm-live-spend",
            ]
        )
        == 1
    )
    err = json.loads(capsys.readouterr().err)
    assert err == {"error": "CI_LIVE_DISABLED"}
    assert CASES == ("LIVE-01", "LIVE-02", "LIVE-03")
