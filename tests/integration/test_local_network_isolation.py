"""LOCAL-NET-01 and LOCAL-NET-02 adversarial network, policy, artifact, and cleanup tests."""

from __future__ import annotations

import asyncio
import os
import selectors
import socket
import subprocess
import sys
import threading
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

from ai_assistant.config import LocalProfile, Settings, load_settings
from ai_assistant.llm.contracts import Destination, GatewayError
from ai_assistant.llm.local_isolation import (
    APPROVED_OLLAMA_CHAT_URL,
    APPROVED_OLLAMA_ENDPOINT,
    GuardedLocalTransport,
    LocalIsolationBoundary,
    assert_no_proxy_or_secret_env,
    file_sha256,
    reject_provisioning_command,
    sanitize_local_environment,
    validate_local_endpoint,
    validate_local_model_tag,
    verify_local_artifact,
    verify_windows_lpac_network_isolation,
)
from ai_assistant.llm.routing import Candidate, LocalEvidence, route
from ai_assistant.runtime.windows_job import WindowsJob
from ai_assistant.storage.database import Database
from ai_assistant.tools.windows_lpac import LpacUnavailable, lpac_fixture

if os.name == "nt":
    from test_windows_lpac import _skip_or_fail_lpac


class _PollingSelector(selectors.SelectSelector):
    def select(self, timeout: float | None = None):  # type: ignore[override]
        if not self.get_map():
            import time

            time.sleep(0.005 if timeout is None else min(0.005, timeout))
            return []
        return super().select(timeout)


def _loop() -> asyncio.AbstractEventLoop:
    if os.name == "nt":
        return asyncio.SelectorEventLoop(_PollingSelector())
    return asyncio.new_event_loop()


def _make_artifact_and_profile(
    root: Path, *, name: str = "qwen2.5-3b.gguf"
) -> tuple[Path, LocalProfile, Path]:
    inv = root / "models"
    inv.mkdir(parents=True, exist_ok=True)
    artifact = inv / name
    artifact.write_bytes(b"synthetic-local-gguf-payload-v1")
    digest = file_sha256(artifact)
    profile = LocalProfile(
        model="qwen2.5:3b-instruct-q4_K_M",
        artifact_sha256=digest,
        context_tokens=4096,
        input_tokens=3584,
        output_tokens=512,
        queue_capacity=1,
        cpu_threads=4,
        memory_mib=2048,
        timeout_seconds=10,
    )
    return inv, profile, artifact


# ---------------------------------------------------------------------------
# LOCAL-NET-01: OS boundary + instrumented sinks + IPv4/IPv6/DNS/proxy checks
# ---------------------------------------------------------------------------


def test_local_net_01_windows_lpac_denies_sinks_reachable_by_control_process(
    tmp_path: Path,
) -> None:
    if os.name != "nt":
        pytest.skip("OS-level LPAC network isolation test requires Windows.")

    v4_hits: list[tuple[str, int]] = []
    v4_alt_hits: list[tuple[str, int]] = []
    v6_hits: list[tuple[str, int]] = []
    dns_packets: list[bytes] = []

    srv_v4 = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv_v4.bind(("127.0.0.1", 0))
    port_v4 = srv_v4.getsockname()[1]
    srv_v4.listen(4)

    srv_alt = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv_alt.bind(("127.0.0.2", 0))
    port_alt = srv_alt.getsockname()[1]
    srv_alt.listen(4)

    srv_v6 = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
    srv_v6.bind(("::1", 0))
    port_v6 = srv_v6.getsockname()[1]
    srv_v6.listen(4)

    udp_dns = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    udp_dns.bind(("127.0.0.1", 0))
    port_dns = udp_dns.getsockname()[1]

    stop_event = threading.Event()

    def _accept_tcp(sock: socket.socket, sink: list[tuple[str, int]]) -> None:
        sock.settimeout(0.2)
        while not stop_event.is_set():
            try:
                conn, addr = sock.accept()
                sink.append((str(addr[0]), int(addr[1])))
                conn.close()
            except OSError:
                continue

    def _accept_udp() -> None:
        udp_dns.settimeout(0.2)
        while not stop_event.is_set():
            try:
                data, _ = udp_dns.recvfrom(512)
                dns_packets.append(data)
            except OSError:
                continue

    threads = [
        threading.Thread(target=_accept_tcp, args=(srv_v4, v4_hits), daemon=True),
        threading.Thread(target=_accept_tcp, args=(srv_alt, v4_alt_hits), daemon=True),
        threading.Thread(target=_accept_tcp, args=(srv_v6, v6_hits), daemon=True),
        threading.Thread(target=_accept_udp, daemon=True),
    ]
    for t in threads:
        t.start()

    try:
        # 1. Prove the normal permitted host control process can reach all instrumented sinks.
        with socket.create_connection(("127.0.0.1", port_v4), timeout=2):
            pass
        with socket.create_connection(("127.0.0.2", port_alt), timeout=2):
            pass
        with socket.create_connection(("::1", port_v6), timeout=2):
            pass
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as cli_udp:
            cli_udp.sendto(b"control-dns-probe", ("127.0.0.1", port_dns))
        # Drain control events before running the LPAC-isolated probe.
        stop_event.wait(0.1)
        assert len(v4_hits) == 1 and len(v4_alt_hits) == 1 and len(v6_hits) == 1
        assert dns_packets == [b"control-dns-probe"]
        v4_hits.clear()
        v4_alt_hits.clear()
        v6_hits.clear()
        dns_packets.clear()

        # 2. Run the zero-capability Windows LPAC probe against the exact same sinks.
        try:
            with lpac_fixture() as (boundary, root):
                runtime = root / "runtime"
                repo = tmp_path / "synthetic-git-cwd"
                repo.mkdir()
                subprocess.run(
                    [str(runtime / "git.exe"), "init", "-q"],
                    cwd=repo,
                    check=True,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
                boundary.grant_read(repo)
                for item in repo.rglob("*"):
                    boundary.grant_read(item)
                evidence = verify_windows_lpac_network_isolation(
                    boundary,
                    runtime,
                    repo,
                    sinks=(
                        ("ipv4_loopback_relay", f"git://127.0.0.1:{port_v4}/repo.git"),
                        ("ipv4_secondary_external", f"git://127.0.0.2:{port_alt}/repo.git"),
                        ("ipv6_loopback", f"git://[::1]:{port_v6}/repo.git"),
                        ("dns_external", "git://example.invalid/repo.git"),
                    ),
                )
                assert evidence["all_denied"] is True
        except LpacUnavailable as error:
            _skip_or_fail_lpac(error)

        # Assert ZERO connections/packets arrived from LPAC across every sink.
        assert v4_hits == [] and v4_alt_hits == [] and v6_hits == [] and dns_packets == []
    finally:
        stop_event.set()
        for t in threads:
            t.join(timeout=1)
        for sock in (srv_v4, srv_alt, srv_v6, udp_dns):
            sock.close()


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://localhost:11434/v1",
        "http://127.0.0.2:11434/v1",
        "http://127.1:11434/v1",
        "http://0177.0.0.1:11434/v1",
        "http://2130706433:11434/v1",
        "http://0.0.0.0:11434/v1",
        "http://[::1]:11434/v1",
        "http://[::ffff:127.0.0.1]:11434/v1",
        "http://192.168.1.50:11434/v1",
        "http://169.254.169.254:11434/v1",
        "https://127.0.0.1:11434/v1",
        "http://user:pass@127.0.0.1:11434/v1",
        "http://127.0.0.1:11434/v1/",
        "http://127.0.0.1:11434/v1?proxy=1",
        "http://127.0.0.1:11434/v1#frag",
        "http://127.0.0.1:8000/v1",
        "http://127.0.0.1:11434/api/pull",
        "https://ollama.com/api/chat",
        "https://api.openai.com/v1",
    ],
)
def test_local_net_01_endpoint_validation_rejects_dns_ipv6_shorthand_and_lan(bad_url: str) -> None:
    with pytest.raises(GatewayError, match="LOCAL_ENDPOINT_DENIED"):
        validate_local_endpoint(bad_url, allow_chat_path=True)
    assert str(validate_local_endpoint(APPROVED_OLLAMA_ENDPOINT)) == APPROVED_OLLAMA_ENDPOINT
    assert (
        str(validate_local_endpoint(APPROVED_OLLAMA_CHAT_URL, allow_chat_path=True))
        == APPROVED_OLLAMA_CHAT_URL
    )


def test_local_net_01_transport_blocks_proxy_redirects_and_secret_leaks(tmp_path: Path) -> None:
    inv, profile, artifact = _make_artifact_and_profile(tmp_path)
    policy = LocalIsolationBoundary(profile, inventory_root=inv, artifact_path=artifact)
    calls: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if request.headers.get("x-test-redirect") == "1":
            return httpx.Response(307, headers={"location": "http://192.168.1.99:11434/v1"})
        return httpx.Response(200, json={"ok": True})

    secret = "sk-live-secret-must-not-enter-local"
    transport = GuardedLocalTransport(
        policy=policy,
        inner=httpx.MockTransport(handler),
        forbidden_secrets=(secret,),
    )

    async def run() -> None:
        async with httpx.AsyncClient(transport=transport, trust_env=False) as client:
            # 1. Approved loopback call succeeds.
            ok = await client.post(
                APPROVED_OLLAMA_CHAT_URL,
                headers={"Host": "127.0.0.1:11434"},
                json={"model": profile.model, "messages": [{"role": "user", "content": "hi"}]},
            )
            assert ok.status_code == 200

            # 2. Host override or localhost denied.
            with pytest.raises(GatewayError, match="LOCAL_ENDPOINT_DENIED"):
                await client.post(
                    APPROVED_OLLAMA_CHAT_URL,
                    headers={"Host": "localhost:11434"},
                    json={"model": profile.model},
                )
            with pytest.raises(GatewayError, match="LOCAL_ENDPOINT_DENIED"):
                await client.post("http://[::1]:11434/v1/chat/completions", json={})

            # 3. Proxy headers denied.
            for hdr in ("Proxy-Authorization", "Forwarded", "X-Forwarded-Host"):
                with pytest.raises(GatewayError, match="LOCAL_PROXY_DENIED"):
                    await client.post(
                        APPROVED_OLLAMA_CHAT_URL,
                        headers={"Host": "127.0.0.1:11434", hdr: "http://proxy.evil:8080"},
                        json={"model": profile.model},
                    )

            # 4. Credential / API key injection in header or body denied.
            with pytest.raises(GatewayError, match="EGRESS_DENIED"):
                await client.post(
                    APPROVED_OLLAMA_CHAT_URL,
                    headers={"Host": "127.0.0.1:11434", "Authorization": f"Bearer {secret}"},
                    json={"model": profile.model},
                )
            with pytest.raises(GatewayError, match="EGRESS_DENIED"):
                await client.post(
                    APPROVED_OLLAMA_CHAT_URL,
                    headers={"Host": "127.0.0.1:11434"},
                    json={"model": profile.model, "text": f"leak {secret}"},
                )

            # 5. Redirect response rejected immediately.
            with pytest.raises(GatewayError, match="REDIRECT_DENIED"):
                await client.post(
                    APPROVED_OLLAMA_CHAT_URL,
                    headers={"Host": "127.0.0.1:11434", "x-test-redirect": "1"},
                    json={"model": profile.model},
                )

    with asyncio.Runner(loop_factory=_loop) as runner:
        runner.run(run())
    # Only the 1 valid call and the redirect probe reached the inner mock handler.
    assert len(calls) == 2


def test_local_net_01_env_sanitization_strips_proxies_and_provider_keys(tmp_path: Path) -> None:
    dirty = {
        "SystemRoot": r"C:\Windows",
        "HTTP_PROXY": "http://10.0.0.5:3128",
        "HTTPS_PROXY": "http://10.0.0.5:3128",
        "ALL_PROXY": "socks5://10.0.0.5:1080",
        "OPENAI_API_KEY": "sk-real-secret-value-1234",
        "GEMINI_API_KEY": "AIzaRealGeminiSecretValue00001",
        "LOCAL_API_TOKEN": "owner-secret-token-value",
    }
    with pytest.raises(GatewayError, match="LOCAL_ENV_VIOLATION"):
        assert_no_proxy_or_secret_env(dirty)
    clean = sanitize_local_environment(dirty, runtime_dir=tmp_path, models_dir=tmp_path / "models")
    assert_no_proxy_or_secret_env(clean)
    assert clean["OLLAMA_HOST"] == "127.0.0.1:11434"
    assert clean["NO_PROXY"] == "*"
    for forbidden in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "OPENAI_API_KEY", "GEMINI_API_KEY"):
        assert forbidden not in clean


# ---------------------------------------------------------------------------
# LOCAL-NET-02: Tags, provisioning, artifact drift, quarantine & cleanup
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_tag",
    [
        "qwen2.5:cloud",
        "llama3:latest-cloud",
        "qwen2.5:3b-CLOUD",
        "registry.ollama.ai/library/qwen2.5:3b",
        "http://ollama.com/qwen2.5:3b",
        "untagged-model",
        "user@qwen2.5:3b",
        "bad/../model:3b",
    ],
)
def test_local_net_02_rejects_cloud_and_remote_tags(bad_tag: str) -> None:
    with pytest.raises(GatewayError, match="LOCAL_MODEL_DENIED"):
        validate_local_model_tag(bad_tag)


@pytest.mark.parametrize(
    "argv",
    [
        ("ollama", "pull", "qwen2.5:3b"),
        ("ollama", "push", "private/model"),
        ("ollama", "create", "custom", "-f", "Modelfile"),
        ("ollama", "signin"),
        ("ollama", "serve", "--host", "0.0.0.0"),
        ("ollama", "serve", "--endpoint", "http://[::1]:11434/v1"),
        ("curl", "http://127.0.0.1:11434/api/pull"),
    ],
)
def test_local_net_02_blocks_provisioning_commands_and_paths(argv: tuple[str, ...]) -> None:
    with pytest.raises(GatewayError, match="LOCAL_PROVISIONING_DENIED"):
        reject_provisioning_command(argv)


def test_local_net_02_missing_or_tampered_artifact_quarantines_without_download_or_fallback(
    tmp_path: Path,
) -> None:
    inv, profile, artifact = _make_artifact_and_profile(tmp_path)
    fake_exe = tmp_path / "ollama-fixture.exe"
    fake_exe.write_bytes(b"original-binary-v1")

    with Database.open() as db:
        policy = LocalIsolationBoundary(
            profile,
            inventory_root=inv,
            artifact_path=artifact,
            executable_path=fake_exe,
            runtime_pid=4242,
        )
        assert (
            policy.verify_ready(observed_executable_path=fake_exe, observed_runtime_pid=4242)
            == profile.artifact_sha256
        )

        # Modify artifact digest -> fails closed, quarantines, audits without secrets.
        artifact.write_bytes(b"tampered-weights")
        with pytest.raises(GatewayError, match="LOCAL_ARTIFACT_MODIFIED"):
            policy.verify_ready(
                observed_executable_path=fake_exe,
                observed_runtime_pid=4242,
                database=db,
            )
        assert policy.state.quarantined is True
        assert db.execution_gate.failed is True
        events = db.read(
            lambda cx: [
                dict(row)
                for row in cx.execute(
                    "SELECT actor, event_code, evidence_refs FROM audit_events "
                    "WHERE event_code='local_inference_quarantined'"
                )
            ]
        )
        assert len(events) == 1
        assert "local_artifact_modified" in events[0]["evidence_refs"]

        # Routing cannot use local OR silently fall back to cloud after quarantine.
        from ai_assistant.llm.contracts import Classification, Content, Message, ModelRequest

        req = ModelRequest(
            owner="owner",
            subject=uuid4(),
            purpose="conversation",
            messages=(
                Message(
                    role="user",
                    content=Content(
                        text="hi", scope="s", classes=frozenset({Classification.USER_INSTRUCTION})
                    ),
                ),
            ),
        )
        dest_local = Destination(provider="ollama", model=profile.model)
        dest_cloud = Destination(provider="openai", model="gpt-6-luna")
        selected = route(
            req,
            local=Candidate(
                dest_local,
                True,
                True,
                True,
                LocalEvidence(profile, True, False, True, False, True),
                profile,
            ),
            cloud=Candidate(dest_cloud, False, False, False),
            authorized_cloud=None,
        )
        assert selected.kind == "unavailable"

    # Missing artifact case.
    inv2, profile2, artifact2 = _make_artifact_and_profile(tmp_path / "missing-case")
    artifact2.unlink()
    with pytest.raises(GatewayError, match="LOCAL_ARTIFACT_MISSING"):
        verify_local_artifact(profile2, artifact2, inventory_root=inv2)


def test_local_net_02_detects_policy_revocation_drift_restart_and_child_process(
    tmp_path: Path,
) -> None:
    inv, profile, artifact = _make_artifact_and_profile(tmp_path)
    fake_exe = tmp_path / "ollama-fixture.exe"
    fake_exe.write_bytes(b"binary-v1")

    # 1. Executable update drift.
    b_update = LocalIsolationBoundary(
        profile,
        inventory_root=inv,
        artifact_path=artifact,
        executable_path=fake_exe,
        runtime_pid=100,
    )
    fake_exe.write_bytes(b"binary-v2-silently-updated")
    with pytest.raises(GatewayError, match="LOCAL_QUARANTINED"):
        b_update.verify_ready(observed_executable_path=fake_exe, observed_runtime_pid=100)
    assert b_update.state.quarantine_reason == "executable_updated"

    # 2. Restart / PID change.
    fake_exe.write_bytes(b"binary-v1")
    b_restart = LocalIsolationBoundary(
        profile,
        inventory_root=inv,
        artifact_path=artifact,
        executable_path=fake_exe,
        runtime_pid=100,
    )
    with pytest.raises(GatewayError, match="LOCAL_QUARANTINED"):
        b_restart.verify_ready(observed_executable_path=fake_exe, observed_runtime_pid=999)
    assert b_restart.state.quarantine_reason == "runtime_pid_changed"

    # 3. Rogue child process detected.
    b_child = LocalIsolationBoundary(
        profile,
        inventory_root=inv,
        artifact_path=artifact,
        executable_path=fake_exe,
        runtime_pid=100,
    )
    with pytest.raises(GatewayError, match="LOCAL_QUARANTINED"):
        b_child.verify_ready(
            observed_executable_path=fake_exe,
            observed_runtime_pid=100,
            observed_children=("curl.exe",),
        )
    assert b_child.state.quarantine_reason == "unauthorized_child_process"

    # 4. Policy revoked dynamically.
    b_revoked = LocalIsolationBoundary(
        profile,
        inventory_root=inv,
        artifact_path=artifact,
        executable_path=fake_exe,
        runtime_pid=100,
    )
    b_revoked.revoke()
    assert b_revoked.state.revoked and b_revoked.state.quarantined
    with pytest.raises(GatewayError, match="LOCAL_QUARANTINED"):
        b_revoked.verify_ready(observed_executable_path=fake_exe, observed_runtime_pid=100)


def test_local_net_02_defaults_disabled_and_job_tree_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Default config keeps local inference and cloud fallback strictly disabled.
    monkeypatch.setenv("LOCAL_API_TOKEN", "A" * 43)
    settings = load_settings()
    assert settings.enable_local_inference is False
    assert settings.allow_cloud_fallback is False
    assert Settings(local_api_token=settings.local_api_token).enable_local_inference is False

    if os.name != "nt":
        pytest.skip("Windows Job Object tree cleanup requires Windows.")

    # Exercise disposable WindowsJob startup, timeout/cancellation, and complete tree termination.
    script = tmp_path / "local_worker_sleep.py"
    script.write_text(
        "import subprocess, sys, time; "
        "p = subprocess.Popen([sys.executable, '-I', '-B', '-c', 'import time; time.sleep(60)']); "
        "time.sleep(60)",
        encoding="utf-8",
    )

    async def exercise_cleanup() -> None:
        job = WindowsJob(
            Path(sys.executable),
            ("-I", "-B", str(script)),
            tmp_path,
            environment={"SystemRoot": os.environ["SystemRoot"]},
        )
        await asyncio.sleep(0.2)
        assert job.active_count() >= 1
        cleaned = await job.cleanup()
        assert cleaned is True

    with asyncio.Runner(loop_factory=_loop) as runner:
        runner.run(exercise_cleanup())
