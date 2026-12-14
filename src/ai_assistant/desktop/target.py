"""Identity contract for the single enrolled Indicator Fixture."""

from typing import Annotated, Literal

from pydantic import Field, field_validator

from ai_assistant.desktop.session import Identity, require_standard_user
from ai_assistant.desktop.wire import IPCError, WireModel

WINDOW_CLASS = "AIAssistant.P2.Indicator.v1"
WINDOW_TITLE = "AI Assistant Indicator Fixture"
INDICATOR_ID = 1101
SET_ON_ID = 1102
TEXT = 50020
BUTTON = 50000
INSTANCE_PREFIX = "AI.Assistant.Indicator."
Indicator = Literal["off", "on"]


class Window(WireModel):
    process: Identity
    hwnd: int
    window_class: str
    instance: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]


class Control(WireModel):
    hwnd: int
    parent: int
    pid: int
    identifier: int
    control_type: int
    invoke: bool
    enabled: bool
    runtime_id: tuple[int, ...]

    @field_validator("runtime_id", mode="before")
    @classmethod
    def _runtime_id_tuple(cls, value: object) -> object:
        return tuple(value) if type(value) is list else value


class Target(WireModel):
    window: Window
    indicator: Control
    button: Control


class Snapshot(WireModel):
    window: Window
    controls: tuple[Control, ...]
    interactive: bool

    @field_validator("controls", mode="before")
    @classmethod
    def _controls_tuple(cls, value: object) -> object:
        return tuple(value) if type(value) is list else value


def inspect_target(snapshot: Snapshot) -> Target:
    window = snapshot.window
    require_standard_user(window.process)
    if not snapshot.interactive or window.hwnd <= 0 or window.window_class != WINDOW_CLASS:
        raise IPCError("Indicator fixture window is unavailable.")
    if len(snapshot.controls) != 2:
        raise IPCError("Indicator fixture controls are ambiguous.")
    controls = {control.identifier: control for control in snapshot.controls}
    if set(controls) != {INDICATOR_ID, SET_ON_ID}:
        raise IPCError("Indicator fixture controls do not match.")
    indicator, button = controls[INDICATOR_ID], controls[SET_ON_ID]
    if (
        indicator.control_type != TEXT
        or indicator.invoke
        or button.control_type != BUTTON
        or not button.invoke
        or indicator.hwnd == button.hwnd
        or indicator.runtime_id == button.runtime_id
        or any(
            control.hwnd <= 0
            or control.hwnd == window.hwnd
            or control.parent != window.hwnd
            or control.pid != window.process.pid
            or not control.enabled
            or not control.runtime_id
            for control in snapshot.controls
        )
    ):
        raise IPCError("Indicator fixture control identity changed.")
    return Target(window=window, indicator=indicator, button=button)


def require_target(enrolled: Target, current: Snapshot) -> Target:
    observed = inspect_target(current)
    if observed != enrolled:
        raise IPCError("Indicator fixture enrollment changed.")
    return observed
