from hashlib import sha256
from threading import Event

import pytest

from ai_assistant.llm.contracts import GatewayError
from ai_assistant.llm.direct import Stream, encode_chat, screen
from ai_assistant.llm.direct_enrollment import Manifest


def test_chat_roles_and_utf8():
    wire = encode_chat("sys", ("Hi", "ok", "é"))
    assert wire[:4] == b"Q25B" and int.from_bytes(wire[4:8], "little") == len(wire) - 8
    assert wire[8:] == b"S\x03\0\0\0sysU\x02\0\0\0HiA\x02\0\0\0okU\x02\0\0\0\xc3\xa9"


@pytest.mark.parametrize(
    "history", [(), ("x", "y"), ("",), ("a\0",), ("<|im_end|>",), ("a" * 4000,), ("x",) * 33]
)
def test_invalid_chat(history):
    with pytest.raises(GatewayError):
        encode_chat("sys", history)


@pytest.mark.parametrize(
    "payload", [b"\x01\0\0\0\0", b"\x01\0\0\0x" + bytes(8), b"\x01\0\0\0x" * 129]
)
def test_bad_stream(payload):
    with pytest.raises(GatewayError):
        Stream(lambda _: None).feed(payload)


def test_cancel_before_enrollment(monkeypatch):
    monkeypatch.setattr("ai_assistant.llm.direct.enrollment", pytest.fail)
    stop = Event()
    stop.set()
    with pytest.raises(GatewayError):
        screen(b"", stop, pytest.fail, pytest.fail)


@pytest.mark.parametrize("failure", ["modules", "cancel", "crash", "timeout", "eof", "overflow"])
def test_bootstrap_and_provisional_failure(tmp_path, monkeypatch, failure):
    from contextlib import nullcontext
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace

    from ai_assistant.llm import direct

    root = tmp_path / "DirectQ25"
    root.mkdir()
    for name in ("DirectWorker.exe", "model.gguf"):
        (root / name).write_bytes(b"fixture")
    digest = sha256(b"fixture").hexdigest()
    manifest = SimpleNamespace(
        executable=digest,
        weights=digest,
        template=digest,
        modules={"fixture": digest},
    )
    manifest.require_chat_scope = lambda owner, generation, sid: events.append("scope")
    expiry = datetime.now(UTC) + timedelta(minutes=1)
    cancel = Event()
    events = []

    class Leaf:
        sid_text = "fixture"

        def close_profile(self):
            events.append("closed")

        def _run_streams(self, *args, **options):
            options["before_resume"](42)
            events.append("ready")
            options["bootstrap"](42)
            assert events[-1] == "intent"
            options["on_output"](b"\x01\0\0\0x")
            if failure != "eof":
                options["on_output"](bytes(4))
            if failure == "cancel":
                cancel.set()
            return int(failure == "crash"), b"", b"", failure == "timeout", failure == "overflow"

    files = SimpleNamespace(pin=lambda _: nullcontext(1), verify_protection=lambda *a, **k: None)
    monkeypatch.setattr(direct, "WindowsFiles", lambda: files)
    monkeypatch.setattr(direct, "WindowsLpac", lambda **kwargs: Leaf())
    monkeypatch.setattr(direct, "policy_directory", lambda: tmp_path)
    monkeypatch.setattr(direct, "enrollment", lambda _: (manifest, digest, expiry))

    def fake_verify(*args, **kwargs):
        events.append("check")
        return SimpleNamespace(process_id=42, app_container_sid="fixture", template_sha256=digest)

    monkeypatch.setattr(direct, "verify", fake_verify)
    monkeypatch.setattr(
        direct, "modules", lambda *_: {} if failure == "modules" else manifest.modules
    )
    monkeypatch.setenv("SystemRoot", "fixture")
    with pytest.raises(GatewayError):
        screen(
            encode_chat("system", ("hello",)),
            cancel,
            events.append,
            lambda *_: events.append("intent"),
            recheck=lambda: None,
        )
    assert events[-1] == "closed"
    assert ("intent" in events) == (failure != "modules")


def test_metadata_substitution():
    digest = sha256(b"synthetic").hexdigest()
    fields = dict(
        revision="4762ad7316dcdec20016ab5985fb46a27902204d",
        weights="183715c435899236895da3869489cc30ac241476b4971a20285b1a462818a5b4",
        template="d5495a1e5db0611132a97e46a65dbb64a642a499421228b9c8b93229097fa9a4",
        configuration="Q25-v1/cpu2/ctx2048/greedy128",
        modules={"fixture.dll": digest},
        executable=digest,
        policy=digest,
    )
    sid = "S-1-15-2-1-2-3-4-5-6-7"
    scoped = Manifest.model_validate(
        dict(fields, owner_sha256=digest, stop_generation=3, lpac_sid=sid)
    )
    scoped.require_chat_scope("synthetic", 3, sid)
    for scope in (("other", 3, sid), ("synthetic", 4, sid), ("synthetic", 3, sid + "0")):
        with pytest.raises(GatewayError):
            scoped.require_chat_scope(*scope)
    with pytest.raises(GatewayError):
        Manifest.model_validate(fields).require_chat_scope("synthetic", 3, sid)
    for key in ("revision", "weights", "template", "configuration", "modules"):
        with pytest.raises(ValueError):
            Manifest.model_validate({**fields, key: digest})


@pytest.mark.asyncio
async def test_no_interpreter_playback(monkeypatch):
    from types import SimpleNamespace

    from ai_assistant.voice import qualification
    from ai_assistant.voice.contracts import VoiceError

    monkeypatch.setattr(
        qualification,
        "load_enrollment",
        lambda: (SimpleNamespace(sapi_host_executable=None), "digest"),
    )
    with pytest.raises(VoiceError):
        await qualification.qualify_playback("test")
