"""Disposable native Indicator Fixture. Launch only in an authorized fixture session."""

import ctypes as c
import os
import re
import sys
from ctypes import wintypes as w

from ai_assistant.desktop.cooperative import FixturePermit
from ai_assistant.desktop.target import (
    INDICATOR_ID,
    INSTANCE_PREFIX,
    SET_ON_ID,
    WINDOW_CLASS,
    WINDOW_TITLE,
)
from ai_assistant.storage.ownership import _api


def run(instance: str, *, permit: FixturePermit | None = None, token: bytes = b"") -> int:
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
        if message == 0x0002:  # WM_DESTROY
            remove_prop(hwnd, property_name)
            post_quit(0)
            return 0
        return int(default(hwnd, message, wp, lp))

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
            get = _api(user, "GetMessageW", [c.c_void_p, w.HWND, w.UINT, w.UINT], c.c_int)
            translate = _api(user, "TranslateMessage", [c.c_void_p], w.BOOL)
            dispatch = _api(user, "DispatchMessageW", [c.c_void_p], w.LPARAM)
            message = w.MSG()
            while (state := get(c.byref(message), None, 0, 0)) > 0:
                translate(c.byref(message))
                dispatch(c.byref(message))
            return 0 if state == 0 else 1
        finally:
            destroy(window)
    finally:
        unregister(WINDOW_CLASS, hinstance)


if __name__ == "__main__":
    raise SystemExit(run(sys.argv[1]) if len(sys.argv) == 2 else 1)
