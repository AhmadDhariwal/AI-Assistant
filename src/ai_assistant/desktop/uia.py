"""Read-only Win32/UIA candidate for the separately qualified agent."""

import ctypes as c
import os
from ctypes import wintypes as w
from importlib import import_module
from typing import Any, Protocol

from ai_assistant.desktop.protocol import IPCError
from ai_assistant.desktop.session import Process, WindowsIdentity
from ai_assistant.desktop.target import (
    INSTANCE_PREFIX,
    Control,
    Indicator,
    Snapshot,
    Target,
    Window,
    require_target,
)
from ai_assistant.runtime.windows_job import WindowsJob
from ai_assistant.storage.ownership import _api


class ControlReader(Protocol):
    def describe(self, hwnd: int, parent: int, identifier: int) -> Control: ...


class ComtypesControls:
    """Optional binding, created by the agent's preconfigured COM MTA worker."""

    def __init__(self, automation: Any) -> None:
        self._automation = automation

    @classmethod
    def from_provisioned_mta(cls) -> "ComtypesControls":
        # Import reviewed, pre-provisioned wrappers. The runtime does not generate them.
        if os.name != "nt":
            raise IPCError("Windows UI Automation unavailable.")
        ole = c.WinDLL("ole32", use_last_error=True)
        apartment = c.c_int()
        qualifier = c.c_int()
        apartment_type = _api(ole, "CoGetApartmentType", [c.c_void_p, c.c_void_p], c.c_long)
        if apartment_type(c.byref(apartment), c.byref(qualifier)) != 0 or apartment.value != 1:
            raise IPCError("A dedicated COM MTA worker is required.")
        try:
            uia = import_module("comtypes.gen.UIAutomationClient")
            client = import_module("comtypes.client")
        except ImportError:
            raise IPCError("Provisioned UI Automation bindings unavailable.") from None
        return cls(client.CreateObject(uia.CUIAutomation, interface=uia.IUIAutomation))

    def describe(self, hwnd: int, parent: int, identifier: int) -> Control:
        element = self._automation.ElementFromHandle(hwnd)
        if element is None or int(element.CurrentNativeWindowHandle) != hwnd:
            raise IPCError("UI Automation control handle changed.")
        supports_invoke = element.GetCurrentPropertyValue(30031) is True
        return Control(
            hwnd=hwnd,
            parent=parent,
            identifier=identifier,
            pid=int(element.CurrentProcessId),
            control_type=int(element.CurrentControlType),
            invoke=supports_invoke and bool(element.GetCurrentPattern(10000)),
            enabled=bool(element.CurrentIsEnabled),
            runtime_id=tuple(int(value) for value in element.GetRuntimeId()),
        )


class WindowsIndicatorReader:
    """Reads the bounded fixture only. No callable native invocation is exposed."""

    def __init__(
        self,
        native: WindowsIdentity,
        job: WindowsJob,
        process: Process,
        window: Window,
        controls: ControlReader,
    ) -> None:
        self._native = native
        self._job = job
        self._process = process
        self._window = window
        self._controls = controls

    def snapshot(self) -> Snapshot:
        window = self._window
        process = self._process.identity()
        self._native.require_console(process.session)
        if process != window.process or not self._job.contains(self._process.handle):
            raise IPCError("Indicator fixture process changed.")
        user32 = self._native.user32
        get_pid = _api(user32, "GetWindowThreadProcessId", [w.HWND, c.c_void_p], w.DWORD)
        owner_pid = w.DWORD()
        get_class = _api(user32, "GetClassNameW", [w.HWND, w.LPWSTR, c.c_int], c.c_int)
        get_ancestor = _api(user32, "GetAncestor", [w.HWND, w.UINT], w.HWND)
        get_prop = _api(user32, "GetPropW", [w.HWND, w.LPCWSTR], w.HANDLE)
        name = c.create_unicode_buffer(128)
        if (
            not get_pid(window.hwnd, c.byref(owner_pid))
            or owner_pid.value != process.pid
            or not get_class(window.hwnd, name, len(name))
            or name.value != window.window_class
            or get_ancestor(window.hwnd, 2) != window.hwnd  # GA_ROOT
            or get_prop(window.hwnd, INSTANCE_PREFIX + window.instance) != 1
        ):
            raise IPCError("Indicator fixture window changed.")

        get_parent = _api(user32, "GetParent", [w.HWND], w.HWND)
        get_id = _api(user32, "GetDlgCtrlID", [w.HWND], c.c_int)
        found: list[tuple[int, int]] = []
        callback = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)

        @callback
        def visit(hwnd: int, _data: int) -> bool:
            if get_parent(hwnd) == window.hwnd:
                found.append((hwnd, int(get_id(hwnd))))
            return len(found) <= 2

        enumerate_children = _api(user32, "EnumChildWindows", [w.HWND, callback, w.LPARAM], w.BOOL)
        enumerate_children(window.hwnd, visit, 0)
        if len(found) != 2:
            raise IPCError("Indicator fixture child windows changed.")
        current = []
        for hwnd, identifier in found:
            pid = w.DWORD()
            if not get_pid(hwnd, c.byref(pid)) or pid.value != process.pid:
                raise IPCError("Indicator fixture child process changed.")
            current.append(self._controls.describe(hwnd, window.hwnd, identifier))
        return Snapshot(window=window, controls=tuple(current), interactive=True)

    def read(self, enrollment: Target) -> Indicator:
        verified = require_target(enrollment, self.snapshot())
        # Independent Win32 read of the fixed static control, with a bounded provider wait.
        send = _api(
            self._native.user32,
            "SendMessageTimeoutW",
            [w.HWND, w.UINT, w.WPARAM, w.LPARAM, w.UINT, w.UINT, c.c_void_p],
            w.LPARAM,
        )
        text = c.create_unicode_buffer(8)
        length = c.c_size_t()
        if not send(
            verified.indicator.hwnd,
            0x000D,
            len(text),
            c.addressof(text),
            0x0023,
            100,
            c.byref(length),  # ERRORONEXIT | ABORTIFHUNG | BLOCK
        ):
            raise IPCError("Indicator fixture read unavailable.")
        require_target(enrollment, self.snapshot())
        if text.value == "Off" and length.value == 3:
            return "off"
        if text.value == "On" and length.value == 2:
            return "on"
        raise IPCError("Indicator fixture state invalid.")
