"""Turns a streamed reply into short sentences that are safe to speak."""

import re
from unicodedata import category

from ai_assistant.voice.contracts import MAX_SPEECH, VoiceError, speech_text

# Playback stops after 28 s. This is about 20 s at 15 characters a second.
PIECE = 300
STEP = 500  # text is handled in steps, so that the work grows only with its length
_HELD = 2000  # the most text kept while a line cannot be judged yet

_MARKER = r"(?:[ \t]*(?:>|[-*+]|\d{1,9}[.)]))*[ \t]*"  # quotes and list items before a block
_OPENS = re.compile(_MARKER + r"(`{3,}(?=[^`]*$)|~{3,})")
_HOLDS = re.compile(_MARKER + r"(?:```|~~~)")
_LATE_TILDES = re.compile(r"(?:(?<=:)|(?<=:\s)|(?<=\s)(?=~{3,}[\w+-]))(~{3,})[\w+-]*\s*$")
_TICKS = re.compile(r"`+")
_QUOTE = re.compile(r" {0,3}> ?")
_ITEM = re.compile(r"([-*+]|\d{1,9}[.)])([ \t]+)")
_REFERENCE = re.compile(r"\s*\[[^\]]+\]:\s")
_HIDDEN = re.compile(r"<(?:(pre|script|style|code)\b|!--)", re.I)
_BOUNDARY = re.compile(r"[.!?…][\"'”’)\]*_`]*\s+")
_NO_END = re.compile(r"(?:^\s*\d+|(?:^|\s)(?:e\.g|i\.e|mrs?|ms|dr|prof|vs|[a-z]))\.\s*$", re.I)
_CODE_SPAN = re.compile(r"(?<!`)(`{3,})(?!`).*?(?<!`)\1(?!`)")
_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_LINK = re.compile(r"\[([^\]]*)\](?:\([^)]*\)|\[[^\]]*\])")
_ADDRESS = re.compile(
    r"\]\([^)\s]*\)?"
    r"|[a-z][a-z0-9+.-]{1,20}://\S+"
    r"|(?:mailto|tel|data|javascript|file):\S+"
    r"|\bwww\.\S+"
    r"|(?<!\S)\S+@[\w-]+\.\S+"
    r"|\blocalhost(?::\d+|/)\S*"
    r"|\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?(?:/\S*)?"
    r"|(?<![\w.-])\.*(?:[\w-]+\.)+(?!js/)[^\W\d_]{2,}(?::\d+)?/\S*"
    r"|(?<![\w.-])\.*(?:[\w-]+\.)+(?:com|org|net|edu|gov|io)\b"
    r"|(?<![\w.-])\.*(?:[\w-]+\.)+(?-i:ai|app|dev|de|uk|eu|pk|fr|nl|ch|info|biz|xyz|cloud|site)\b",
    re.I,
)
_TAG = re.compile(r"</?[a-z][^<>]*>", re.I)
_PREFIX = re.compile(r"^[\s>]*(?:#{1,6}\s+|[-*+]\s+(?:\[[ x]\]\s+)?)?", re.I)
_MARKS = re.compile(r"[*_~`|\[\]]")
_LOOSE = re.compile(r"\s+([.,!?;:])")


def _clean(text: str) -> str:
    text = _IMAGE.sub(" ", _CODE_SPAN.sub(" ", text))
    text = _LINK.sub(r"\1", text)
    text = _TAG.sub(" ", _ADDRESS.sub(" ", text))
    text = _MARKS.sub(" ", _PREFIX.sub("", text))
    return _LOOSE.sub(r"\1", " ".join(text.split()))


def _unquoted(line: str) -> tuple[int, str]:
    depth = at = 0
    while match := _QUOTE.match(line, at):
        depth, at = depth + 1, match.end()
    return depth, line[at:]


def _width(text: str) -> int:
    return len(text) + 3 * text.count("\t")


def _indent(line: str) -> int:
    return _width(line[: len(line) - len(line.lstrip(" \t"))])


def _open_ticks(line: str, least: int = 1) -> re.Match[str] | None:
    """The first run of at least this many ticks that no equal run closes."""
    if "`" not in line:
        return None
    runs = list(_TICKS.finditer(line))
    last = {len(run[0]): index for index, run in enumerate(runs)}
    at = 0
    while at < len(runs):
        size = len(runs[at][0])
        if last[size] > at:
            at += 1
            while len(runs[at][0]) != size:
                at += 1
        elif size >= least:
            return runs[at]
        at += 1
    return None


def _whole(text: str) -> bool:
    tag = text.rfind("<")
    return (
        _open_ticks(text) is None
        and text.count("[") <= text.count("]")
        and text.count("(") <= text.count(")")
        and not (0 <= tag < len(text) - 1 and ">" not in text[tag:] and not text[tag + 1].isspace())
    )


class ReplySplitter:
    """Feed the parts of one reply in order, then call ``finish`` once.

    Text that could still turn out to be code or a link is held back until that is known.
    In doubt it is not spoken.
    """

    def __init__(self, limit: int = PIECE) -> None:
        if not 20 <= limit <= MAX_SPEECH:
            raise VoiceError("Invalid spoken text limit.")
        self._limit = limit
        self._line = ""
        self._scanned = 0  # up to here the line holds no usable sentence end
        self._started = False  # part of this line was already given out
        self._fence = ""  # the ticks or tildes that end the current code block
        self._fence_at = (0, 0)  # its quote depth and indent
        self._hidden = ""  # what ends the current hidden HTML part
        self._depth = 0  # quote depth of the last line
        self._columns: list[int] = []  # where the text of each open list item starts
        self._line_at = (0, 0)  # quote depth and text column of the current line
        self._skip_word = False
        self.rest_hidden = False  # the reply ended inside code

    def feed(self, text: str) -> list[str]:
        found: list[str] = []
        for at in range(0, len(text), STEP):
            found += self._step(text[at : at + STEP])
        return found

    def _step(self, text: str) -> list[str]:
        # Hidden characters go first. They could otherwise break up a link.
        text = "".join(
            "\n" if char in "\r\n" else char
            for char in text
            if char in "\r\n\t" or not category(char).startswith("C")
        )
        found: list[str] = []
        for part in re.split(r"(\n)", text):
            if part == "\n":
                found += self._end_line()
            elif part:
                self._line += part
                found += self._sentences()
        return found

    def finish(self) -> list[str]:
        found = self._end_line()
        self.rest_hidden = bool(self._fence or self._hidden)
        self._fence = self._hidden = ""
        return found

    def _drop(self, count: int) -> None:
        self._line = self._line[count:]
        self._scanned = 0

    def _sentences(self) -> list[str]:
        if self._skip_word:
            space = re.search(r"\s", self._line)
            self._drop(space.start() if space else len(self._line))
            self._skip_word = space is None
        found: list[str] = []
        while self._line:
            if self._hidden:
                if not self._leave_hidden():
                    break
                continue
            if self._must_wait():
                self._line = self._line[:_HELD]
                break
            if len(self._line) > 4 * self._limit:
                self._drop_loose_ticks()
            hidden = self._enter_hidden()
            if hidden is not None:
                found += hidden
                continue
            code = "```" in self._line
            if code and (self._line[-1] == "`" or _open_ticks(self._line, 3)):
                self._line = self._line[:_HELD]
                break
            if code:
                # Complete code. It goes now, so that no cut can fall into it.
                self._line, count = _CODE_SPAN.subn(" ", self._line)
                self._scanned = 0 if count else self._scanned
            end = self._sentence_end()
            if end:
                self._begin_line()
                found += self._pieces(self._line[:end])
                self._drop(end)
                continue
            if len(self._line) > 4 * self._limit:
                self._drop(len(self._line))
                self._skip_word = True
            break
        return found

    def _must_wait(self) -> bool:
        """The whole line is needed to know whether this is a code block."""
        if self._fence:
            return True
        return not self._started and bool(
            _HOLDS.match(self._line) or self._is_indented_code(self._line)
        )

    def _drop_loose_ticks(self) -> None:
        """One or two ticks without a partner are ordinary characters."""
        while self._line[-1:] != "`" and (tick := _open_ticks(self._line)) and len(tick[0]) < 3:
            self._line = self._line[: tick.start()] + " " + self._line[tick.end() :]
            self._scanned = 0

    def _begin_line(self) -> None:
        """Remember the quote and the list that this line belongs to."""
        if self._started:
            return
        self._started = True
        depth, inner = _unquoted(self._line)
        body = inner.lstrip(" \t")
        if not body:
            return
        if depth != self._depth:
            self._depth, self._columns = depth, []
        indent = _indent(inner)
        while self._columns and self._columns[-1] > indent:
            self._columns.pop()
        if item := _ITEM.match(body):
            gap = _width(item[2])
            self._columns.append(indent + len(item[1]) + (gap if gap <= 4 else 1))
        self._line_at = (depth, self._columns[-1] if self._columns else indent)

    def _is_indented_code(self, line: str) -> bool:
        """Four columns to the right of the text it belongs to."""
        depth, inner = _unquoted(line)
        if not inner.strip(" \t"):
            return False
        indent = _indent(inner)
        columns = self._columns if depth == self._depth else []
        return indent - max((at for at in columns if at <= indent), default=0) >= 4

    # Parts of HTML that are not text

    def _enter_hidden(self) -> list[str] | None:
        for match in _HIDDEN.finditer(self._line):
            if _open_ticks(self._line[: match.start()]) is None:
                self._begin_line()
                found = self._pieces(self._line[: match.start()])
                self._hidden = f"</{match[1].lower()}>" if match[1] else "-->"
                self._drop(match.end())
                return found
        return None

    def _leave_hidden(self) -> bool:
        at = self._line.lower().find(self._hidden)
        if at < 0:
            self._line = self._line[-len(self._hidden) :]
            return False
        self._drop(at + len(self._hidden))
        self._hidden = ""
        return True

    def _sentence_end(self) -> int:
        for match in _BOUNDARY.finditer(self._line, self._scanned):
            end = match.end()
            if _whole(self._line[:end]) and not _NO_END.search(self._line[max(0, end - 24) : end]):
                return end
            self._scanned = end
        size = len(self._line)
        if size > 2 * self._limit:
            space = self._line.rfind(" ", 1, self._limit)
            if space > 0 and (_whole(self._line[:space]) or size > 4 * self._limit):
                return space + 1
        return 0

    def _end_line(self) -> list[str]:
        found = self._last_of_line()
        self._drop(len(self._line))
        self._started = self._skip_word = False
        return found

    def _last_of_line(self) -> list[str]:
        line = self._line
        if self._hidden:
            return []
        if self._fence:
            if self._closes(line):
                self._fence = ""
            return []
        if not self._started and line.strip():
            opens = self._opens(line)
            if not opens and self._is_indented_code(line):
                return []
            self._begin_line()
            if opens or _REFERENCE.match(line):
                return []
        if line.endswith("`"):
            self._line += " "  # The run of ticks is complete now.
        self._drop_loose_ticks()
        found: list[str] = []
        while (hidden := self._enter_hidden()) is not None:
            found += hidden
            if not self._leave_hidden():
                return found
        line = self._line
        late = _open_ticks(line, 3) or _LATE_TILDES.search(line)
        if late:
            self._fence = late[late.re.groups]
            self._fence_at = self._line_at
            line = line[: late.start()]
        return found + self._pieces(line)

    def _opens(self, line: str) -> bool:
        depth, inner = _unquoted(line)
        opening = _OPENS.match(inner)
        if opening is None:
            return False
        before = inner[: opening.start(1)]
        self._fence = opening[1]
        self._fence_at = (depth + before.count(">"), _width(before.rpartition(">")[2]))
        return True

    def _closes(self, line: str) -> bool:
        depth, inner = _unquoted(line)
        body = inner.strip(" \t")
        return (
            depth == self._fence_at[0]
            and _indent(inner) <= self._fence_at[1] + 3
            and len(body) >= len(self._fence)
            and not body.strip(self._fence[0])
        )

    def _pieces(self, raw: str) -> list[str]:
        text = _clean(raw)
        found: list[str] = []
        while text:
            cut = len(text)
            if cut > self._limit:
                cut = text.rfind(" ", 1, self._limit + 1)
                cut = cut if cut > 0 else self._limit
            piece, text = text[:cut], text[cut:].lstrip()
            if any(char.isalnum() for char in piece):
                found.append(speech_text(piece))
        return found
