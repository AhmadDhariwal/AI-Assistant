"""A fixed parser. It turns the owner's own short sentence into one exact action, or into nothing.

It has no model and never guesses. ``None`` means: this is not a command, treat it as ordinary chat.
"""

import re
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import PureWindowsPath

from ai_assistant.computer.addresses import DEFAULT_SEARCH, safe_address, search_address
from ai_assistant.computer.contracts import OPENABLE
from ai_assistant.computer.files import known_tool
from ai_assistant.computer.settings import ComputerSettings, Folder, Program, Site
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
class LockLaptop:
    pass


@dataclass(frozen=True, slots=True)
class SleepLaptop:
    pass


Command = OpenSite | SearchSite | OpenAddress | OpenProgram | OpenFile | LockLaptop | SleepLaptop


@dataclass(frozen=True, slots=True)
class Answer:
    """Nothing happens. The owner reads why, or what to write instead."""

    code: str
    text: str


# Which allowed folders have this file directly under the given relative name.
Find = Callable[[str, Sequence[Folder]], list[Folder]]

LIMIT = 300
# Only a few plain slips, and only in the command word itself.
_VERBS = {
    "open": "open opne oepn opn oopen openn poen",
    "start": "start satrt strat",
    "launch": "launch luanch lanch lauch",
    "search": "search serach seach searhc saerch seacrh",
    "lock": "lock lokc lcok lockk",
    "sleep": "sleep slep sleeep",
    "put": "put",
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
_CONNECTOR = re.compile(r"\s*(?:[,;&]|[.!] |\b(?:and|then)\b)\s*", re.IGNORECASE)
_QUALIFIER = re.compile(
    r"(?:the |my )?(?P<kind>website|site|program|app|application|file|document) (?P<rest>.+)",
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
            r"format (?:(?:my|the|this) )?(?:hard )?(?:disk|drive|laptop|computer|pc)"
        ),
        Answer("REFUSED_DELETE", "I cannot delete anything on this laptop."),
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


def parse(text: str, settings: ComputerSettings, find: Find) -> Command | Answer | None:
    if not (settings.open or settings.power):
        return None
    cleaned = _clean(text)
    if cleaned is None:
        return None
    sentence, asked = cleaned
    result = _single(sentence, settings, find)
    if isinstance(result, SearchSite) or (result is None or isinstance(result, Answer)):
        if _several(sentence, settings, find):
            return _ONE_AT_A_TIME
    if asked and _real_question(result, sentence):
        return None
    return _switched(result, settings)


def _real_question(result: Command | Answer | None, sentence: str) -> bool:
    """ "can you open bank accounts?" is about something else, so it gets no help text."""
    if isinstance(result, SearchSite):
        return _ASKS_MORE.search(result.query) is not None
    return isinstance(result, Answer) and (
        result.code in {"NOT_KNOWN", "NO_SEARCH_ADDRESS"}
        or (result.code == "PATH_REFUSED" and not re.search(r"[\\/:]", sentence))
    )


def _clean(text: str) -> tuple[str, bool] | None:
    """One line of plain words, and whether it is asked: "can you ..." or with "?" at the end.

    Quotes, code marks and hidden characters make it no command.
    """
    text = text.strip(" ")
    if not text or len(text) > LIMIT:
        return None
    if any(
        unicodedata.category(char)[0] == "C" or (char.isspace() and char != " ") for char in text
    ):
        return None
    if re.search(r"[\"`<>|“”„«»‹›‘‚‛]|(?<![^\W\d_])['’]|['’](?![^\W\d_])", text):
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


def _single(sentence: str, settings: ComputerSettings, find: Find) -> Command | Answer | None:
    first, _, rest = sentence.partition(" ")
    verb = _VERB.get(first.casefold())
    if verb is not None:
        sentence = f"{verb} {rest}"
    lower = sentence.lower()
    for pattern, refusal in _REFUSALS:
        if pattern.fullmatch(lower):
            return refusal
    if verb is None or not rest:
        return None
    if verb == "search":
        return _search(sentence, settings)
    if _LOCK.fullmatch(lower):
        return LockLaptop()
    if _SLEEP.fullmatch(lower):
        return SleepLaptop()
    if verb in {"open", "start", "launch"}:
        return _open(verb, rest, settings, find)
    return None


def _several(sentence: str, settings: ComputerSettings, find: Find) -> bool:
    """A command, and then more words after "and", "then" or a comma."""
    for cut in _CONNECTOR.finditer(sentence):
        head, tail = sentence[: cut.start()], sentence[cut.end() :]
        if not head or not tail:
            continue
        first = _single(head, settings, find)
        if first is None or (isinstance(first, Answer) and not first.code.startswith("REFUSED")):
            continue
        if not isinstance(first, SearchSite) or _single(tail, settings, find) is not None:
            return True
    return False


def _switched(
    result: Command | Answer | None, settings: ComputerSettings
) -> Command | Answer | None:
    if result is None or (isinstance(result, Answer) and result.code.startswith("REFUSED")):
        return result
    power = isinstance(result, LockLaptop | SleepLaptop)
    if settings.power if power else settings.open:
        return result
    if isinstance(result, Answer):
        return None
    group = "Lock and sleep" if power else "Opening things"
    return Answer("GROUP_OFF", f"{group} is switched off in Settings, Computer control.")


def _search(sentence: str, settings: ComputerSettings) -> Command | Answer | None:
    rest = sentence.partition(" ")[2]
    listed: list[tuple[str, Site | None]] = [
        (name, site) for site in settings.sites for name in site.names()
    ]
    known = {name.casefold() for name, _ in listed}
    listed += [(name, None) for name in DEFAULT_SEARCH if name.casefold() not in known]
    # Every way to read the words: the title of the website, its line and the search text.
    found: list[tuple[str, Site | None, str]] = []
    for name, site in listed:
        for pattern in (rf"{re.escape(name)} for (.+)", rf"(?:for )?(.+) on {re.escape(name)}"):
            if match := re.fullmatch(pattern, rest, re.IGNORECASE):
                reading = (site.name if site else name, site, match[1].strip())
                if reading not in found:
                    found.append(reading)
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
    if contains_credential(query) or contains_sensitive_data(query) or _TELLS_SECRET.search(query):
        return Answer(
            "REFUSED_PRIVATE", "This looks like a password or private number. I did not send it."
        )
    try:
        return SearchSite(site.name, query, search_address(site.search, query))
    except ValueError:
        return Answer(
            "SEARCH_NOT_POSSIBLE", "This text is too long or does not fit in the search address."
        )


def _open(
    verb: str, target: str, settings: ComputerSettings, find: Find
) -> Command | Answer | None:
    found = _named(target, settings)
    kind = None
    if not found and (match := _QUALIFIER.fullmatch(target)):
        kind, target = _KIND[match["kind"].lower()], match["rest"]
        found = [
            item
            for item in _named(target, settings)
            if isinstance(item, OpenSite if kind == "site" else OpenProgram) and kind != "file"
        ]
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
    if len(found) > 1:
        return _which(target, found)
    if found:
        return found[0]
    if named_file is not None:
        return named_file
    return _unknown(verb, kind, target, suffix, settings)


def _named(name: str, settings: ComputerSettings) -> list[Command]:
    """Whole names only. A name with a slip is not a match."""
    wanted = name.casefold()
    return [
        *(OpenSite(site) for site in settings.sites if _is_called(site, wanted)),
        *(OpenProgram(program) for program in settings.programs if _is_called(program, wanted)),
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


def _which(target: str, found: Sequence[Command]) -> Answer:
    choices = []
    for item in found:
        if isinstance(item, OpenSite):
            choices.append(f"open website {item.site.name}")
        elif isinstance(item, OpenProgram):
            choices.append(f"open program {item.program.name}")
        elif isinstance(item, OpenFile):
            choices.append(f"open file {item.folder.name}/{item.file}")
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
    names = [site.name for site in settings.sites] + [item.name for item in settings.programs]
    listed = f" You can open: {', '.join(names)}." if names else ""
    return (
        f"I do not know {target}.{listed} You can also open a file by its full name "
        f"from an allowed folder. Names must be written exactly. {_CHAT}"
    )
