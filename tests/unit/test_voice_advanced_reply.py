"""Phase 5 reply splitter: what is spoken, and what never is."""

import re
from time import process_time
from unicodedata import category

import pytest

from ai_assistant.voice.advanced.reply import PIECE, ReplySplitter
from ai_assistant.voice.contracts import MAX_SPEECH, VoiceError


def split(text: str, size: int = 0, limit: int = PIECE) -> list[str]:
    splitter = ReplySplitter(limit)
    size = size or len(text) or 1
    found: list[str] = []
    for at in range(0, len(text), size):
        found += splitter.feed(text[at : at + size])
    return found + splitter.finish()


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Hello there. How are you? Fine!", ["Hello there.", "How are you?", "Fine!"]),
        ("Pi is 3.14 today. Yes.", ["Pi is 3.14 today.", "Yes."]),
        ("Ask Dr. Smith, e.g. today. Bye.", ["Ask Dr. Smith, e.g. today.", "Bye."]),
        ("# Title\n\n- **One** item\n- [x] done\n", ["Title", "One item", "done"]),
        ("1. First\n2. Second\n", ["1. First", "2. Second"]),
        ("- outer\n    - nested item\n", ["outer", "nested item"]),
        ("1. First step.\n\n    Explain it.\n", ["1. First step.", "Explain it."]),
        (
            "- **Option A**\n    A good choice.\n    - It is fast.\n    - It is cheap.\n",
            ["Option A", "A good choice.", "It is fast.", "It is cheap."],
        ),
        ("10. Item\n      - sub item\n", ["10. Item", "sub item"]),
        ("- One. Two.\n    More text.\n", ["One.", "Two.", "More text."]),
        ("See you soon~~~\nBye.", ["See you soon", "Bye."]),
        ("The server runs on localhost today.", ["The server runs on localhost today."]),
        ("We use Node.js/Express here.", ["We use Node.js/Express here."]),
        ("Type ` once. Then ``two`` go.\nBye.", ["Type once. Then two go.", "Bye."]),
        ("---\n***\n\n", []),
        ("", []),
        ("Read [the guide](https://example.com/a_(b)) now.", ["Read the guide) now."]),
        ("Use `git status` first.", ["Use git status first."]),
        ("a < b and c > d.", ["a b and c d."]),
        ("<b>Bold</b> word.", ["Bold word."]),
    ],
)
@pytest.mark.parametrize("size", [0, 1, 3])
def test_spoken_sentences(text: str, expected: list[str], size: int) -> None:
    assert split(text, size) == expected


CODE = [
    "Before. Run ````secret_call. Now. ```` please.\nAfter.",
    "Before. Run ```a ` secret_call. Now. ``` please.\nAfter.",
    "Before. Run ```" + "secret_call. Now " * 80 + "``` please.\nAfter.",
    "Before.\n<pre>```\nsecret_call.\n```\nsecret_call. Now.\n</pre>\nAfter.",
    "Before. <!-- ```\nsecret_call.\n```\nsecret_call. -->\nAfter.",
    "Before.\n```a``` <pre>\nsecret_call. Now.\n</pre>\nAfter.",
    "Before.\n\t\t```\nsecret_call. Now.\n\t\t```\nAfter.",
    "Before.\n- a\n    - Run: ```sh\n      secret_call. Now.\n      ```\nAfter.",
    "Before.\n> Run: ```sh\n> secret_call. Now.\n> ```\nAfter.",
    "Before.\n- > ```\n  > secret_call. Now.\n  > ```\nAfter.",
    "Before.\n1. First. Second.\n\n        secret_call. Now.\nAfter.",
    "Before.\n```python\nsecret_call(1). Next! \n```\nAfter.",
    "Before.\n~~~\nsecret_call. Yes. \n```\nsecret_call\n~~~\nAfter.",
    "Before.\n````\n```\nsecret_call. No. \n```\n````\nAfter.",
    "Before.\n> ```\n> secret_call. Ok. \n> ```\nAfter.",
    "Before.\n\n    secret_call. One. Two.\n\nAfter.",
    "Before.\n\tsecret_call. One. Two.\nAfter.",
    "Before. Run ```secret_call. Now. ``` please.\nAfter.",
    "Before. Run: ```sh\nsecret_call. Now. \n```\nAfter.",
    "Before.\n<pre>\nsecret_call. Now. \n</pre>\nAfter.",
    "Before. <PRE>secret_call. Now. </PRE>\nAfter.",
    "Before.\n- ~~~\n  secret_call. Now. \n  ~~~\nAfter.",
    "Before.\n1. ````\n   ```\n   secret_call. Now. \n   ```\n   ````\nAfter.",
    "Before.\n```md\n> ```\nsecret_call. Now. \n> ```\n```\nAfter.",
    "Before.\n```md\n    ```\nsecret_call. Now. \n    ```\n```\nAfter.",
    "Before.\n\n>     secret_call. Now. \n\nAfter.",
    "Before.\n\n    - secret_call: 1. Now. \n    - secret_call\n\nAfter.",
    "Before.\n\n    1. secret_call. Now. \n\nAfter.",
    "Before. Run: ````\n```\nsecret_call. Now. \n```\n````\nAfter.",
    "Before. Run: ~~~sh\nsecret_call. Now. \n~~~\nAfter.",
    "Before. <!-- secret_call. Now. \nsecret_call --> \nAfter.",
    "Before.\n<script>\nsecret_call. Now. \n</script>\nAfter.",
    'Before. <a title="secret_call. Now. ">\nAfter.',
    "Before.\n<pre>" + "secret_call. " * 20 + "</pre>\nAfter.",
]


@pytest.mark.parametrize("text", CODE)
def test_code_blocks_are_never_spoken_for_any_split(text: str) -> None:
    for size in range(1, len(text) + 1):
        spoken = " ".join(split(text, size))
        assert "secret" not in spoken and "call" not in spoken, size
        assert spoken.startswith("Before.") and spoken.endswith("After."), size


def test_unclosed_code_block_stays_silent_and_is_noticed() -> None:
    splitter = ReplySplitter()
    assert splitter.feed("Hi.\n```\ncode. More. \nstill code.") == ["Hi."]
    assert splitter.finish() == [] and splitter.rest_hidden


def test_named_tag_in_inline_code_does_not_silence_the_rest() -> None:
    assert split("The `<pre>` tag. More text.") == ["The tag.", "More text."]


@pytest.mark.parametrize("size", [0, 7])
@pytest.mark.parametrize(
    "text",
    [
        "a. " * 5000,
        "J. K. " * 2500,
        "( " + "a. " * 5000,
        "\t" * 15000,
        " " * 15000,
        "x" * 15000 + ". ",
        "[" * 15000,
        "<a " * 5000,
        "``` ```` " * 1600,
        "> " * 7000,
        "- " * 7000,
        "a@" * 7000,
        "a." * 7000,
    ],
    ids=lambda text: repr(text[:8]),
)
def test_hostile_text_is_split_quickly(text: str, size: int) -> None:
    began = process_time()
    split(text, size)
    # Far above the need, so that a busy computer does not fail it. Quadratic work takes longer.
    assert process_time() - began < 2


LINKS = [
    "See https://evil.example/path?q=1. Then go.",
    "See [this page. Really](https://evil.example/x) now.",
    "See [this][ref] now.\n[ref]: https://evil.example/x\n",
    "See <https://evil.example/x> now.",
    "See www.evil.example/x now.",
    "See evil.com now. Or evil.example/path now.",
    "Write to someone@evil.example now.",
    "See ![picture](https://evil.example/x.png) now.",
    "See ht\u200btps://evil.example now.",
    "See javascript:evil(1) or mailto:evil@example.org now.",
    "See ftp://evil.example:21/x now.",
    "See localhost:8000/evil or 192.168.1.1/evil now.",
    "See .evil.com/x or x@someone@evil.example now.",
    "See evil.ai or evil.de now.",
    "See evil.\u0440\u0444/x now.",
]


@pytest.mark.parametrize("text", LINKS)
def test_links_are_never_spoken_for_any_split(text: str) -> None:
    for size in range(1, len(text) + 1):
        spoken = " ".join(split(text, size))
        assert "evil" not in spoken and "://" not in spoken, size
        assert spoken.startswith(("See", "Write")), size


def test_control_and_hidden_characters_are_removed() -> None:
    spoken = split("Hel\x00lo\x07 \u202eworld\u2066.\x1b Red.\u2028Next.")
    assert spoken == ["Hello world.", "Red.", "Next."]
    assert not any(category(char).startswith("C") for char in "".join(spoken))


@pytest.mark.parametrize("limit", [20, PIECE, MAX_SPEECH])
def test_long_text_is_cut_at_words_within_the_limit(limit: int) -> None:
    text = "word " * 2000
    spoken = split(text, 7, limit)
    assert all(0 < len(piece) <= limit for piece in spoken)
    assert " ".join(spoken).split() == text.split()


def test_text_without_spaces_and_endless_lines_stay_bounded() -> None:
    splitter = ReplySplitter()
    for _ in range(500):
        assert all(len(piece) <= PIECE for piece in splitter.feed("x" * 100))
        assert len(splitter._line) <= 5 * PIECE
    assert splitter.feed(" Now words. Again. ")[-1] == "Again."
    splitter.finish()
    for _ in range(500):
        splitter.feed("```" if _ == 0 else "code. more. " * 10)
        assert len(splitter._line) <= 2000
    assert splitter.finish() == []


def test_open_bracket_does_not_stop_speech_for_ever() -> None:
    spoken = split("Look ( " + "many words here. " * 200, 5)
    assert len(spoken) > 5 and all(len(piece) <= PIECE for piece in spoken)


@pytest.mark.parametrize("limit", [0, 19, MAX_SPEECH + 1])
def test_limit_is_bounded(limit: int) -> None:
    with pytest.raises(VoiceError):
        ReplySplitter(limit)


def test_result_is_plain_speech_text() -> None:
    spoken = split("**A** | _b_ | `c` <speak> [d] > e. ")
    assert spoken and not re.search(r"[<>*`|\[\]]", " ".join(spoken))
