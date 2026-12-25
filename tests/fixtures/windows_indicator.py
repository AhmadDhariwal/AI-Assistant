"""Disposable native Indicator Fixture. Launch only in an authorized fixture session."""

import asyncio
import ctypes as c
import json
import os
import re
import sys
from ctypes import wintypes as w
from threading import Thread

from ai_assistant.desktop.cooperative import (
    AuthenticatedFixturePermit,
    FixturePermit,
    FixturePermitChannel,
    FixturePermitGate,
)
from ai_assistant.desktop.protocol import MAX_IO_SECONDS, IPCError, decode
from ai_assistant.desktop.target import (
    INDICATOR_ID,
    INSTANCE_PREFIX,
    SET_ON_ID,
    WINDOW_CLASS,
    WINDOW_TITLE,
)
from ai_assistant.storage.ownership import _api
from ai_assistant.tools.windows_lpac import FileTime

_WM_PERMIT_SET_ON = 0x8001


def _current_process_created(kernel: c.WinDLL) -> int:
    current = _api(kernel, "GetCurrentProcess", [], w.HANDLE)()
    get_times = _api(
        kernel,
        "GetProcessTimes",
        [
            w.HANDLE,
            c.POINTER(FileTime),
            c.POINTER(FileTime),
            c.POINTER(FileTime),
            c.POINTER(FileTime),
        ],
        w.BOOL,
    )
    created = FileTime()
    unused = FileTime()
    if not get_times(current, c.byref(created), c.byref(unused), c.byref(unused), c.byref(unused)):
        raise c.WinError(c.get_last_error())
    return (created.high << 32) | created.low


def run(
    instance: str,
    *,
    permit: FixturePermit | None = None,
    token: bytes = b"",
    bootstrap: dict[str, object] | None = None,
) -> int:
    if os.name != "nt" or not re.fullmatch(r"[0-9a-f]{32}", instance):
        return 1
    user = c.WinDLL("user32", use_last_error=True)
    kernel = c.WinDLL("kernel32", use_last_error=True)
    hinstance = _api(kernel, "GetModuleHandleW", [w.LPCWSTR], w.HINSTANCE)(None)
    proc = c.WINFUNCTYPE(w.LPARAM, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
    default = _api(user, "DefWindowProcW", [w.HWND, w.UINT, w.WPARAM, w.LPARAM], w.LPARAM)
    set_text = _api(user, "SetWindowTextW", [w.HWND, w.LPCWSTR], w.BOOL)
    remove_prop = _api(user, "RemovePropW", [w.HWND, w.LPCWSTR], w.HANDLE)
    post_quit = _api(user, "PostQuitMessage", [c.c_int], None)
    property_name = INSTANCE_PREFIX + instance
    indicator = button = None

    @proc
    def handle(hwnd: int, message: int, wp: int, lp: int) -> int:
        if message == 0x0111 and wp == SET_ON_ID and lp == button and indicator:  # WM_COMMAND
            if permit is not None:
                permit.consume(token, instance, lambda: bool(set_text(indicator, "On")))
            return 0
        if message == _WM_PERMIT_SET_ON and indicator:
            return 1 if set_text(indicator, "On") else 0
        if message == 0x0002:  # WM_DESTROY
            if gate is not None:
                gate.revoke(permanent=True)
            remove_prop(hwnd, property_name)
            post_quit(0)
            return 0
        return int(default(hwnd, message, wp, lp))

    gate: FixturePermitGate | None = None

    class WindowClass(c.Structure):
        _fields_ = [
            ("style", w.UINT),
            ("proc", proc),
            ("cls_extra", c.c_int),
            ("wnd_extra", c.c_int),
            ("instance", w.HINSTANCE),
            ("icon", w.HANDLE),
            ("cursor", w.HANDLE),
            ("background", w.HANDLE),
            ("menu", w.LPCWSTR),
            ("name", w.LPCWSTR),
        ]

    definition = WindowClass(proc=handle, instance=hinstance, background=6, name=WINDOW_CLASS)
    register = _api(user, "RegisterClassW", [c.c_void_p], w.WORD)
    unregister = _api(user, "UnregisterClassW", [w.LPCWSTR, w.HINSTANCE], w.BOOL)
    create = _api(
        user,
        "CreateWindowExW",
        [
            w.DWORD,
            w.LPCWSTR,
            w.LPCWSTR,
            w.DWORD,
            c.c_int,
            c.c_int,
            c.c_int,
            c.c_int,
            w.HWND,
            w.HMENU,
            w.HINSTANCE,
            c.c_void_p,
        ],
        w.HWND,
    )
    if not register(c.byref(definition)):
        return 1
    try:
        window = create(
            0,
            WINDOW_CLASS,
            WINDOW_TITLE,
            0x00CF0000,
            100,
            100,
            280,
            155,
            None,
            None,
            hinstance,
            None,
        )
        if not window:
            return 1
        destroy = _api(user, "DestroyWindow", [w.HWND], w.BOOL)
        set_prop = _api(user, "SetPropW", [w.HWND, w.LPCWSTR, w.HANDLE], w.BOOL)
        try:
            indicator = create(
                0,
                "STATIC",
                "Off",
                0x50000000,
                16,
                12,
                180,
                24,
                window,
                INDICATOR_ID,
                hinstance,
                None,
            )
            button = create(
                0,
                "BUTTON",
                "Set On",
                0x50000000,
                16,
                44,
                100,
                26,
                window,
                SET_ON_ID,
                hinstance,
                None,
            )
            if not indicator or not button or not set_prop(window, property_name, 1):
                return 1
            _api(user, "ShowWindow", [w.HWND, c.c_int], w.BOOL)(window, 1)
            listener: Thread | None = None
            if bootstrap is not None:
                pipe_name = str(bootstrap["pipe"])
                secret = bytes.fromhex(str(bootstrap["secret"]))
                supervisor_pid = int(str(bootstrap["supervisor_pid"]))
                created = _current_process_created(kernel)
                pid = os.getpid()
                gate = FixturePermitGate(
                    secret=secret,
                    pid=pid,
                    created=created,
                    hwnd=int(window),
                    instance=instance,
                )
                send_msg = _api(
                    user, "SendMessageW", [w.HWND, w.UINT, w.WPARAM, w.LPARAM], w.LPARAM
                )
                post_msg = _api(user, "PostMessageW", [w.HWND, w.UINT, w.WPARAM, w.LPARAM], w.BOOL)
                active_gate = gate

                def serve_permits() -> None:
                    async def loop() -> None:
                        binding = f"fixture-permit-v1:{instance}:{supervisor_pid}".encode()
                        channel = await FixturePermitChannel.connect_and_authenticate(
                            pipe_name,
                            secret=secret,
                            expected_pid=supervisor_pid,
                            binding=binding,
                        )
                        try:
                            await channel.send(
                                "ready",
                                {
                                    "pid": pid,
                                    "created": created,
                                    "hwnd": int(window),
                                    "indicator_hwnd": int(indicator),
                                    "instance": instance,
                                },
                            )
                            while True:
                                env = await channel.receive(timeout=MAX_IO_SECONDS)
                                if env.kind == "deliver":
                                    accepted = False
                                    try:
                                        parsed = decode(
                                            AuthenticatedFixturePermit,
                                            json.dumps(env.body["permit"]).encode("utf-8"),
                                        )
                                        accepted = active_gate.arm(parsed)
                                    except (IPCError, KeyError, TypeError, ValueError):
                                        accepted = False
                                    await channel.send("deliver_ack", {"accepted": accepted})
                                elif env.kind == "revoke":
                                    revoked_count = active_gate.revoke(
                                        min_generation=int(env.body.get("stop_generation", 0)),
                                        permanent=bool(env.body.get("permanent", False)),
                                        permit_id=env.body.get("permit_id"),
                                    )
                                    await channel.send("revoke_ack", {"revoked": revoked_count})
                                elif env.kind == "invoke":
                                    permit_id = str(env.body.get("permit_id", ""))
                                    mutated = active_gate.consume_and_mutate(
                                        permit_id,
                                        "fixture.set_indicator_on",
                                        lambda: bool(send_msg(window, _WM_PERMIT_SET_ON, 0, 0)),
                                    )
                                    await channel.send("invoke_result", {"mutated": mutated})
                                elif env.kind == "shutdown":
                                    post_msg(window, 0x0010, 0, 0)  # WM_CLOSE
                                    return
                        finally:
                            active_gate.revoke(permanent=True)
                            channel.close()
                            post_msg(window, 0x0010, 0, 0)

                    try:
                        asyncio.run(loop())
                    except (IPCError, OSError, TimeoutError, ValueError):
                        active_gate.revoke(permanent=True)
                        post_msg(window, 0x0010, 0, 0)

                listener = Thread(target=serve_permits, daemon=True)
                listener.start()

            get = _api(user, "GetMessageW", [c.c_void_p, w.HWND, w.UINT, w.UINT], c.c_int)
            translate = _api(user, "TranslateMessage", [c.c_void_p], w.BOOL)
            dispatch = _api(user, "DispatchMessageW", [c.c_void_p], w.LPARAM)
            message = w.MSG()
            while (state := get(c.byref(message), None, 0, 0)) > 0:
                translate(c.byref(message))
                dispatch(c.byref(message))
            if listener is not None:
                listener.join(timeout=2.0)
            return 0 if state == 0 else 1
        finally:
            destroy(window)
    finally:
        unregister(WINDOW_CLASS, hinstance)


def _main() -> int:
    if len(sys.argv) == 2:
        return run(sys.argv[1])
    if len(sys.argv) == 3 and sys.argv[2] == "--permit-bootstrap":
        raw = sys.stdin.buffer.readline(4097)
        if not raw or len(raw) > 4096:
            return 1
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            return 1
        return run(sys.argv[1], bootstrap=data)
    return 1


if __name__ == "__main__":
    raise SystemExit(_main())
