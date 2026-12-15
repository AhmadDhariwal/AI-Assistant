import ctypes as c
import socket
from contextlib import contextmanager
from pathlib import Path

import pytest

from ai_assistant.llm.contracts import GatewayError
from ai_assistant.runtime import policy_verifier, windows_listener


@pytest.mark.parametrize("mismatch", [None, "nonce", "digest", "subject", "operation"])
def test_verifier_output_must_bind_the_fresh_request(monkeypatch, mismatch):
    @contextmanager
    def protected_file(name):
        assert name == "PolicyVerifier.exe"
        yield Path(name)

    def exchange(executable, query):
        assert executable.name == "PolicyVerifier.exe"
        data = query.model_dump()
        if mismatch is not None:
            data[mismatch] = "voice_ready" if mismatch == "operation" else "substituted"
        return policy_verifier.Query(**data).model_dump_json().encode()

    monkeypatch.setattr(policy_verifier, "protected_policy_file", protected_file)
    monkeypatch.setattr(policy_verifier, "_exchange", exchange)
    if mismatch is None:
        first = policy_verifier.verify("ollama", "model", "a" * 64, policy_verifier.Reply)
        second = policy_verifier.verify("ollama", "model", "a" * 64, policy_verifier.Reply)
        assert first.nonce != second.nonce
    else:
        with pytest.raises(GatewayError, match="RUNTIME_VERIFIER_DENIED"):
            policy_verifier.verify("ollama", "model", "a" * 64, policy_verifier.Reply)


def test_unprotected_policy_file_cannot_start_verifier(monkeypatch):
    @contextmanager
    def rejected_file(_name):
        raise OSError
        yield  # pragma: no cover

    monkeypatch.setattr(policy_verifier, "protected_policy_file", rejected_file)
    monkeypatch.setattr(
        policy_verifier, "_exchange", lambda *_: pytest.fail("Untrusted verifier launched")
    )
    with pytest.raises(GatewayError, match="RUNTIME_VERIFIER_UNAVAILABLE"):
        policy_verifier.verify("voice_ready", "voice", "a" * 64, policy_verifier.Reply)


@pytest.mark.parametrize("listener", ["loopback", "wildcard", "ipv6"])
def test_only_exact_ipv4_loopback_listener_is_admitted(monkeypatch, listener):
    port = socket.htons(11434)
    v4 = windows_listener._V4.pack(2, 0 if listener == "wildcard" else 0x0100007F, port, 0, 0, 321)
    v6 = (
        windows_listener._V6.pack(bytes(16), 0, port, bytes(16), 0, 0, 2, 123)
        if listener == "ipv6"
        else b""
    )

    def table(buffer, size_pointer, _sort, family, kind, _reserved):
        assert kind == 3
        rows = v4 if family == socket.AF_INET else v6
        data = (1 if rows else 0).to_bytes(4, "little") + rows
        size_pointer._obj.value = len(data)
        if buffer is None:
            return 122
        c.memmove(buffer, data, len(data))
        return 0

    monkeypatch.setattr(windows_listener.c, "WinDLL", lambda *_args, **_kw: None)
    monkeypatch.setattr(windows_listener, "_api", lambda *_: table)
    if listener == "loopback":
        assert windows_listener.ollama_listener_pid() == 321
    else:
        with pytest.raises(GatewayError, match="LOCAL_LISTENER_UNVERIFIED"):
            windows_listener.ollama_listener_pid()
