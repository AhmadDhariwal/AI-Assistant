"""A fixed parser. It turns the owner's own short sentence into one exact action, or into nothing.

It has no model and never guesses. ``None`` means: this is not a command, treat it as ordinary chat.
"""

import re
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import PureWindowsPath
from typing import Literal

from ai_assistant.computer.addresses import DEFAULT_SEARCH, chat_link, safe_address, search_address
from ai_assistant.computer.contracts import OPENABLE
from ai_assistant.computer.files import known_tool
from ai_assistant.computer.settings import ComputerSettings, Folder, Person, Program, Site
from ai_assistant.llm.privacy import contains_credential, contains_sensitive_data
from ai_assistant.tools.registry import Denied, relative_path


@dataclass(frozen=True, slots=True)
class OpenSite:
    site: Site


@dataclass(frozen=True, slots=True)
class SearchSite:
    site: str
    query: str
    url: str
    play: bool = False


@dataclass(frozen=True, slots=True)
class OpenAddress:
    url: str


@dataclass(frozen=True, slots=True)
class OpenProgram:
    program: Program


@dataclass(frozen=True, slots=True)
class OpenFile:
    folder: Folder
    file: str


@dataclass(frozen=True, slots=True)
class OpenFolder:
    folder: Folder
    inside: str = ""


@dataclass(frozen=True, slots=True)
class LockLaptop:
    pass


@dataclass(frozen=True, slots=True)
class SleepLaptop:
    pass


@dataclass(frozen=True, slots=True)
class CreateFolder:
    folder: Folder
    place: str  # A folder inside it, or "" for the folder itself.
    name: str


@dataclass(frozen=True, slots=True)
class MoveItem:
    folder: Folder
    item: str
    target: Folder
    place: str


@dataclass(frozen=True, slots=True)
class RenameItem:
    folder: Folder
    item: str
    name: str


@dataclass(frozen=True, slots=True)
class CopyItem:
    folder: Folder
    item: str
    target: Folder
    place: str


@dataclass(frozen=True, slots=True)
class UndoLast:
    """The owner says only "undo". Studio's own note fills in what that means."""

    back: MoveItem | RenameItem | None = None


@dataclass(frozen=True, slots=True)
class WriteMessage:
    """A text for the box of one chat. The owner sends it, never Studio."""

    person: Person
    text: str = field(repr=False)


Change = CreateFolder | MoveItem | RenameItem | CopyItem | UndoLast
Command = (
    OpenSite
    | SearchSite
    | OpenAddress
    | OpenProgram
    | OpenFile
    | OpenFolder
    | LockLaptop
    | SleepLaptop
    | CreateFolder
    | MoveItem
    | RenameItem
    | CopyItem
    | UndoLast
    | WriteMessage
)


@dataclass(frozen=True, slots=True)
class Answer:
    """Nothing happens. The owner reads why, or what to write instead."""

    code: str
    text: str
    group: Literal["open", "change"] = "open"  # The switch that this answer belongs to.


# Which allowed folders have this file directly under the given relative name.
Find = Callable[[str, Sequence[Folder]], list[Folder]]
Kind = Literal["file", "folder"]
# The same for a change, where a folder counts too.
Look = Callable[[str, Sequence[Folder]], list[tuple[Folder, Kind]]]

LIMIT = 300
# Only a few plain slips, and only in the command word itself.
_VERBS = {
    "open": "open opne oepn opn oopen openn poen",
    "start": "start satrt strat",
    "launch": "launch luanch lanch lauch",
    "search": "search serach seach searhc saerch seacrh",
    "play": "play",
    "lock": "lock lokc lcok lockk",
    "sleep": "sleep slep sleeep",
    "put": "put",
    "create": "create creat craete creaet crete",
    "move": "move mvoe moev",
    "rename": "rename renmae reanme renaem",
    "copy": "copy coppy cpoy",
    "delete": "delete",  # Never a slip.
}
_VERB = {word: verb for verb, words in _VERBS.items() for word in words.split()}
_LAPTOP = r"(?:(?:the|my|this) )?(?:laptop|computer|pc|notebook)"
_LOCK = re.compile(rf"lock (?:{_LAPTOP}|(?:(?:the|my|this) )?screen|windows)", re.ASCII)
_SLEEP = re.compile(rf"(?:sleep {_LAPTOP}|put {_LAPTOP} to (?:sleep|slep|sleeep))", re.ASCII)
# The complete list of polite words before a command. "you" makes it look like a question.
_POLITE = re.compile(
    r"(?:hey,? )?(?:please,? )?(?P<you>(?:can|could|would) you,? )?(?:please,? )?", re.IGNORECASE
)
# "can you search Google for flights and tell me ..." asks for more than a search page.
_ASKS_MORE = re.compile(
    r"^(?:me|us|you|it|this|that|these|those|them)$|\b(?:and|or|but|then),? (?:then )?(?:please )?"
    r"(?:tell|show|give|send|let|help|summari[sz]e|compare|explain|describe|translate|ask|check|"
    r"find|read|write|list|report|answer|say|is|are|do|does|should|can|could|will|would)\b",
    re.IGNORECASE,
)
_NEW_FOLDER = re.compile(
    r"(?:(?:a|the) )?(?:new )?folder (?:(?:called|named) )?(?P<what>.+)", re.IGNORECASE
)
_ITEM = re.compile(r"(?:the |my )?(?P<kind>file|document|folder) (?P<rest>.+)", re.IGNORECASE)
_UNDO = re.compile(r"undo(?: (?:the )?last (?:action|change))?", re.IGNORECASE)
# "create folder 2027 in Work if it does not exist": these words are not part of a name.
_NAME_TALK = re.compile(
    r"\b(?:and|then|but),? (?:then )?(?:please )?"
    r"(?:(?:tell|show|give|send|let|ask|remind) (?:me|us)|"
    r"(?:open|move|copy|rename|delete|put|use|close|check|show|send) (?:it|them|this|that))\b|"
    r" (?:if|unless|when|once|before|after) (?:it|there|you|this|that|done|not|possible)\b",
    re.IGNORECASE,
)
_SP = r"[^\S\r\n\v\f\x1c-\x1f\x85\u2028\u2029]"
_HSPACE = re.compile(rf"{_SP}+")
_WHATSAPP = re.compile(
    rf"(?:hey,?{_SP}+)?(?:please,?{_SP}+)?"
    rf"(?:(?:can|could|would){_SP}+you,?{_SP}+)?(?:please,?{_SP}+)?"
    rf"(?:whatsapp(?P<who>(?:{_SP}+[^\s:：]+)+)|"
    rf"(?:message|text)(?P<whom>(?:{_SP}+[^\s:：]+)+){_SP}+(?:on|via){_SP}+whatsapp"
    rf"(?:,?{_SP}+please)?)"
    rf"{_SP}*[:：](?P<text>.*)",
    re.IGNORECASE | re.DOTALL,
)
# Not in the category of hidden characters, but nobody can see them. U+FE0F stays: a heart needs it.
_INVISIBLE = re.compile(
    "[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2800\u3164\uffa0\ufe00-\ufe0e\U000e0100-\U000e01ef]"
)
# "whatsapp web: how do I sign in" is about the program. A listed person with this name wins.
_ABOUT_WHATSAPP = frozenset(
    "web business api app desktop beta group groups status backup is for on how".split()
)
_CONNECTOR = re.compile(r"\s*(?:[,;&]|[.!] |\b(?:and|then)\b)\s*", re.IGNORECASE)
_QUALIFIER = re.compile(
    r"(?:the |my )?(?P<kind>website|site|program|app|application|file|document|folder) "
    r"(?P<rest>.+)",
    re.IGNORECASE,
)
_KIND = {
    "website": "site",
    "site": "site",
    "program": "program",
    "app": "program",
    "application": "program",
    "file": "file",
    "document": "file",
    "folder": "folder",
}
_DOMAIN = re.compile(
    r"(?:[a-z0-9-]+\.)+[a-z]{2,63}(?::[0-9]+)?(?:[/?#]\S*)?", re.IGNORECASE | re.ASCII
)
_SCHEME = re.compile(r"[a-z][a-z0-9+.-]*:", re.IGNORECASE | re.ASCII)
_BLOCKED = frozenset(
    "exe msi msix appx bat cmd ps1 psm1 vbs vbe js jse wsf wsh hta scr pif cpl jar py pyw sh lnk "
    "url website scf reg inf dll sys ocx docm dotm xlsm xltm xlam xlsb pptm potm ppam ppsm sldm "
    "doc xls ppt zip rar 7z tar gz tgz bz2 xz cab iso img vhd vhdx html htm mht mhtml svg xml "
    "chm hlp rdp one onepkg rs toml ts tsx jsx c h cpp cs go rb java kt swift css scss json yaml "
    "yml ini cfg conf log sql db ipynb".split()
)
_TALK = {
    "source",
    "question",
    "questions",
    "issue",
    "issues",
    "ended",
    "up",
    "a",
    "an",
    "your",
    "it",
    "that",
    "them",
    "to",
    "ai",
    "pull",
    "merge",
    "ticket",
    "bug",
    "bugs",
}

_NEVER_DELETE = Answer(
    "REFUSED_DELETE", "I never delete everything, and I never delete anything for good."
)
_REFUSALS = (
    (
        re.compile(rf"unlock(?: (?:{_LAPTOP}|(?:(?:the|my|this) )?screen|windows|it))?"),
        Answer(
            "REFUSED_UNLOCK",
            "I can never unlock the laptop, and I never store or type a Windows password. "
            "Only you can sign in.",
        ),
    ),
    (
        re.compile(
            r"(?:delete|erase|wipe|remove|destroy) (?:everything|all|it all|"
            r"(?:all )?(?:(?:of )?(?:my|the) )?(?:files|data|documents|folders|disk|drive|"
            r"hard drive|laptop|computer|pc))(?: (?:on|from) "
            rf"(?:{_LAPTOP}|(?:(?:the|my|this) )?(?:disk|drive)))?|"
            r"format (?:(?:my|the|this) )?(?:hard )?(?:disk|drive|laptop|computer|pc)|"
            r"empty (?:(?:my|the) )?(?:recycle bin|recycling bin|trash)"
        ),
        _NEVER_DELETE,
    ),
    (
        re.compile(
            r"(?:run|execute|start) (?:(?:this|that|the|a|my|these)(?: following)? )?"
            r"(?:commands?|scripts?|shell command|powershell|cmd|terminal)(?:: ?.*)?"
        ),
        Answer(
            "REFUSED_COMMAND",
            "I never run commands or scripts. I can only do the fixed actions in Settings.",
        ),
    ),
    (
        re.compile(
            r"(?:shut ?down|restart|reboot|power off|turn off|hibernate|log off|log out|"
            rf"sign out)(?: (?:of )?(?:{_LAPTOP}|windows))"
        ),
        Answer(
            "REFUSED_POWER", "I can lock the laptop or put it to sleep. I cannot switch it off."
        ),
    ),
    (
        re.compile(
            r"(?:disable|turn off|switch off|stop|change) (?:(?:the|my|windows) )*"
            r"(?:firewall|defender|antivirus|virus protection|bitlocker|uac|security settings|"
            r"windows update)"
        ),
        Answer("REFUSED_SECURITY", "I never change security settings."),
    ),
    (
        re.compile(
            r"(?:type|enter|save|store|remember) (?:(?:my|the|this) )?(?:windows )?"
            r"(?:password|pin)(?:: ?.*| is .*)?"
        ),
        Answer("REFUSED_PASSWORD", "I never store or type a password."),
    ),
    (
        re.compile(r"(?:open|start|launch|run) .+ as (?:an? )?admin(?:istrator)?"),
        Answer("REFUSED_ADMINISTRATOR", "I never start anything as administrator."),
    ),
)
_CHAT = "If this was not for the laptop, choose the mode Conversation and send it again."
_ONE_AT_A_TIME = Answer("ONE_AT_A_TIME", f"Please give me one computer command at a time. {_CHAT}")
# "my wifi password is ...". The search text goes to a website, so better one search too few.
_TELLS_SECRET = re.compile(
    r"\b(?:my|our|the)(?: \w+){0,3} (?:password|passcode|pin)(?: code)? ?(?:is|=|:) ?"
    r"(?!(?:not|wrong|incorrect|invalid|too|lost|forgotten|expired)\b)\S",
    re.IGNORECASE,
)
_NOT_IN_FOLDER = Answer(
    "PATH_REFUSED",
    "I open files only by name inside a folder that you allowed in Settings. "
    'Example: "open report.pdf" or "open Documents/report.pdf".',
)


_QUOTES = re.compile(r"[\"`<>|“”„«»‹›‘‚‛]|(?<![^\W\d_])['’]|['’](?![^\W\d_])")


def _hidden(text: str) -> bool:
    """A control or invisible character, or another space than the usual one."""
    return any(
        unicodedata.category(char)[0] == "C" or (char.isspace() and char != " ") for char in text
    )


def _nothing(name: str, folders: Sequence[Folder]) -> list[tuple[Folder, Kind]]:
    return []


def parse(
    text: str,
    settings: ComputerSettings,
    find: Find,
    look: Look = _nothing,
    find_folder: Find | None = None,
) -> Command | Answer | None:
    if not settings.any_on():
        return None
    if find_folder is None:
        folder_finder: Find = lambda name, folders: [  # noqa: E731
            folder for folder, kind in look(name, folders) if kind == "folder"
        ]
    else:
        folder_finder = find_folder
    # The text of a message stays exactly as it was typed, so it is looked at before the others.
    stripped = text.strip()
    if message := _WHATSAPP.fullmatch(stripped):
        result = _message(message, len(stripped), settings)
        if isinstance(result, Answer) and result.code == "PERSON_NOT_KNOWN":
            if wrong := _whatsapp_format(stripped, settings, after_colon=True):
                return wrong
        if result is not None:
            return result
    if wrong := _whatsapp_format(stripped, settings):
        return wrong
    if _compound_whatsapp(stripped, settings, find, look, folder_finder):
        return _ONE_AT_A_TIME
    cleaned = _clean(text)
    if cleaned is None:
        return None
    sentence, asked = cleaned
    result = _single(sentence, settings, find, look, folder_finder)
    # A new name may contain "and", so a second command is looked for there too.
    if result is None or isinstance(result, SearchSite | CreateFolder | RenameItem | Answer):
        if _several(sentence, settings, find, look, folder_finder):
            return _ONE_AT_A_TIME
    if asked and _real_question(result, sentence):
        return None
    return _switched(result, settings)


def _real_question(result: Command | Answer | None, sentence: str) -> bool:
    """ "can you open bank accounts?" is about something else, so it gets no help text."""
    if isinstance(result, SearchSite):
        return _ASKS_MORE.search(result.query) is not None
    return isinstance(result, Answer) and (
        result.code in {"NOT_KNOWN", "NO_SEARCH_ADDRESS", "PLACE_NOT_KNOWN", "ITEM_NOT_FOUND"}
        or (result.code == "PATH_REFUSED" and not re.search(r"[\\/:]", sentence))
    )


def _clean(text: str) -> tuple[str, bool] | None:
    """One line of plain words, and whether it is asked: "can you ..." or with "?" at the end.

    Quotes, code marks and hidden characters make it no command.
    """
    text = text.strip(" ")
    if not text or len(text) > LIMIT:
        return None
    if _hidden(text) or _QUOTES.search(text):
        return None
    text = re.sub(r" +", " ", text)
    polite = _POLITE.match(text)
    assert polite is not None  # Every part of it is optional.
    if text.endswith("?") and not polite[0]:
        return None
    asked = polite["you"] is not None or text.endswith("?")
    text = text[polite.end() :].rstrip(".!? " if polite[0] else ".! ")
    first, space, rest = text.partition(" ")
    verb = _VERB.get(first.casefold())
    # Without a polite beginning, "please" at the end of a search may belong to the search text.
    if polite[0] or verb not in {None, "search"}:
        rest = re.sub(r",? please$", "", rest, flags=re.IGNORECASE)
    return (verb or first) + space + rest, asked


def _single(
    sentence: str,
    settings: ComputerSettings,
    find: Find,
    look: Look,
    find_folder: Find,
) -> Command | Answer | None:
    first, _, rest = sentence.partition(" ")
    verb = _VERB.get(first.casefold())
    if verb is not None:
        sentence = f"{verb} {rest}"
    lower = sentence.lower()
    for pattern, refusal in _REFUSALS:
        if pattern.fullmatch(lower):
            return refusal
    if _UNDO.fullmatch(sentence):
        return UndoLast()
    if verb is None or not rest:
        return None
    if verb == "search":
        return _search(sentence, settings)
    if verb == "play":
        return _play(rest, settings)
    if _LOCK.fullmatch(lower):
        return LockLaptop()
    if _SLEEP.fullmatch(lower):
        return SleepLaptop()
    if verb in {"open", "start", "launch"}:
        return _open(verb, rest, settings, find, find_folder)
    if verb == "create":
        return _create(rest, settings, look)
    if verb == "move":
        return _move(MoveItem, rest, settings, look)
    if verb == "copy":
        return _move(CopyItem, rest, settings, look)
    if verb == "rename":
        return _rename(rest, settings, look)
    if verb == "delete":
        return _delete(rest, settings, look)
    return None


def _several(
    sentence: str,
    settings: ComputerSettings,
    find: Find,
    look: Look,
    find_folder: Find,
) -> bool:
    """A command, and then more words after "and", "then" or a comma."""
    for cut in _CONNECTOR.finditer(sentence):
        head, tail = sentence[: cut.start()], sentence[cut.end() :]
        if not head or not tail:
            continue
        first = _single(head, settings, find, look, find_folder)
        if first is None or (isinstance(first, Answer) and not first.code.startswith("REFUSED")):
            continue
        # The words after a search or a new name may belong to it.
        if not isinstance(first, SearchSite | CreateFolder | RenameItem):
            return True
        second = _single(tail, settings, find, look, find_folder)
        if second is not None and (settings.change or not _of_changes(second)):
            return True
        if settings.whatsapp and (
            _WHATSAPP.fullmatch(tail) or _whatsapp_format(tail, settings) is not None
        ):
            return True
    return False


def _of_changes(result: Command | Answer) -> bool:
    return isinstance(result, Change) or (isinstance(result, Answer) and result.group == "change")


def _switched(
    result: Command | Answer | None, settings: ComputerSettings
) -> Command | Answer | None:
    if result is None or (
        isinstance(result, Answer) and result.code.startswith(("REFUSED", "NOT_YET"))
    ):
        return result
    if isinstance(result, LockLaptop | SleepLaptop):
        on, group = settings.power, "Lock and sleep"
    elif _of_changes(result):
        on, group = settings.change, "Changing files and folders"
    else:
        on, group = settings.open, "Opening things"
    if on:
        return result
    if isinstance(result, Answer):
        return None
    return Answer("GROUP_OFF", f"{group} is switched off in Settings, Computer control.")


def _private(text: str) -> bool:
    return (
        contains_credential(text)
        or contains_sensitive_data(text)
        or _TELLS_SECRET.search(text) is not None
    )


def _message(
    found: re.Match[str], length: int, settings: ComputerSettings
) -> Command | Answer | None:
    """An exact name from the list and the exact text, or an answer. Words that look like a message
    to a person never go to the chat by themselves, because a model could read them there."""
    words = (found["who"] or found["whom"]).split()
    name, text = " ".join(words), found["text"].strip()
    listed = [person for person in settings.people if person.name.casefold() == name.casefold()]
    if not listed and (not text or words[0].casefold() in _ABOUT_WHATSAPP):
        return None
    if not settings.whatsapp:
        return Answer(
            "GROUP_OFF", f"WhatsApp is switched off in Settings, Computer control. {_CHAT}"
        )
    if not listed:
        return Answer(
            "PERSON_NOT_KNOWN",
            "Nothing was opened. I write only to a person from your list in Settings, by the exact "
            f"name and never to a typed number. {_CHAT}",
        )
    if not text:
        return Answer("MESSAGE_EMPTY", 'Write the text after the colon: "whatsapp Sara: hello".')
    if _hidden(text) or _INVISIBLE.search(text) or _QUOTES.search(text):
        return Answer(
            "MESSAGE_NOT_SUPPORTED",
            "Nothing was opened. A message is one line without quotes and hidden characters. "
            "Some emoji contain hidden characters.",
        )
    if _private(text):
        return Answer(
            "REFUSED_PRIVATE", "This looks like a password or private number. Nothing was opened."
        )
    try:
        chat_link(listed[0].number, text)
    except ValueError:
        length = LIMIT + 1
    if length > LIMIT:
        return Answer(
            "MESSAGE_TOO_LONG",
            f"Nothing was opened. The whole line may have at most {LIMIT} characters, and fewer "
            "with emoji or other scripts.",
        )
    return WriteMessage(listed[0], text)


def _flat_whatsapp(text: str) -> str:
    """Replace horizontal spaces, invisible fillers, and format chars with plain spaces."""
    replaced = "".join(
        " " if unicodedata.category(ch) == "Cf" or _INVISIBLE.fullmatch(ch) else ch for ch in text
    )
    return _HSPACE.sub(" ", replaced).strip(" ")


def _compound_whatsapp(
    text: str,
    settings: ComputerSettings,
    find: Find,
    look: Look,
    find_folder: Find,
) -> bool:
    """Catch a trailing wrong-form WhatsApp command even with non-ASCII or invisible spaces."""
    if not settings.whatsapp or not settings.people:
        return False
    flat = _flat_whatsapp(text)
    if "whatsapp" not in flat.casefold():
        return False
    for cut in _CONNECTOR.finditer(flat):
        head, tail = flat[: cut.start()].strip(), flat[cut.end() :].strip()
        if not head or not tail:
            continue
        cleaned = _clean(head)
        if cleaned is None:
            continue
        first = _single(cleaned[0], settings, find, look, find_folder)
        if first is None or (isinstance(first, Answer) and not first.code.startswith("REFUSED")):
            continue
        if _WHATSAPP.fullmatch(tail) or _whatsapp_format(tail, settings) is not None:
            return True
    return False


def _whatsapp_format(
    text: str, settings: ComputerSettings, *, after_colon: bool = False
) -> Answer | None:
    """Stop wrong-form WhatsApp lines to a listed person so private text never goes to chat."""
    if not settings.whatsapp or not settings.people:
        return None
    flat = _HSPACE.sub(" ", text) if after_colon else _flat_whatsapp(text)
    if "whatsapp" not in flat.casefold():
        return None
    polite = _POLITE.match(flat)
    body = flat[polite.end() :] if polite else flat
    end = r"(?=$|[^\w])"
    for person in sorted(settings.people, key=lambda item: len(item.name), reverse=True):
        name = re.escape(person.name)
        is_me = person.name.casefold() == "me"
        if after_colon:
            # Strip trailing invisible/format chars before ":" only (never inside a name).
            trimmed_body = re.sub(
                rf"[\u200b-\u200f\u2060\ufeff\u180e\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f"
                rf"\u2800\u3164\uffa0\ufe00-\ufe0e\U000e0100-\U000e01ef]+(?={_SP}*[:：])",
                "",
                body,
            )
            patterns: tuple[str, ...] = (
                rf"whatsapp (?:(?:message )?(?:to|for) |message ){name}{_SP}*[:：].*",
            )
            if trimmed_body != body:
                patterns = (
                    *patterns,
                    rf"whatsapp {name}{_SP}*[:：].*",
                )
            body_to_check = trimmed_body
        else:
            body_to_check = body
            msg_after_name = (
                r"(?:(?:on|via|in) whatsapp|(?:a )?(?:(?:quick |short )?whatsapp(?: message)?|"
                r"(?:message|text) (?:on|via|in) whatsapp))"
            )
            me_after_name = (
                r"(?:(?:on|via|in) whatsapp|(?:a )?(?:quick |short )?whatsapp(?: message)?[:：])"
            )
            patterns = (
                rf"whatsapp (?:(?:message )?(?:to|for) |message ){name}{end}.*",
                rf"whatsapp {name}(?:[,;.\-–—!?\u2236\u05c3\ufe55] *|\s+)\S.*",
                *(
                    (rf"whatsapp {name}{_SP}*[:：].*",)
                    if flat != _HSPACE.sub(" ", text).strip(" ")
                    else ()
                ),
                rf"(?:message|text|tell|send|write|ping|dm) (?:(?:to|for) )?{name}(?: please)? "
                rf"{me_after_name if is_me else msg_after_name}" + ("" if is_me else end) + r".*",
                rf"(?:send|write|message) (?:a )?(?:(?:quick|short) )?whatsapp(?: message)? "
                rf"(?:to|for) {name}{end}.*",
                rf"(?:send|write|message) (?:a )?(?:(?:quick|short) )?(?:message|text) "
                rf"(?:to|for) {name} (?:on|via|in) whatsapp{end}.*",
                rf"(?:send|write|tell|message|text) (?:on|via|in) whatsapp "
                rf"(?:to|for) {name}{end}.*",
                rf"(?:send|write|tell) {name} [^\r\n]+ (?:on|via|in) whatsapp{end}.*",
                rf"(?:send|write) [^\r\n]+ (?:to|for) {name} (?:on|via|in) whatsapp{end}.*",
            )
        if any(
            re.fullmatch(pattern, body_to_check, re.IGNORECASE | re.DOTALL) for pattern in patterns
        ):
            return Answer(
                "MESSAGE_FORMAT",
                f"Write a colon after the name: whatsapp {person.name}: your text. {_CHAT}",
            )
    return None


def _search_sites(settings: ComputerSettings) -> list[tuple[str, Site | None]]:
    listed: list[tuple[str, Site | None]] = [
        (name, site) for site in settings.sites for name in site.names()
    ]
    known = {name.casefold() for name, _ in listed}
    listed += [(name, None) for name in DEFAULT_SEARCH if name.casefold() not in known]
    return listed


def _resolve_site_query(
    found: list[tuple[str, Site | None, str]], *, play: bool = False
) -> Command | Answer | None:
    if not found:
        return None
    # "search Google for projects on GitHub" is one search if GitHub has no search address.
    usable = [reading for reading in found if reading[1] is None or reading[1].search]
    if not usable:
        return Answer(
            "NO_SEARCH_ADDRESS",
            f"{found[0][0]} has no search address. You can add one in Settings.",
        )
    if len(usable) > 1 and any(site for _, site, _ in usable):
        choices = dict.fromkeys(f'"search {title} for cats"' for title, site, _ in usable if site)
        return Answer("WHICH_SITE", f"Which website? Write for example {' or '.join(choices)}.")
    title, site, query = usable[0]
    if site is None or site.search is None:
        return Answer("SITE_NOT_LISTED", f"{title} is not in your list of known websites.")
    if len(query) > 200:
        return Answer("SEARCH_TOO_LONG", "The search text is too long.")
    if _private(query):
        return Answer(
            "REFUSED_PRIVATE", "This looks like a password or private number. I did not send it."
        )
    try:
        return SearchSite(site.name, query, search_address(site.search, query), play=play)
    except ValueError:
        return Answer(
            "SEARCH_NOT_POSSIBLE", "This text is too long or does not fit in the search address."
        )


def _search(sentence: str, settings: ComputerSettings) -> Command | Answer | None:
    rest = sentence.partition(" ")[2]
    found: list[tuple[str, Site | None, str]] = []
    for name, site in _search_sites(settings):
        for pattern in (rf"{re.escape(name)} for (.+)", rf"(?:for )?(.+) on {re.escape(name)}"):
            if match := re.fullmatch(pattern, rest, re.IGNORECASE):
                reading = (site.name if site else name, site, match[1].strip())
                if reading not in found:
                    found.append(reading)
    return _resolve_site_query(found)


def _play(rest: str, settings: ComputerSettings) -> Command | Answer | None:
    """Only "play <text> on <website>" opens a search. Without a website it stays chat."""
    found: list[tuple[str, Site | None, str]] = []
    for name, site in _search_sites(settings):
        if match := re.fullmatch(rf"(.+) on {re.escape(name)}", rest, re.IGNORECASE):
            query = match[1].strip()
            if query:
                reading = (site.name if site else name, site, query)
                if reading not in found:
                    found.append(reading)
    return _resolve_site_query(found, play=True)


def _open(
    verb: str,
    target: str,
    settings: ComputerSettings,
    find: Find,
    find_folder: Find,
) -> Command | Answer | None:
    found = _named(target, settings)
    kind = None
    if not found and (match := _QUALIFIER.fullmatch(target)):
        kind, target = _KIND[match["kind"].lower()], match["rest"]
        if kind != "file":
            expected: type[Command] = {
                "site": OpenSite,
                "program": OpenProgram,
                "folder": OpenFolder,
            }[kind]
            found = [item for item in _named(target, settings) if isinstance(item, expected)]
    elif not found and (match := re.fullmatch(r"(?:the|my) (.+)", target, re.IGNORECASE)):
        found = _named(match[1], settings)
        target = match[1]
    suffix = PureWindowsPath(target).suffix.lower().removeprefix(".")
    named_file: Answer | None = None
    if kind in {None, "file"} and suffix in OPENABLE and ":" not in target and "\\" not in target:
        files = _files(target, settings, find)
        if isinstance(files, Answer):
            named_file = files
        else:
            found += files
    named_folder: Answer | None = None
    first_part, has_slash, _ = target.partition("/")
    allowed_names = {folder.name.casefold() for folder in settings.folders}
    is_allowed_prefix = has_slash and first_part.casefold() in allowed_names
    is_domain_url = _DOMAIN.fullmatch(target) is not None
    if (
        not found
        and (
            kind == "folder"
            or (kind is None and is_allowed_prefix and not is_domain_url and suffix not in OPENABLE)
        )
        and not _SCHEME.match(target)
        and not target.startswith(("\\", "~", "%"))
    ):
        folders = _folders(target, kind, settings, find_folder)
        if isinstance(folders, Answer):
            named_folder = folders
        else:
            found += folders
    if len(found) > 1:
        return _which(target, found)
    if found:
        return found[0]
    if named_file is not None:
        return named_file
    if named_folder is not None:
        if kind == "folder" and named_folder.code == "FOLDER_NOT_FOUND" and suffix in OPENABLE:
            return Answer(
                "FOLDER_NOT_FOUND",
                f"I did not find folder {target}. That looks like a .{suffix} file; "
                f'write "open {target}".',
            )
        if kind is None and named_folder.code == "FOLDER_NOT_FOUND" and suffix in _BLOCKED:
            return _unknown(verb, kind, target, suffix, settings)
        return named_folder
    return _unknown(verb, kind, target, suffix, settings)


def _named(name: str, settings: ComputerSettings) -> list[Command]:
    """Whole names only. A name with a slip is not a match."""
    wanted = name.casefold()
    return [
        *(OpenSite(site) for site in settings.sites if _is_called(site, wanted)),
        *(OpenProgram(program) for program in settings.programs if _is_called(program, wanted)),
        *(OpenFolder(folder) for folder in settings.folders if folder.name.casefold() == wanted),
    ]


def _is_called(entry: Site | Program, wanted: str) -> bool:
    return any(name.casefold() == wanted for name in entry.names())


def _files(target: str, settings: ComputerSettings, find: Find) -> list[OpenFile] | Answer:
    if not settings.open:
        return []
    try:
        relative_path(target)
    except Denied:
        if any(part in {"", ".", ".."} for part in target.split("/")):
            return _NOT_IN_FOLDER
        return Answer(
            "NAME_NOT_SUPPORTED",
            "I can open a file only if its name has plain letters, digits, spaces, dots, "
            "hyphens and underscores.",
        )
    if not settings.folders:
        return Answer("NO_FOLDER", "You have not allowed a folder yet. Add one in Settings.")
    first, slash, rest = target.partition("/")
    chosen = [folder for folder in settings.folders if folder.name.casefold() == first.casefold()]
    if slash and chosen:
        folders, name = chosen, rest
    else:
        folders, name = settings.folders, target
    found = [OpenFile(folder, name) for folder in find(name, folders)]
    if not found:
        return Answer("FILE_NOT_FOUND", f"I did not find {target} in your allowed folders.")
    return found


def _folders(
    target: str, kind: str | None, settings: ComputerSettings, find_folder: Find
) -> list[OpenFolder] | Answer:
    if not settings.open:
        return []
    if ":" in target or "\\" in target:
        return _NOT_IN_FOLDER
    try:
        relative_path(target)
    except Denied:
        if any(part in {"", ".", ".."} for part in target.split("/")):
            return _NOT_IN_FOLDER
        return Answer(
            "NAME_NOT_SUPPORTED",
            "I can open a folder only if its name has plain letters, digits, spaces, dots, "
            "hyphens and underscores.",
        )
    if not settings.folders:
        return Answer("NO_FOLDER", "You have not allowed a folder yet. Add one in Settings.")
    first, slash, rest = target.partition("/")
    if slash:
        if len(rest) > 255:
            return Answer("NAME_NOT_SUPPORTED", "The folder path is too long.")
        chosen = [
            folder for folder in settings.folders if folder.name.casefold() == first.casefold()
        ]
        if not chosen:
            if kind == "folder":
                return Answer(
                    "FOLDER_NOT_FOUND", f"I did not find folder {target} in your allowed folders."
                )
            return []
        found = [OpenFolder(folder, rest) for folder in find_folder(rest, chosen)]
    elif kind == "folder":
        found = [OpenFolder(folder, target) for folder in find_folder(target, settings.folders)]
    else:
        return []
    if not found:
        return Answer(
            "FOLDER_NOT_FOUND", f"I did not find folder {target} in your allowed folders."
        )
    return found


def _which(target: str, found: Sequence[Command]) -> Answer:
    choices = []
    for item in found:
        if isinstance(item, OpenSite):
            choices.append(f"open website {item.site.name}")
        elif isinstance(item, OpenProgram):
            choices.append(f"open program {item.program.name}")
        elif isinstance(item, OpenFile):
            choices.append(f"open file {item.folder.name}/{item.file}")
        elif isinstance(item, OpenFolder):
            choices.append(f"open folder {_path(item.folder, item.inside)}")
    return Answer(
        "WHICH_ONE",
        f"There is more than one {target}. Write "
        + " or ".join(f'"{choice}"' for choice in choices)
        + ".",
    )


def _unknown(
    verb: str, kind: str | None, target: str, suffix: str, settings: ComputerSettings
) -> Command | Answer | None:
    words = target.split(" ")
    if len(words) == 1 and kind in {None, "site"} and "\\" not in target:
        if target.lower().startswith(("https://", "http://")):
            return _address(target)
        if _DOMAIN.fullmatch(target) and (kind == "site" or suffix not in _BLOCKED | OPENABLE):
            return _address("https://" + target)
    if _SCHEME.match(target) or target.startswith(("\\", "/", "~", "%", ".")) or "\\" in target:
        return _NOT_IN_FOLDER
    if suffix in _BLOCKED:
        return Answer(
            "REFUSED_FILE_TYPE",
            f"I never open .{suffix} files. I open documents, pictures, audio and video.",
        )
    if len(words) <= 3 and known_tool(target.replace("command prompt", "cmd")):
        return Answer(
            "REFUSED_PROGRAM",
            "I never open command windows, script tools, installers or administrator tools.",
        )
    if verb != "open" or len(words) > 3 or (kind is None and words[0].casefold() in _TALK):
        return None
    return Answer("NOT_KNOWN", _possible(target, settings))


def _address(value: str) -> Command | Answer:
    try:
        return OpenAddress(safe_address(value))
    except ValueError:
        return Answer(
            "ADDRESS_REFUSED",
            "I open only plain public https addresses, without a user name, a number address "
            "or special characters.",
        )


def _possible(target: str, settings: ComputerSettings) -> str:
    names = (
        [site.name for site in settings.sites]
        + [item.name for item in settings.programs]
        + [folder.name for folder in settings.folders]
    )
    listed = f" You can open: {', '.join(names)}." if names else ""
    return (
        f"I do not know {target}.{listed} You can also open a file by its full name "
        f"from an allowed folder. Names must be written exactly. {_CHAT}"
    )


# Changes of files and folders. Every way to cut the sentence is tried. The look into the folders
# decides, and two ways that fit mean that nothing happens.


def _change_answer(code: str, text: str) -> Answer:
    return Answer(code, text, "change")


def _not_yet(what: str) -> Answer:
    return Answer("NOT_YET", f"{what} is not available yet. Nothing was done. {_CHAT}", "change")


_NAME_RULE = _change_answer(
    "NAME_NOT_SUPPORTED",
    "A name may have plain letters, digits, spaces, dots, hyphens and underscores, "
    "and it may not look like a key or a secret.",
)
_NAME_UNCLEAR = _change_answer(
    "NAME_UNCLEAR",
    "I am not sure where the new name ends, so I did nothing. Write only the command, "
    'for example "create folder 2027 in Work".',
)
_CHANGE_PATH = _change_answer(
    "PATH_REFUSED",
    "I change files only inside a folder that you allowed in Settings. "
    'Example: "move report.pdf to Archive" or "move Work/report.pdf to Archive".',
)


def _cuts(text: str, words: str) -> list[tuple[str, str]]:
    return [
        (text[: cut.start()].strip(), text[cut.end() :].strip())
        for cut in re.finditer(rf" (?:{words}) (?=\S)", text, re.IGNORECASE)
        if text[: cut.start()].strip()
    ]


def _path_problem(name: str) -> Answer | None:
    if "\\" in name or ":" in name or any(part in {"", ".", ".."} for part in name.split("/")):
        return _CHANGE_PATH
    try:
        relative_path(name)
    except Denied:
        return _NAME_RULE
    return None


def _place(text: str, settings: ComputerSettings) -> tuple[Folder, str] | None:
    """A place always begins with the name of a folder from Settings."""
    first, _, rest = text.partition("/")
    for folder in settings.folders:
        if folder.name.casefold() == first.casefold():
            return folder, rest
    return None


def _place_problem(folder: Folder, inside: str, look: Look) -> Answer | None:
    if not inside:
        return None
    if problem := _path_problem(inside):
        return problem
    if any(kind == "folder" for _, kind in look(inside, [folder])):
        return None
    return _change_answer(
        "PLACE_NOT_FOUND", f"There is no folder {inside} in {folder.name}. I do not create it."
    )


def _place_unknown(settings: ComputerSettings) -> Answer:
    names = ", ".join(folder.name for folder in settings.folders)
    return _change_answer(
        "PLACE_NOT_KNOWN",
        "I do not know this place. It must begin with the name of a folder from Settings"
        + (f": {names}. " if names else ". You have not added one yet. ")
        + _CHAT,
    )


def _items(text: str, settings: ComputerSettings, look: Look) -> list[tuple[Folder, str]]:
    """Every file or folder with exactly this name, directly in a folder or by its path."""

    def under(name: str, wanted: str | None) -> list[tuple[Folder, str]]:
        if _path_problem(name):
            return []
        place = _place(name, settings)
        folders: Sequence[Folder] = settings.folders
        if place is not None and place[1]:
            folders, name = [place[0]], place[1]
        return [(folder, name) for folder, kind in look(name, folders) if wanted in {None, kind}]

    if found := under(text, None):
        return found
    if match := _ITEM.fullmatch(text):
        return under(match["rest"], "folder" if match["kind"].lower() == "folder" else "file")
    if match := re.fullmatch(r"(?:the|my) (.+)", text, re.IGNORECASE):
        return under(match[1], None)
    return []


def _bare(text: str) -> str:
    """The name without "the", "file" or "folder" before it."""
    match = _ITEM.fullmatch(text)
    return match["rest"] if match else re.sub(r"^(?:the|my) ", "", text, flags=re.IGNORECASE)


def _names_a_file(text: str, settings: ComputerSettings) -> bool:
    """It looks like a file, or like a path in an allowed folder. Otherwise it may be chat."""
    name = _bare(text)
    suffix = PureWindowsPath(name).suffix.lower().removeprefix(".")
    return suffix in OPENABLE or ("/" in name and _place(name, settings) is not None)


def _missing(text: str, settings: ComputerSettings) -> Answer:
    name = _bare(text)
    place = _place(name, settings)
    if place is not None and not place[1]:
        return _change_answer(
            "FOLDER_ITSELF", f"{place[0].name} is a folder from Settings. I never change it itself."
        )
    if problem := _path_problem(name):
        return problem
    code = "FILE_NOT_FOUND" if _names_a_file(text, settings) else "ITEM_NOT_FOUND"
    return _change_answer(code, f"I did not find {name} in your allowed folders. {_CHAT}")


def _one_of(choices: Sequence[tuple[Change, str]]) -> Change | Answer:
    if len(choices) == 1:
        return choices[0][0]
    texts = " or ".join(f'"{text}"' for _, text in choices)
    return _change_answer(
        "WHICH_ONE", f"I can read this in more than one way, so I did nothing. Write {texts}."
    )


def _path(folder: Folder, inside: str) -> str:
    return f"{folder.name}/{inside}" if inside else folder.name


def _create(rest: str, settings: ComputerSettings, look: Look) -> Change | Answer | None:
    match = _NEW_FOLDER.fullmatch(rest)
    if match is None:
        return None
    what = match["what"]
    readings = [
        (name, place)
        for name, text in _cuts(what, "in")
        if "/" not in name and (place := _place(text, settings)) is not None
    ]
    before, slash, last = what.rpartition("/")
    if slash and last and (place := _place(before, settings)) is not None:
        readings.append((last, place))
    if not readings:
        # "create folder structure for a React project" is chat. A short one gets a hint.
        placed = slash or _cuts(what, "in")
        return _place_unknown(settings) if placed and len(what.split(" ")) <= 4 else None
    if problem := next(
        (problem for name, _ in readings if (problem := _path_problem(name)) is not None), None
    ):
        return problem if problem is _CHANGE_PATH else _NAME_RULE
    if any(_NAME_TALK.search(name) for name, _ in readings):
        return _NAME_UNCLEAR
    problems = [_place_problem(folder, inside, look) for _, (folder, inside) in readings]
    fitting = [
        reading for reading, problem in zip(readings, problems, strict=True) if problem is None
    ]
    if not fitting:
        return problems[0]
    return _one_of(
        [
            (CreateFolder(folder, inside, name), f"create folder {_path(folder, inside)}/{name}")
            for name, (folder, inside) in fitting
        ]
    )


def _move(
    kind: type[MoveItem] | type[CopyItem], rest: str, settings: ComputerSettings, look: Look
) -> Change | Answer | None:
    cuts = _cuts(rest, "to|into")
    known = [(item, place) for item, text in cuts if (place := _place(text, settings)) is not None]
    if not known:
        named = any(_names_a_file(item, settings) for item, _ in cuts)
        return _place_unknown(settings) if named else None
    found = [
        (folder, name, target, inside)
        for item, (target, inside) in known
        for folder, name in _items(item, settings, look)
    ]
    if not found:
        return _missing(known[0][0], settings)
    # A thing that is already in that place is not meant, if there is another one with this name.
    elsewhere = [
        (folder, name, target, inside)
        for folder, name, target, inside in found
        if folder != target or name.rpartition("/")[0].casefold() != inside.casefold()
    ]
    found = elsewhere or found
    problems = [_place_problem(target, inside, look) for _, _, target, inside in found]
    fitting = [reading for reading, problem in zip(found, problems, strict=True) if problem is None]
    if not fitting:
        return problems[0]
    verb = "move" if kind is MoveItem else "copy"
    return _one_of(
        [
            (
                kind(folder, name, target, inside),
                f"{verb} {_path(folder, name)} to {_path(target, inside)}",
            )
            for folder, name, target, inside in fitting
        ]
    )


def _rename(rest: str, settings: ComputerSettings, look: Look) -> Change | Answer | None:
    cuts = _cuts(rest, "to")
    found = [
        (folder, name, new) for item, new in cuts for folder, name in _items(item, settings, look)
    ]
    if not found:
        named = [
            item
            for item, _ in cuts
            if _names_a_file(item, settings) or _place(_bare(item), settings) is not None
        ]
        return _missing(named[0], settings) if named else None
    if all("/" in new or "\\" in new for _, _, new in found):
        return _change_answer(
            "NEW_NAME_ONLY", "Rename needs only the new name. To change the folder, use move."
        )
    fitting = [reading for reading in found if _path_problem(reading[2]) is None]
    if any(_NAME_TALK.search(new) for _, _, new in found):
        return _NAME_UNCLEAR
    if not fitting:
        return _NAME_RULE
    return _one_of(
        [
            (RenameItem(folder, name, new), f"rename {_path(folder, name)} to {new}")
            for folder, name, new in fitting
        ]
    )


def _delete(rest: str, settings: ComputerSettings, look: Look) -> Answer | None:
    """Deleting is planned and not built. Only a clear file or folder gets this answer."""
    item = re.sub(r" (?:permanently|forever|for good)$", "", rest, flags=re.IGNORECASE)
    if not _names_a_file(item, settings) and not _items(item, settings, look):
        return None
    return _NEVER_DELETE if item != rest else _not_yet("Deleting")
