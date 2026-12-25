"""Split documents into passages and recognise what a passage does for a question.

Every rule here is about how documentation is written: headings, sentences that introduce an
example, words such as "previously" or "followed by". None may name a subject, site or language.
"""

import re
from bisect import bisect_right
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal

from ai_assistant.retrieval.contracts import ExcerptLocation, RetrievedExcerpt

Intent = Literal["form", "why", "explain"]
Span = tuple[int, int]

_CODE_HINT = re.compile(
    r"\bdef\s+[A-Za-z_]\w*(?:\[[^\]]+\])?\s*\(|"
    r"\bclass\s+[A-Za-z_]\w*(?:\[[^\]]+\])?\s*[:(]|"
    r"^\s*type\s+[A-Za-z_]\w*(?:\[[^\]]+\])?\s*=|"
    r"^\s*(?:from\s+\S+\s+)?import\s+[A-Za-z_]|"
    r"^\s*(?:return|await)\s+\S+|"
    r"\[[A-Z][A-Za-z0-9_]*(?::[^\]]+)?\]|"
    r"->|:=|\(\)\s*:",
    re.MULTILINE,
)
# Marks that ordinary headings and sentences do not contain.
_LITERAL_MARKS = re.compile(r"[{}\[\]=;|\\<>]|(?:^|\s)--?[A-Za-z]|^\s*(?:\$|>>>)\s")
_FIELD = re.compile(r"[A-Za-z][\w-]*:\s+\S")
_SENTENCE_START = re.compile(r"(?<=[.!?])\s+(?=[\"'(\u201c]?[A-Z0-9])")


def has_code_construct(text: str) -> bool:
    return bool(_CODE_HINT.search(text))


def heading_lines(lines: Sequence[str]) -> set[int]:
    """Markdown headings, a page title, and short unpunctuated lines standing on their own."""
    found: set[int] = set()
    before = ""  # Last line with text. After "for example:" a lone line is the example.
    for i, line in enumerate(lines):
        text = line.strip()
        following = lines[i + 1].strip() if i + 1 < len(lines) else ""
        if line.startswith("#"):
            # A comment sits directly on the code or on the next comment line.
            comment = following.startswith("#") and not text.startswith("##")
            if not (comment or before.startswith("#")) and not has_code_construct(following):
                found.add(i)
        elif 0 < len(text) <= 100 and text[-1] not in ".!?:;,)]}`":
            alone = (i == 0 or not lines[i - 1].strip() or i - 1 in found) and (
                i + 1 < len(lines) and not following
            )
            title = i == 0 and any(rest.strip() for rest in lines[1:])
            literal = (
                has_code_construct(text)
                or _LITERAL_MARKS.search(line)
                or _FIELD.match(text)
                or before.endswith(":")
                or text[0] in "#abcdefghijklmnopqrstuvwxyz"
            )
            if title and not has_code_construct(text) or alone and not literal:
                found.add(i)
        before = text or before
    return found


@dataclass(frozen=True)
class _Block:
    kind: Literal["heading", "prose", "display"]
    start: int
    end: int


def _blocks(text: str) -> list[_Block]:
    """Headings, paragraphs and displays (code, commands, verse) as character spans."""
    lines = text.splitlines(keepends=True)
    headings = heading_lines([line.rstrip("\r\n") for line in lines])
    blocks: list[_Block] = []
    start: int | None = None
    cursor = 0

    def close(end: int) -> None:
        nonlocal start
        if start is not None:
            blocks.append(_Block(_kind(text[start:end]), start, end))
            start = None

    for i, line in enumerate(lines):
        if i in headings or not line.strip():
            close(cursor)
            if i in headings:
                blocks.append(_Block("heading", cursor, cursor + len(line)))
        elif start is None:
            start = cursor
        cursor += len(line)
    close(cursor)
    return blocks


def _kind(block: str) -> Literal["prose", "display"]:
    lines = [line for line in block.splitlines() if line.strip()]
    literal = sum(1 for ln in lines if has_code_construct(ln) or _LITERAL_MARKS.search(ln))
    if literal * 2 >= len(lines) or re.match(r"\s{2,}\S", lines[0]):
        return "display"
    return "prose" if lines[-1].rstrip()[-1] in ".!?:\"')\u201d" else "display"


def _sections(blocks: Sequence[_Block]) -> list[tuple[list[_Block], list[_Block]]]:
    """Heading runs with the blocks below them."""
    sections: list[tuple[list[_Block], list[_Block]]] = [([], [])]
    for block in blocks:
        if block.kind == "heading":
            if sections[-1][1]:
                sections.append(([], []))
            sections[-1][0].append(block)
        else:
            sections[-1][1].append(block)
    return sections


def _hard_split(text: str, start: int, end: int, limit: int) -> list[Span]:
    """Whole lines while they fit, then words, so a long line is never lost."""
    spans: list[Span] = []
    while end - start > limit:
        window = text[start : start + limit]
        cut = window.rfind("\n") + 1
        if cut < 1:
            space = max(window.rfind(" "), window.rfind("\t"))
            cut = space + 1 if space >= max(1, limit // 2) else limit
        spans.append((start, start + cut))
        start += cut
    return [*spans, (start, end)]


def _introduction(text: str, prose: _Block, end: int, limit: int) -> int | None:
    """Earliest sentence, or else line, of a paragraph that still fits with what follows it."""
    body = text[prose.start : prose.end]
    for pattern in (_SENTENCE_START, re.compile(r"\n(?=\S)")):
        for match in pattern.finditer(body):
            if end - (prose.start + match.end()) <= limit:
                return prose.start + match.end()
    return None


def _section_spans(text: str, body: Sequence[_Block], start: int, limit: int) -> list[Span]:
    """Pack one section. A display keeps the sentence before it and ends its passage."""
    spans: list[Span] = []
    end = start
    shown = False  # The open passage already contains a display.
    soft = int(limit * 0.55)
    last: _Block | None = None

    def flush(next_start: int) -> None:
        nonlocal start, end, shown
        if text[start:end].strip():
            spans.append((start, end))
        start, end, shown = next_start, next_start, False

    for index, block in enumerate(body):
        size = block.end - start
        if block.kind == "prose":
            following = body[index + 1] if index + 1 < len(body) else None
            introduces = following is not None and following.kind == "display"
            opened = bool(last) and end > start
            full = end - start >= soft and not introduces
            if opened and (shown or full or size > limit):
                flush(block.start)
            elif opened and introduces and following is not None and following.end - start > limit:
                flush(block.start)
        elif last is not None and size > limit:
            cut = (
                _introduction(text, last, block.end, limit)
                or _introduction(text, last, min(block.end, block.start + limit // 2), limit)
                if last.kind == "prose"
                else None
            )
            if cut is not None and cut > start:
                end = cut
                flush(cut)
            elif last.kind == "display" or cut is None:
                flush(block.start)
        elif last is not None and last.kind == "display" and end - start >= soft:
            flush(block.start)
        end = block.end
        shown = shown or block.kind == "display"
        if end - start > limit:
            *whole, tail = _hard_split(text, start, end, limit)
            spans.extend(whole)
            start = tail[0]
        last = block
    flush(end)
    return spans


@dataclass(frozen=True)
class Passage:
    location: ExcerptLocation
    text: str
    section: str  # Nearest headings above, even when the passage does not repeat them.


def split_passages(text: str, *, max_excerpt_chars: int) -> tuple[Passage, ...]:
    """Verbatim passages with exact positions. A passage never runs into the next section."""
    starts = [0]
    for line in text.splitlines(keepends=True):
        starts.append(starts[-1] + len(line))
    found: list[Passage] = []
    for headings, body in _sections(_blocks(text)):
        if not headings and not body:
            continue
        blocks = body or headings
        title = "\n".join(text[h.start : h.end].strip() for h in headings)
        first = (headings or blocks)[0].start
        for start, end in _section_spans(text, blocks, first, max_excerpt_chars):
            raw = text[start:end]
            excerpt = raw.strip()
            if not excerpt:
                continue
            start += len(raw) - len(raw.lstrip())
            end = start + len(excerpt)
            location = ExcerptLocation(
                start_line=bisect_right(starts, start),
                end_line=bisect_right(starts, end - 1),
                start_char=start,
                end_char=end,
            )
            found.append(Passage(location, excerpt, title))
    return tuple(found)


def chunk_document(text: str, *, max_excerpt_chars: int) -> tuple[tuple[ExcerptLocation, str], ...]:
    """Positions and text of :func:`split_passages`."""
    passages = split_passages(text, max_excerpt_chars=max_excerpt_chars)
    return tuple((passage.location, passage.text) for passage in passages)


# What the question asks for

_ASKS_WHY = re.compile(
    r"\b(?:why|reasons?|rationale|motivations?|motivated|purpose|introduced|background|"
    r"history|benefits?|advantages?)\b",
    re.IGNORECASE,
)
_ASKS_FORM = re.compile(
    r"\b(?:syntax|usage|examples?|commands?|format|form|snippet|template|grammar|notation|"
    r"how (?:do|can|should|to)|(?:write|declare|define|configure|invoke) (?:an?|the))\b",
    re.IGNORECASE,
)


def intent_of(question: str) -> Intent:
    if _ASKS_WHY.search(question):
        return "why"
    return "form" if _ASKS_FORM.search(question) else "explain"


# What a passage offers

_STRUCTURE = re.compile(
    r"\b(?:followed|preceded|separated|delimited|enclosed|surrounded|terminated) by\b|"
    r"\b(?:comma|colon|space|semicolon|tab)[- ](?:delimited|separated)\b|"
    r"\b(?:square |curly |angle )?(?:brackets|braces|parentheses)\b|\bequals sign\b|"
    r"\b(?:is|are|can be) (?:written|declared|defined|specified|placed|named) (?:as|in|with|by|"
    r"using|through|after|before)\b|"
    r"\bconsists? of\b|\bcontains? (?:the|one|two|an?)\b|\b(?:takes|of|in) the form\b|"
    r"\bafter the (?:\w+ )?name\b|\bnames? the\b|\bthe following syntax\b",
    re.IGNORECASE,
)
_INSTRUCTION = re.compile(
    r"(?:^|[.!?]\s+|,\s+)(?:run|add|use|write|set|place|put|call|type|enter|specify|declare|"
    r"define|create|pass|insert)\s+\w",
    re.IGNORECASE,
)
_OLD = re.compile(
    r"\b(?:prior to|previously|formerly|originally|used to|before (?:version|this|the)|"
    r"no longer|deprecated|legacy|obsolete|traditional|today|old(?:er)?|earlier|once)\b",
    re.IGNORECASE,
)
_NEW = re.compile(r"\b(?:new|now|instead|current(?:ly)?|modern)\b", re.IGNORECASE)
_ANNOUNCES = re.compile(
    r"\b(?:looks? like|for example|example|as follows|the following|new syntax)\b|:\s*$",
    re.IGNORECASE,
)
_WRONG = re.compile(
    r"(?:#|//|--|;|/\*|<!--).*\b(?:errors?|invalid|illegal|wrong|not allowed|rejected)\b|"
    r"\b(?:error|exception|fatal|warning):",
    re.IGNORECASE,
)
_MOTIVE = re.compile(
    r"\b(?:because|problems?|confus\w+|difficult|hard to|unsafe|slow|need(?:ed)? (?:to|for)|"
    r"in order to|was (?:introduced|created|designed|added)|eliminates?|misused|"
    r"proposes to|consensus)\b",
    re.IGNORECASE,
)
_NOT_ADOPTED = re.compile(r"\b(?:was rejected|not adopted|we (?:considered|explored))\b", re.I)

# Sections that rarely answer "how is it written", unless the question names their topic.
_ASIDE = tuple(
    re.compile(rf"\b(?:{words})\b", re.IGNORECASE)
    for words in (
        r"motivation|rationale|background|histor(?:y|ical)|why|goals|introduction|overview|"
        r"abstract|about",
        r"legacy|old|older|previous(?:ly)?|before|deprecated|traditional|former|earlier|"
        r"compatibility|migrat(?:ion|ing)",
        r"errors?|troubleshooting|mistakes|pitfalls|problems|failures?|invalid|confusion|"
        r"restrictions|limitations",
        r"scopes?|scoping|implementation|internals|interpretation|evaluation|inference",
    )
)
_MOTIVE_SECTION = re.compile(
    r"\b(?:motivation|rationale|background|why|goals|problems?|confusion|purpose)\b", re.I
)


@dataclass(frozen=True)
class Role:
    states: int  # Distinct cues that a sentence describes how the thing is written.
    example: bool  # Shows it: an introduced display, neither outdated nor wrong.
    direct: bool  # The sentence before the display announces it.
    outdated: bool
    wrong: bool


@lru_cache(maxsize=2048)
def role_of(text: str) -> Role:
    """Read from the passage alone, so stored evidence gives the same result later."""
    blocks = _blocks(text)
    prose = [text[b.start : b.end] for b in blocks if b.kind == "prose"]
    shown = introduced = ""
    for before, block in zip(blocks, blocks[1:], strict=False):
        if block.kind == "display" and before.kind == "prose" and not introduced:
            introduced = _SENTENCE_START.split(text[before.start : before.end].strip())[-1]
            shown = text[block.start :]
    said = " ".join(" ".join(prose).split())
    outdated = bool(_OLD.search(introduced or said)) and not _NEW.search(introduced or said)
    wrong = any(_WRONG.search(line) for line in text.splitlines())
    cues = {match.group().lower() for match in _STRUCTURE.finditer(said)}
    return Role(
        states=0 if outdated or wrong else min(3, len(cues) + bool(_INSTRUCTION.search(said))),
        example=bool(shown) and not outdated and not wrong,
        direct=bool(_ANNOUNCES.search(introduced)),
        outdated=outdated,
        wrong=wrong,
    )


def form_score(base: int, text: str, section: str, question: str) -> int:
    """Prefer passages that state or show the form; lower those about something else."""
    role = role_of(text)
    score = base + role.states * 15 + (30 if role.example else 0)
    score += 10 if role.example and role.direct else 0
    aside = any(cue.search(section) and not cue.search(question) for cue in _ASIDE)
    if aside or _NOT_ADOPTED.search(text):
        score //= 2
    if role.outdated and not _ASIDE[1].search(question):
        score //= 2
    if role.wrong and not _ASIDE[2].search(question):
        score //= 2
    return max(1, score)


def why_score(base: int, text: str, section: str) -> int:
    """Prefer passages that give reasons."""
    cues = {match.group().lower() for match in _MOTIVE.finditer(text)}
    score = base + min(3, len(cues)) * 12 + (20 if _MOTIVE_SECTION.search(section) else 0)
    return max(1, score // 2 if role_of(text).wrong else score)


def answer_sets(
    items: Sequence[RetrievedExcerpt], subject_size: int, usable: Callable[[int], bool]
) -> list[list[int]]:
    """Statement-and-example sets, best first. One passage may be both.

    A statement is valued by its score. An example is valued for being on the subject, announced
    and short, because a dense passage about one detail outscores the basic example. On equal
    value the earlier example wins: documents show the basic case first.
    """
    roles = [role_of(item.text) for item in items]
    bonus = [(30 if r.example else 0) + (10 if r.example and r.direct else 0) for r in roles]

    def shows(i: int) -> int:
        on_subject = len(items[i].matched_terms) * 2 >= subject_size
        return bonus[i] + (10 if on_subject else 0) - len(items[i].text) // 150 * 10

    examples = [i for i, role in enumerate(roles) if role.example and usable(i)]
    pairs = [
        (-(items[s].score - bonus[s] + shows(e)), items[e].location.start_char, s, e)
        for s, role in enumerate(roles)
        if role.states and usable(s)
        for e in examples
    ]
    return [list(dict.fromkeys((s, e))) for _, _, s, e in sorted(pairs)]
