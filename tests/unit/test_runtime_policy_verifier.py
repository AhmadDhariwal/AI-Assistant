import ctypes as c
import socket
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from ai_assistant.llm import runtime_admission
from ai_assistant.llm.contracts import GatewayError
from ai_assistant.runtime import policy_verifier, windows_listener
from ai_assistant.voice import enrollment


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


def test_verifier_rejects_ambiguous_json(monkeypatch):
    @contextmanager
    def protected_file(_name):
        yield Path("PolicyVerifier.exe")

    def exchange(_executable, query):
        data = query.model_dump_json()
        return (data[:-1] + ',"nonce":"' + query.nonce + '"}').encode()

    monkeypatch.setattr(policy_verifier, "protected_policy_file", protected_file)
    monkeypatch.setattr(policy_verifier, "_exchange", exchange)
    with pytest.raises(GatewayError, match="RUNTIME_VERIFIER_UNAVAILABLE"):
        policy_verifier.verify("ollama", "model", "a" * 64, policy_verifier.Reply)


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


@pytest.mark.parametrize("drift", [None, "expired", "runner", "inventory"])
def test_screening_approval_is_distinct_from_production(monkeypatch, drift):
    now = datetime.now(UTC)
    fingerprint = "a" * 64
    identity = runtime_admission.RuntimeIdentity(
        host=fingerprint,
        executable=fingerprint,
        manifest=fingerprint,
        inventory=fingerprint,
        model_artifact=fingerprint,
        configuration=fingerprint,
        network_policy=fingerprint,
        process_id=21,
        process_created=10,
    )
    scope = runtime_admission.IsolationApproval(
        identity=identity,
        local_net_01_report=fingerprint,
        local_net_02_report=fingerprint,
        owner_decision=fingerprint,
        issued_at=now - timedelta(minutes=2),
        expires_at=now + timedelta(minutes=2),
    )
    with pytest.raises(ValidationError, match="hw_01_report"):
        runtime_admission.RuntimeApproval.model_validate(scope.model_dump())
    observed = identity
    if drift == "expired":
        scope = scope.model_copy(update={"expires_at": now - timedelta(seconds=1)})
    if drift == "inventory":
        observed = observed.model_copy(update={"inventory": "b" * 64})
    reply = runtime_admission.ScreeningEvidence(
        nonce=fingerprint,
        operation="ollama_screening",
        subject="fixture:model",
        digest=fingerprint,
        observed=observed,
        observed_at=now,
        listener_image="fixture",
        runners=(),
        approval=scope,
    )

    def verify(action, subject, scope_digest, kind):
        assert (action, subject, scope_digest) == (
            "ollama_screening",
            "fixture:model",
            fingerprint,
        )
        assert kind is runtime_admission.ScreeningEvidence
        return reply

    def observe(_evidence):
        if drift == "runner":
            raise GatewayError("LOCAL_PROCESS_CHANGED")

    monkeypatch.setattr(runtime_admission, "verify", verify)
    monkeypatch.setattr(runtime_admission, "check_live_processes", observe)
    if drift is None:
        runtime_admission.require_screening("fixture:model", fingerprint, fingerprint, fingerprint)
    else:
        with pytest.raises(GatewayError):
            runtime_admission.require_screening(
                "fixture:model", fingerprint, fingerprint, fingerprint
            )


def test_voice_qualification_proof_cannot_open_ordinary_voice(monkeypatch):
    digest = "a" * 64
    now = datetime.now(UTC)
    proof = enrollment.VoiceIsolationEvidence(
        nonce=digest,
        operation="voice_qualification",
        subject="voice",
        digest=digest,
        local_net_01_report=digest,
        local_net_02_report=digest,
        owner_decision=digest,
        observed_at=now,
        expires_at=now + timedelta(seconds=5),
    )

    def verify(operation, subject, actual, response):
        assert subject == "voice" and digest == actual
        if operation != proof.operation:
            raise GatewayError("RUNTIME_VERIFIER_DENIED")
        return response.model_validate(proof.model_dump())

    with pytest.raises(ValidationError, match="voice_02_report"):
        enrollment.VoiceEvidence.model_validate(proof.model_dump())
    monkeypatch.setattr(enrollment, "verify", verify)
    enrollment.require_voice_qualification(digest)
    with pytest.raises(GatewayError, match="RUNTIME_VERIFIER_DENIED"):
        enrollment.require_voice_policy(digest)
