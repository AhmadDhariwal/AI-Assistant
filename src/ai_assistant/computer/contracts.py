"""The catalog: every computer action there is, with its exact typed arguments."""

from typing import Annotated, Literal

from pydantic import AfterValidator, Field

from ai_assistant.computer.addresses import NUMBER, safe_address
from ai_assistant.tools.registry import Tool, ToolSchema

OPENABLE = frozenset(
    "pdf txt md csv docx xlsx pptx odt ods odp rtf "
    "jpg jpeg png gif bmp webp tif tiff heic "
    "mp3 wav m4a flac ogg aac mp4 mkv mov avi webm m4v".split()
)
PHONE_NOTE = "While the laptop sleeps, your phone cannot reach it."
SECONDS = 20
COPY_TOOL_SECONDS = 150  # The copy itself ends after 120 seconds and says so.

Name = Annotated[str, Field(min_length=1, max_length=40)]
Place = Annotated[str, Field(min_length=4, max_length=1024)]
Address = Annotated[str, AfterValidator(safe_address)]


class OpenSite(ToolSchema):
    site: Name
    url: Address


class Search(ToolSchema):
    site: Name
    query: str = Field(min_length=1, max_length=200)
    url: Address
    play: Literal[True] | None = None


class OpenAddress(ToolSchema):
    url: Address


class OpenProgram(ToolSchema):
    program: Name
    path: Place


class OpenFile(ToolSchema):
    folder: Name
    path: Place
    file: str = Field(min_length=1, max_length=255)


class OpenFolder(ToolSchema):
    folder: Name
    path: Place
    inside: str = Field(default="", max_length=255)


# The two actions without a target still need arguments, so that a bare tool name is never enough.
class Lock(ToolSchema):
    action: Literal["lock this laptop"]


class Sleep(ToolSchema):
    action: Literal["put this laptop to sleep"]
    still_running: list[Annotated[str, Field(max_length=200)]] = Field(max_length=20)
    phone: Literal["While the laptop sleeps, your phone cannot reach it."]


Identified = Annotated[str, Field(pattern=r"^[a-f0-9]{16}-[a-f0-9]{32}$")]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Inside = Annotated[str, Field(min_length=3, max_length=600)]  # "Work/2026/report.pdf"


class CreateFolder(ToolSchema):
    """Everything that the owner approves. The expiry is part of the approval itself."""

    operation: Literal["create a folder"]
    becomes: Inside
    target: Place
    target_folder_identity: Identified


class _Item(ToolSchema):
    kind: Literal["file", "folder"]
    item: Inside
    becomes: Inside
    source: Place
    target: Place
    item_identity: Identified
    source_folder_identity: Identified
    target_folder_identity: Identified
    bytes: int = Field(ge=0)
    modified: str = Field(max_length=40)
    entries: int = Field(ge=0, le=500)  # Files and folders inside a folder.
    state: Digest  # Size and times. For a folder also of everything inside.


class Move(_Item):
    operation: Literal["move, never replace"]


class Rename(_Item):
    operation: Literal["rename, never replace"]


class Copy(_Item):
    kind: Literal["file"]
    operation: Literal["copy, never replace"]


class Undo(_Item):
    operation: Literal[
        "undo the last move, never replace",
        "undo the last rename, never replace",
    ]


class WhatsApp(ToolSchema):
    """The complete message. Studio only opens the chat. The owner presses Send there."""

    operation: Literal["open the chat with this text, never send"]
    person: Name
    number: str = Field(max_length=16, pattern=NUMBER)
    text: str = Field(min_length=1, max_length=300)


State = Literal[
    "accepted",
    "started",
    "locked",
    "slept",
    "created",
    "moved",
    "renamed",
    "copied",
    "undone",
    "refused",
]


class ComputerResult(ToolSchema):
    """What was really observed. ``accepted``: Windows took the request, nothing more is known."""

    state: State
    code: str = Field(default="", max_length=40, pattern=r"^[A-Z_]*$")


def _tool(
    name: str, arguments: type[ToolSchema], risk: Literal["R1", "R3"], seconds: int = SECONDS
) -> Tool:
    return Tool(name, arguments, ComputerResult, risk, "computer", 256, seconds, enabled=True)


TOOLS = (
    _tool("computer_open_site", OpenSite, "R1"),
    _tool("computer_search", Search, "R1"),
    _tool("computer_open_program", OpenProgram, "R1"),
    _tool("computer_open_file", OpenFile, "R1"),
    _tool("computer_open_folder", OpenFolder, "R1"),
    _tool("computer_lock", Lock, "R1"),
    _tool("computer_open_address", OpenAddress, "R3"),
    _tool("computer_sleep", Sleep, "R3"),
    # Reversible, and still R3: each one needs its own approval (ADR-0019).
    _tool("computer_create_folder", CreateFolder, "R3"),
    _tool("computer_move", Move, "R3"),
    _tool("computer_rename", Rename, "R3"),
    _tool("computer_copy", Copy, "R3", COPY_TOOL_SECONDS),
    _tool("computer_undo", Undo, "R3"),
    _tool("computer_whatsapp", WhatsApp, "R3"),
)
CHANGES = frozenset(
    {
        "computer_create_folder",
        "computer_move",
        "computer_rename",
        "computer_copy",
        "computer_undo",
    }
)
POWER = frozenset({"computer_lock", "computer_sleep"})
