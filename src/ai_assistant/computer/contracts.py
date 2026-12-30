"""The catalog: every computer action there is, with its exact typed arguments."""

from typing import Annotated, Literal

from pydantic import AfterValidator, Field

from ai_assistant.computer.addresses import safe_address
from ai_assistant.tools.registry import Tool, ToolSchema

OPENABLE = frozenset(
    "pdf txt md csv docx xlsx pptx odt ods odp rtf "
    "jpg jpeg png gif bmp webp tif tiff heic "
    "mp3 wav m4a flac ogg aac mp4 mkv mov avi webm m4v".split()
)
PHONE_NOTE = "While the laptop sleeps, your phone cannot reach it."
SECONDS = 20

Name = Annotated[str, Field(min_length=1, max_length=40)]
Place = Annotated[str, Field(min_length=4, max_length=1024)]
Address = Annotated[str, AfterValidator(safe_address)]


class OpenSite(ToolSchema):
    site: Name
    url: Address


class Search(ToolSchema):
    site: Literal["YouTube", "Google"]
    query: str = Field(min_length=1, max_length=200)
    url: Address


class OpenAddress(ToolSchema):
    url: Address


class OpenProgram(ToolSchema):
    program: Name
    path: Place


class OpenFile(ToolSchema):
    folder: Name
    path: Place
    file: str = Field(min_length=1, max_length=255)


# The two actions without a target still need arguments, so that a bare tool name is never enough.
class Lock(ToolSchema):
    action: Literal["lock this laptop"]


class Sleep(ToolSchema):
    action: Literal["put this laptop to sleep"]
    still_running: list[Annotated[str, Field(max_length=200)]] = Field(max_length=20)
    phone: Literal["While the laptop sleeps, your phone cannot reach it."]


State = Literal["accepted", "started", "locked", "slept", "refused"]


class ComputerResult(ToolSchema):
    """What was really observed. ``accepted``: Windows took the request, nothing more is known."""

    state: State
    code: str = Field(default="", max_length=40, pattern=r"^[A-Z_]*$")


def _tool(name: str, arguments: type[ToolSchema], risk: Literal["R1", "R3"]) -> Tool:
    return Tool(name, arguments, ComputerResult, risk, "computer", 256, SECONDS, enabled=True)


TOOLS = (
    _tool("computer_open_site", OpenSite, "R1"),
    _tool("computer_search", Search, "R1"),
    _tool("computer_open_program", OpenProgram, "R1"),
    _tool("computer_open_file", OpenFile, "R1"),
    _tool("computer_lock", Lock, "R1"),
    _tool("computer_open_address", OpenAddress, "R3"),
    _tool("computer_sleep", Sleep, "R3"),
)
POWER = frozenset({"computer_lock", "computer_sleep"})
