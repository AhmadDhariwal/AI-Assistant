from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from hashlib import sha256
from multiprocessing import get_context
from pathlib import Path
from threading import Event
from time import monotonic_ns

import pytest

from ai_assistant.desktop.cooperative import FixturePermit
from ai_assistant.llm.contracts import GatewayError
from ai_assistant.llm.direct import MODEL, ScreeningBuild, Stream, encode_case, screen, verify_files
from ai_assistant.voice.contracts import VoiceError
from ai_assistant.voice.qualification import _RestrictedWhisper
from ai_assistant.voice.whisper import WhisperArtifacts

SUITE = Path("tests/fixtures/local_model_screening_v1.json").read_bytes()


def test_scope_and_disabled():
    payload = encode_case(SUITE, "greeting", MODEL)
    assert payload[:4] == b"Q25A" and int.from_bytes(payload[4:8], "little") == len(payload) - 8
    for data, model in [(SUITE + b" ", MODEL), (SUITE, "qwen3"), (SUITE, "other")]:
        with pytest.raises(GatewayError):
            encode_case(data, "greeting", model)
    with pytest.raises(GatewayError, match="DIRECT_UNQUALIFIED"):
        screen(payload, Event(), pytest.fail, lambda *_: pytest.fail())


def test_gateway_synthetic_intent_and_slot_recovery(monkeypatch):
    from ai_assistant.llm.gateway import ModelGateway
    from ai_assistant.storage.database import Database

    def synthetic(payload, cancel, emit, intent, *, recheck):
        recheck()
        assert payload.startswith(b"Q25A")
        intent("a" * 64, "b" * 64)
        stream = Stream(emit)
        stream.feed(b"\x02\0\0\0ok\0\0\0\0")
        stream.finish()

    with Database.open() as database:
        gateway = ModelGateway(database)
        result = []
        with pytest.raises(GatewayError, match="DIRECT_UNQUALIFIED"):
            gateway.screen_direct(SUITE, "greeting", MODEL, Event(), result.append)
        monkeypatch.setattr("ai_assistant.llm.direct.screen", synthetic)
        gateway.screen_direct(SUITE, "greeting", MODEL, Event(), result.append)
        assert result == ["ok"]


def test_stream():
    result = []
    stream = Stream(result.append)
    for byte in b"\x01\0\0\0\xc3\x01\0\0\0\xa9\0\0\0\0":
        stream.feed(bytes([byte]))
    stream.finish()
    assert result == ["é"]


@pytest.mark.parametrize(
    "payload",
    [b"", b"\0" * 4, b"\x81\0\0\0", b"\x01\0\0\0x", b"\0" * 8, b"x" * 32769, b"\x01\0\0\0\xff"],
)
def test_reject_frames(payload):
    stream = Stream(lambda _: None)
    with pytest.raises((GatewayError, UnicodeError)):
        stream.feed(payload)
        stream.finish()


@pytest.mark.parametrize("name", ["model.gguf", "DirectWorker.exe", "foreign.dll"])
def test_substitution(tmp_path, name):
    for file in ("DirectWorker.exe", "model.gguf"):
        (tmp_path / file).write_bytes(b"original")
    digest = sha256(b"original").hexdigest()
    build = ScreeningBuild(digest, digest, datetime.now(UTC), lambda _: None)
    verify_files(tmp_path, build)
    (tmp_path / name).write_bytes(b"changed")
    with pytest.raises(GatewayError):
        verify_files(tmp_path, build)


def permit():
    return FixturePermit("fixture", monotonic_ns() + 5_000_000_000)


def _fixture_child(gate, token, ready, proceed, changed):
    ready.set()
    if proceed.wait(10):
        gate.consume(token, "fixture", lambda: changed.set() or True)


@pytest.mark.parametrize("stop", [True, False])
def test_spawned_fixture_effect(stop):
    context = get_context("spawn")
    ready, proceed, changed = (context.Event() for _ in range(3))
    gate = FixturePermit("fixture", monotonic_ns() + 30_000_000_000)
    token = gate.claim()
    child = context.Process(target=_fixture_child, args=(gate, token, ready, proceed, changed))
    child.start()
    try:
        assert ready.wait(15)
        if stop:
            gate.stop()
        proceed.set()
        child.join(10)
        assert child.exitcode == 0
        assert changed.is_set() is not stop
        assert not gate.consume(token, "fixture", pytest.fail)
    finally:
        if child.is_alive():
            child.terminate()
            child.join(5)


def test_leaf_limits_before_windows_calls():
    from ai_assistant.tools.registry import Denied
    from ai_assistant.tools.windows_lpac import WindowsLpac

    leaf = object.__new__(WindowsLpac)
    for payload in (b"", b"x" * 1048577, b"unapproved"):
        with pytest.raises(Denied):
            leaf._run_streams(Path("unused"), (), Path("."), {}, payload=payload)


def test_stop_before_claim():
    gate = permit()
    gate.stop()
    with pytest.raises(PermissionError):
        gate.claim()
    with pytest.raises(PermissionError):
        FixturePermit("fixture", 0).claim()


@pytest.mark.parametrize("phase", ["claimed", "invoked", "stale", "wrong"])
def test_stop_or_substitution(phase):
    gate = permit()
    token = gate.claim()
    invoked = Event()
    release = Event()

    def invoke():
        invoked.set()
        release.wait(2)
        return gate.consume(
            b"x" if phase == "wrong" else token,
            "old" if phase == "stale" else "fixture",
            pytest.fail,
        )

    if phase == "claimed":
        gate.stop()
    with ThreadPoolExecutor() as pool:
        result = pool.submit(invoke)
        assert invoked.wait(1)
        if phase == "invoked":
            gate.stop()
        release.set()
        assert not result.result()
    assert not gate.consume(token, "fixture", pytest.fail)


def test_stop_serializes_with_effect_and_replay():
    gate = permit()
    token = gate.claim()
    state = ["Off"]
    entered = Event()
    release = Event()

    def mutate():
        entered.set()
        assert release.wait(2)
        state[0] = "On"
        return True

    with ThreadPoolExecutor() as pool:
        effect = pool.submit(gate.consume, token, "fixture", mutate)
        assert entered.wait(1)
        assert not effect.cancel()
        stop = pool.submit(gate.stop)
        assert not stop.done()
        release.set()
        assert effect.result()
        stop.result()
    assert state[0] == "On"
    assert not gate.consume(token, "fixture", pytest.fail)


@pytest.mark.asyncio
async def test_speech_rejects_unenrolled_arguments(tmp_path, monkeypatch):
    assets = WhisperArtifacts(tmp_path, "a" * 64, "ggml-tiny.en.bin", "b" * 64)
    image = tmp_path / "whisper-cli.exe"
    monkeypatch.setattr(WhisperArtifacts, "validate", lambda _: (image, tmp_path / "model"))
    with pytest.raises(VoiceError):
        await _RestrictedWhisper(assets, "c" * 64).run(image, ("--other",), b"RIFF", seconds=20)
