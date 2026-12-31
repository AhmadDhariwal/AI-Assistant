"""Computer control for the signed-in Studio page on the laptop. Nobody else has a way in."""

from collections.abc import Callable
from threading import Lock
from time import time
from typing import Annotated, Literal, cast
from uuid import UUID

from fastapi import Depends, FastAPI, Request
from pydantic import BaseModel, Field

from ai_assistant.api.auth import Principal, RateWindow
from ai_assistant.api.errors import PublicError, forbidden
from ai_assistant.api.schemas import Body
from ai_assistant.computer.control import CommandView, ComputerControl, ViewState
from ai_assistant.computer.settings import (
    ComputerSettings,
    NamedPath,
    NamedProgram,
    Person,
    SettingsChange,
    SettingsRefused,
    Site,
)


class ComputerView(BaseModel):
    available: bool
    damaged: bool
    revision: int
    open: bool
    power: bool
    change: bool
    whatsapp: bool
    sites: list[Site]
    programs: list[NamedProgram]
    folders: list[NamedPath]
    people: list[Person]


class ComputerCommand(Body):
    text: str = Field(min_length=1, max_length=16384, repr=False)


class ComputerCommandView(BaseModel):
    state: ViewState
    text: str
    code: str
    task_id: UUID | None
    approval_id: UUID | None


_REFUSED = {
    "SETTINGS_CHANGED": "The settings were changed in another window. Load them again.",
    "NAME_USED_TWICE": "A name is used twice in one list.",
    "PROGRAM_NOT_FOUND": "This program was not found.",
    "PROGRAM_FORBIDDEN": "Shells, script tools, installers and system tools are never allowed.",
    "PROGRAM_NOT_SUPPORTED": "Only normal Windows programs with a window can be added.",
    "PROGRAM_NEEDS_ADMINISTRATOR": "This program asks for administrator rights.",
    "FOLDER_NOT_FOUND": "This folder was not found, or it is a link.",
    "FOLDER_FORBIDDEN": "Windows and program folders cannot be added.",
    "FOLDER_TOO_WIDE": "Your user folder and all of Documents, Desktop or Downloads are too much. "
    "Choose a single folder inside.",
    "PATH_DENIED": "Write the full path on a drive of this laptop, such as C:\\Users\\Me\\Docs.",
}


def _principal(request: Request) -> Principal:
    return cast(Principal, request.state.principal)


def _view(settings: ComputerSettings, damaged: bool, available: bool) -> ComputerView:
    return ComputerView(
        available=available,
        damaged=damaged,
        revision=settings.revision,
        open=settings.open,
        power=settings.power,
        change=settings.change,
        whatsapp=settings.whatsapp,
        sites=settings.sites,
        programs=[
            NamedProgram(name=item.name, short=item.short, path=item.path)
            for item in settings.programs
        ],
        folders=[
            NamedPath(name=item.name, path=item.path, change=item.change)
            for item in settings.folders
        ],
        people=settings.people,
    )


def install_computer(
    app: FastAPI, control: ComputerControl | None, required_key: Callable[[Request], str | None]
) -> None:
    commands = RateWindow(60)  # Every chat message is looked at first, so this is above its limit.
    changes = RateWindow(30)
    counting = Lock()

    def count(window: RateWindow) -> None:
        with counting:
            window.consume(time())

    def at_laptop(request: Request) -> Principal:
        """A signed-in browser session. Not the command-line token and never the phone."""
        principal = _principal(request)
        if principal.channel != "browser":
            raise forbidden()
        return principal

    def active() -> ComputerControl:
        if control is None:
            raise PublicError(409, "COMPUTER_NOT_AVAILABLE", "Computer control is not available.")
        return control

    Laptop = Annotated[Principal, Depends(at_laptop)]
    Control = Annotated[ComputerControl, Depends(active)]

    def told(view: CommandView) -> ComputerCommandView:
        return ComputerCommandView(
            state=view.state,
            text=view.text,
            code=view.code,
            task_id=view.task_id,
            approval_id=view.approval_id,
        )

    @app.get("/api/v1/computer")
    def computer(owner: Laptop) -> ComputerView:
        if control is None:
            return _view(ComputerSettings(), False, False)
        return _view(*control.store.load(), True)

    @app.post("/api/v1/computer/settings")
    def computer_settings(owner: Laptop, control: Control, body: SettingsChange) -> ComputerView:
        count(changes)
        try:
            return _view(control.save_settings(owner.owner_id, body), False, True)
        except SettingsRefused as error:
            named = f"{error.entry}: " if error.entry else ""
            status: Literal[409, 422] = 409 if error.code == "SETTINGS_CHANGED" else 422
            raise PublicError(status, error.code, named + _REFUSED[error.code]) from None

    @app.post("/api/v1/computer/commands")
    def computer_command(
        owner: Laptop, control: Control, body: ComputerCommand, request: Request
    ) -> ComputerCommandView:
        key = required_key(request)
        assert key is not None
        if len(key) > 100:
            raise PublicError(422, "INVALID_INPUT", "A valid idempotency key is required.")
        count(commands)
        return told(control.command(owner.owner_id, key, body.text))

    @app.get("/api/v1/computer/commands/{task_id}")
    def computer_result(owner: Laptop, control: Control, task_id: UUID) -> ComputerCommandView:
        return told(control.view(owner.owner_id, task_id))
