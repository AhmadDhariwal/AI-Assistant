"""WASAPI capture candidate for the separately qualified per-user audio worker."""

import asyncio
import ctypes as c
import os
from collections.abc import Callable
from ctypes import wintypes as w
from time import monotonic
from typing import Protocol
from uuid import UUID

from ai_assistant.storage.ownership import _api
from ai_assistant.voice.contracts import MAX_PCM, PCM, RATE, SECONDS, VoiceError, VoiceQuarantine

P = c.c_void_p
HR = c.c_long


class _GUID(c.Structure):
    _fields_ = [("bytes", c.c_ubyte * 16)]


class _WaveFormat(c.Structure):
    _pack_ = 1
    _fields_ = [
        ("format", w.WORD),
        ("channels", w.WORD),
        ("rate", w.DWORD),
        ("bytes_per_second", w.DWORD),
        ("align", w.WORD),
        ("bits", w.WORD),
        ("extra", w.WORD),
    ]


def _guid(value: str) -> _GUID:
    return _GUID.from_buffer_copy(UUID(value).bytes_le)


def _method(
    instance: P,
    index: int,
    result: type[HR] | type[w.ULONG],
    *args: type[P] | type[w.DWORD],
) -> Callable[..., int]:
    table = c.cast(instance, c.POINTER(c.POINTER(P))).contents
    return c.WINFUNCTYPE(result, P, *args)(table[index])


def _check(result: int) -> None:
    if result < 0:
        raise VoiceError("WASAPI endpoint unavailable.")


class _Stream:
    """All COM calls and releases stay on the audio worker's COM thread."""

    def __init__(self, endpoint_id: str) -> None:
        if os.name != "nt" or not endpoint_id or len(endpoint_id) > 256:
            raise VoiceError("Enrolled Windows microphone unavailable.")
        self._ole = c.WinDLL("ole32", use_last_error=True)
        self._interfaces: list[P] = []
        self._started = False
        self._client = P()
        self._capture = P()
        _check(_api(self._ole, "CoInitializeEx", [P, w.DWORD], HR)(None, 0))
        try:
            enumerator = self._create_enumerator()
            endpoint = P()
            get_device = _method(enumerator, 5, HR, P, P)
            _check(get_device(enumerator, c.cast(c.c_wchar_p(endpoint_id), P), c.byref(endpoint)))
            self._interfaces.append(endpoint)
            direction = P()
            endpoint_iid = _guid("1be09788-6894-4089-8586-9a2a6c265ac5")
            _check(
                _method(endpoint, 0, HR, P, P)(endpoint, c.byref(endpoint_iid), c.byref(direction))
            )
            self._interfaces.append(direction)
            flow = c.c_int()
            _check(_method(direction, 3, HR, P)(direction, c.byref(flow)))
            if flow.value != 1:  # eCapture
                raise VoiceError("The enrolled endpoint is not a microphone.")

            audio_client = _guid("1cb9ad4c-dbfa-4c32-b178-c2f568a703b2")
            activate = _method(endpoint, 3, HR, P, w.DWORD, P, P)
            _check(activate(endpoint, c.byref(audio_client), 1, None, c.byref(self._client)))
            self._interfaces.append(self._client)
            initialize = c.WINFUNCTYPE(HR, P, c.c_int, w.DWORD, c.c_int64, c.c_int64, P, P)(
                c.cast(self._client, c.POINTER(c.POINTER(P))).contents[3]
            )
            format_pcm = _WaveFormat(1, 1, RATE, RATE * 2, 2, 16, 0)
            # Shared mode, PCM conversion and default-quality SRC. Never loopback.
            _check(initialize(self._client, 0, 0x88000000, 1000000, 0, c.byref(format_pcm), None))
            capture_client = _guid("c8adbd64-e71e-48a0-a4de-185c395cd317")
            get_service = _method(self._client, 14, HR, P, P)
            _check(get_service(self._client, c.byref(capture_client), c.byref(self._capture)))
            self._interfaces.append(self._capture)
        except BaseException:
            self.close()
            raise

    def _create_enumerator(self) -> P:
        enumerator = P()
        create = _api(self._ole, "CoCreateInstance", [P, P, w.DWORD, P, P], HR)
        clsid = _guid("bcde0395-e52f-467c-8e3d-c4579291692e")
        iid = _guid("a95664d2-9614-4f35-a746-de8db63617e6")
        _check(create(c.byref(clsid), None, 1, c.byref(iid), c.byref(enumerator)))
        self._interfaces.append(enumerator)
        return enumerator

    def start(self) -> None:
        _check(_method(self._client, 10, HR)(self._client))
        self._started = True

    def read(self, remaining: int) -> bytes:
        frames, flags, address = w.DWORD(), w.DWORD(), P()
        _check(_method(self._capture, 5, HR, P)(self._capture, c.byref(frames)))
        if not frames.value:
            return b""
        get_buffer = _method(self._capture, 3, HR, P, P, P, P, P)
        _check(
            get_buffer(self._capture, c.byref(address), c.byref(frames), c.byref(flags), None, None)
        )
        try:
            size = frames.value * 2
            if size > remaining:
                raise VoiceError("Capture size exceeded.")
            if flags.value & 2:  # AUDCLNT_BUFFERFLAGS_SILENT
                return bytes(size)
            if size and not address:
                raise VoiceError("Audio packet unavailable.")
            return c.string_at(address, size)
        finally:
            _check(_method(self._capture, 4, HR, w.DWORD)(self._capture, frames))

    def close(self) -> None:
        try:
            if self._started and _method(self._client, 11, HR)(self._client) < 0:
                raise VoiceQuarantine("Capture stop unconfirmed.")
        finally:
            for interface in reversed(self._interfaces):
                _method(interface, 2, w.ULONG)(interface)
            self._interfaces.clear()
            _api(self._ole, "CoUninitialize", [], None)()


class AudioStream(Protocol):
    """Bounded COM-thread capture stream contract for injection and qualification."""

    def start(self) -> None: ...
    def read(self, remaining: int) -> bytes: ...
    def close(self) -> None: ...


class WasapiCapture:
    def __init__(
        self,
        endpoint_id: str,
        require_enrolled_session: Callable[[], None],
        *,
        stream_factory: Callable[[str], AudioStream] = _Stream,
    ) -> None:
        self._endpoint = endpoint_id
        self._require_session = require_enrolled_session
        self._stream_factory = stream_factory

    async def capture(self, finished: asyncio.Event, ready: Callable[[], None]) -> PCM:
        self._require_session()
        stream = self._stream_factory(self._endpoint)
        audio = bytearray()
        deadline = monotonic() + SECONDS
        try:
            self._require_session()
            stream.start()
            ready()
            while not finished.is_set():
                self._require_session()
                if monotonic() >= deadline:
                    raise VoiceError("Capture expired.")
                audio.extend(stream.read(MAX_PCM - len(audio)))
                await asyncio.sleep(0.01)
            self._require_session()
            return PCM(bytes(audio))
        finally:
            audio.clear()
            stream.close()
