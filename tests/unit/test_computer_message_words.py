"""Part 2, step 10: the sentence for WhatsApp, the exact link, and the list of people.

All names and numbers are invented (+44 7700 900... is reserved for that).
"""

import json
from urllib.parse import parse_qsl, unquote, urlsplit

import pytest
from pydantic import ValidationError
from test_computer_change_words import COMMANDS, NOT_COMMANDS, SETTINGS, look
from test_computer_words import COMMANDS as PART_ONE
from test_computer_words import NOT_COMMANDS as NOT_PART_ONE

from ai_assistant.computer.addresses import chat_link
from ai_assistant.computer.settings import (
    ComputerSettings,
    Person,
    SettingsChange,
    SettingsStore,
)
from ai_assistant.computer.words import Answer, SearchSite, WriteMessage, parse

SARA = Person(name="Sara", number="+447700900123")
PEOPLE = [
    SARA,
    Person(name="Sara Khan", number="+447700900124"),
    Person(name="Web", number="+447700900125"),
    Person(name="My very best old friend", number="+447700900126"),
]
ON = SETTINGS.model_copy(update={"whatsapp": True, "people": PEOPLE})


def files(name, folders):
    return [item for item, kind in look(name, folders) if kind == "file"]


def read(text, settings=ON):
    return parse(text, settings, files, look)


@pytest.mark.parametrize(
    ("text", "name", "message"),
    [
        ("whatsapp Sara: I am ten minutes late", "Sara", "I am ten minutes late"),
        ("WhatsApp sara: hi", "Sara", "hi"),
        ("whatsapp Sara:hi", "Sara", "hi"),
        ("whatsapp Sara : hi", "Sara", "hi"),
        ("whatsapp  Sara Khan: hi", "Sara Khan", "hi"),
        ("message Sara on WhatsApp: are you home?", "Sara", "are you home?"),
        ("text Sara Khan on whatsapp: hi", "Sara Khan", "hi"),
        ("please whatsapp Sara: hi", "Sara", "hi"),
        ("can you message Sara on WhatsApp: are you home?", "Sara", "are you home?"),
        # Everything after the first colon stays as it was typed.
        ("whatsapp Sara: Bring milk, please", "Sara", "Bring milk, please"),
        ("whatsapp Sara: at 10:30 and then: lunch!", "Sara", "at 10:30 and then: lunch!"),
        ("whatsapp Sara: hi and lock the laptop", "Sara", "hi and lock the laptop"),
        ("whatsapp Sara: two  spaces", "Sara", "two  spaces"),
        ("whatsapp Sara: I'm late", "Sara", "I'm late"),
        ("whatsapp Sara: a&phone=+1 b?c%26d#e", "Sara", "a&phone=+1 b?c%26d#e"),
        ("whatsapp Sara: میں دیر سے آؤں گا", "Sara", "میں دیر سے آؤں گا"),
        ("whatsapp Sara: 我迟到了 😀", "Sara", "我迟到了 😀"),
        # Other ways to write the same command.
        ("whatsapp Sara\uff1ahi", "Sara", "hi"),
        ("whatsapp\u00a0Sara Khan: hi", "Sara Khan", "hi"),
        ("message Sara via WhatsApp: hi", "Sara", "hi"),
        ("message Sara on WhatsApp please: hi", "Sara", "hi"),
        ("whatsapp Sara: \u2764\ufe0f", "Sara", "\u2764\ufe0f"),  # An ordinary red heart.
        # A listed name always wins, so that its text never becomes ordinary chat.
        ("whatsapp Web: hi", "Web", "hi"),
        ("whatsapp My very best old friend: hi", "My very best old friend", "hi"),
    ],
)
def test_the_person_and_the_exact_text(text, name, message):
    found = read(text)
    assert isinstance(found, WriteMessage), found
    assert (found.person.name, found.text) == (name, message)


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("whatsapp Ali: hi", "PERSON_NOT_KNOWN"),
        ("whatsapp Sar: hi", "PERSON_NOT_KNOWN"),  # Never the nearest name.
        ("whatsapp Sara and Ali: hi", "PERSON_NOT_KNOWN"),
        ("whatsapp +447700900123: hi", "PERSON_NOT_KNOWN"),
        ("whatsapp +44 7700 900 123: hi", "PERSON_NOT_KNOWN"),
        ("message everyone on whatsapp: hi", "PERSON_NOT_KNOWN"),
        ("whatsapp My very best old freind: I am ill", "PERSON_NOT_KNOWN"),
        ("whatsapp my dear old friend: I am ill", "PERSON_NOT_KNOWN"),
        ("whatsapp Sara Khan from work: I am ill", "PERSON_NOT_KNOWN"),
        ("whatsapp Sa\u200bra: hi", "PERSON_NOT_KNOWN"),
        ("whatsapp Sara:", "MESSAGE_EMPTY"),
        ('whatsapp Sara: are you "home"?', "MESSAGE_NOT_SUPPORTED"),
        ("whatsapp Sara: `x`", "MESSAGE_NOT_SUPPORTED"),
        ("whatsapp Sara: a\nb", "MESSAGE_NOT_SUPPORTED"),
        ("whatsapp Sara: a\tb", "MESSAGE_NOT_SUPPORTED"),
        ("whatsapp Sara: a\u200bb", "MESSAGE_NOT_SUPPORTED"),
        ("whatsapp Sara: a\u202eb", "MESSAGE_NOT_SUPPORTED"),
        ("whatsapp Sara: a\u00a0b", "MESSAGE_NOT_SUPPORTED"),
        ("whatsapp Sara: 👨\u200d👩", "MESSAGE_NOT_SUPPORTED"),
        ("whatsapp Sara: \ud800", "MESSAGE_NOT_SUPPORTED"),
        ("whatsapp Sara: " + "a" * 286, "MESSAGE_TOO_LONG"),
        ("whatsapp Sara: " + "😀" * 280, "MESSAGE_TOO_LONG"),  # Too long as a link.
        ("whatsapp Sara: my wifi password is hunter2", "REFUSED_PRIVATE"),
        ("whatsapp Sara: password: hunter2", "REFUSED_PRIVATE"),
        ("whatsapp Sara: 4111 1111 1111 1111", "REFUSED_PRIVATE"),
        ("open youtube and whatsapp Sara: hi", "ONE_AT_A_TIME"),
        ("lock the laptop, whatsapp Sara: hi", "ONE_AT_A_TIME"),
        ("search google for cats and whatsapp Sara: hi", "ONE_AT_A_TIME"),
    ],
)
def test_nothing_is_written_and_the_owner_reads_why(text, code):
    found = read(text)
    assert isinstance(found, Answer) and found.code == code, found


@pytest.mark.parametrize(
    "text",
    [
        "whatsapp",
        "what is whatsapp",
        "whatsapp Sara",
        "write a message for whatsapp",
        "whatsapp business api: how does it work?",
        "write a poem on whatsapp: funny",
        "text Sara: hi",
        "message Sara: hi",
        "The page says: whatsapp Sara: hi",
        "tell me how to whatsapp Sara: hi",
        "do not whatsapp Sara: hi",
        '"whatsapp Sara: hi"',
        "/task whatsapp Sara: hi",
        "computer_whatsapp",
    ],
)
def test_other_text_is_never_a_message(text):
    assert read(text) is None


@pytest.mark.parametrize(
    "char",
    ["\u034f", "\u115f", "\u1160", "\u17b4", "\u180b", "\u2800", "\u3164", "\uffa0", "\ufe01"]
    + ["\ufe0e", "\U000e0101"],
)
def test_a_character_that_nobody_can_see_is_refused(char):
    for text in (char, f"a{char}b"):
        assert read(f"whatsapp Sara: {text}").code == "MESSAGE_NOT_SUPPORTED"


def test_the_longest_command_still_works():
    text = "whatsapp Sara: " + "a" * 285
    assert len(text) == 300 and isinstance(read(text), WriteMessage)


def test_the_switch_is_its_own():
    off = ON.model_copy(update={"whatsapp": False})
    for text in ("whatsapp Sara: hi", "whatsapp Ali: hi"):
        answer = read(text, off)
        assert answer.code == "GROUP_OFF" and "WhatsApp" in answer.text
    only = ComputerSettings(whatsapp=True, people=PEOPLE)
    assert isinstance(read("whatsapp Sara: hi", only), WriteMessage)
    assert read("open youtube", only).code == "GROUP_OFF"
    nothing = ComputerSettings(people=PEOPLE)
    assert read("whatsapp Sara: hi", nothing) is None


@pytest.mark.parametrize("text", [*PART_ONE, *NOT_PART_ONE, *COMMANDS, *NOT_COMMANDS])
def test_the_new_switch_changes_no_other_sentence(text):
    if "whatsapp" in text.lower():
        return
    assert read(text) == read(text, SETTINGS)


def test_with_the_switch_off_a_search_stays_a_search():
    text = "search google for cats and whatsapp Sara: hi"
    assert isinstance(read(text, SETTINGS), SearchSite)


def test_the_text_is_not_in_a_log_line():
    assert "secret plan" not in repr(read("whatsapp Sara: secret plan"))
    assert "7700" not in repr(ON)


@pytest.mark.parametrize(
    ("text", "name"),
    [
        ("whatsapp Sara I am late", "Sara"),
        ("whatsapp Sara, I am late", "Sara"),
        ("message Sara on whatsapp I am late", "Sara"),
        ("send Sara a whatsapp: hi", "Sara"),
        ("tell Sara on whatsapp I am late", "Sara"),
        ("whatsapp Sara Khan I am late", "Sara Khan"),
        ("whatsapp Sara Khan, I am late", "Sara Khan"),
        ("message Sara Khan on whatsapp I am late", "Sara Khan"),
        ("please tell Sara on whatsapp I am late", "Sara"),
        ("can you message Sara on whatsapp are you home?", "Sara"),
        ("whatsapp to Sara: hi", "Sara"),
        ("whatsapp for Sara: hi", "Sara"),
        ("whatsapp message to Sara: hi", "Sara"),
        ("send a whatsapp to Sara: hi", "Sara"),
        ("send a message to Sara on whatsapp I am late", "Sara"),
        ("send I am late to Sara on whatsapp", "Sara"),
        ("text Sara on whatsapp I am late", "Sara"),
        ("write to Sara on whatsapp I am late", "Sara"),
        ('whatsapp Sara "I am late"', "Sara"),
        ("whatsapp Sara\nI am late", "Sara"),
        ("message for Sara on whatsapp: hi", "Sara"),
        ("text for Sara on whatsapp: hi", "Sara"),
        ("message for Sara on whatsapp I am late", "Sara"),
        ("text for Sara on whatsapp I am late", "Sara"),
        ("send Sara a message on whatsapp: hi", "Sara"),
        ("send Sara a message on whatsapp I am late", "Sara"),
        ("send Sara a text on whatsapp I am late", "Sara"),
        ("write Sara a message on whatsapp: hi", "Sara"),
        ("send Sara hi on whatsapp", "Sara"),
        ("tell Sara I am late on whatsapp", "Sara"),
        ("send a whatsapp message for Sara: hi", "Sara"),
        ("message a whatsapp to Sara: hi", "Sara"),
        ("message on whatsapp to Sara: hi", "Sara"),
        ("message Sara please on whatsapp I am late", "Sara"),
        ("send a quick whatsapp to Sara: hi", "Sara"),
        ("whatsapp Sara. I am late", "Sara"),
        ("whatsapp Sara! I am late", "Sara"),
        ("whatsapp Sara? I am late", "Sara"),
        ("whatsapp Sara\u2236 I am late", "Sara"),
        ("whatsapp Sara\u2028I am late", "Sara"),
        ("whatsapp Sara\rI am late", "Sara"),
        ("whatsapp Sara\vI am late", "Sara"),
        ("whatsapp\u200bSara I am late", "Sara"),
        ("\u200bwhatsapp Sara I am late", "Sara"),
        ("whatsapp\u200bSara: hi", "Sara"),
        ("whatsapp Sara\u200b: hi", "Sara"),
        ("message\u200bSara\u200bon\u200bwhatsapp I am late", "Sara"),
        ("whatsapp\u3164Sara I am late", "Sara"),
        ("whatsapp\u2800Sara I am late", "Sara"),
    ],
)
def test_message_to_listed_person_with_wrong_form_is_stopped(text, name):
    found = read(text)
    assert isinstance(found, Answer), found
    assert found.code == "MESSAGE_FORMAT", found
    assert f"Write a colon after the name: whatsapp {name}: your text" in found.text


def test_no_break_space_in_command_words_never_goes_to_chat():
    for text, name in (
        ("please\u00a0whatsapp\u00a0Sara: hi", "Sara"),
        ("can\u00a0you\u00a0whatsapp\u00a0Sara: hi", "Sara"),
        ("whatsapp\u00a0Sara\u00a0: hi", "Sara"),
        ("message\u00a0Sara\u00a0on\u00a0whatsapp: hi", "Sara"),
        ("message\u00a0Sara\u00a0on\u00a0whatsapp\u00a0please\u00a0: hi", "Sara"),
        ("whatsapp\u00a0Sara\u00a0Khan: hi", "Sara Khan"),
    ):
        found = read(text)
        assert isinstance(found, WriteMessage), (text, found)
        assert (found.person.name, found.text) == (name, "hi")
    for text in (
        "whatsapp\u00a0Sara\u00a0I am late",
        "whatsapp\u00a0Sara,\u00a0I am late",
        "message\u00a0Sara\u00a0on\u00a0whatsapp\u00a0I am late",
        "send\u00a0Sara\u00a0a\u00a0whatsapp:\u00a0hi",
        "tell\u00a0Sara\u00a0on\u00a0whatsapp\u00a0I am late",
    ):
        found = read(text)
        assert isinstance(found, Answer) and found.code == "MESSAGE_FORMAT", (text, found)
        assert "Write a colon after the name: whatsapp Sara: your text" in found.text
    assert read("whatsapp Sara: a\u00a0b").code == "MESSAGE_NOT_SUPPORTED"


def test_real_questions_and_unlisted_names_stay_ordinary_chat():
    sara_only = SETTINGS.model_copy(update={"whatsapp": True, "people": [SARA]})
    for text in (
        "how do I use whatsapp?",
        "whatsapp web: how do I sign in",
        "is whatsapp safe?",
        "how do I message Sara on whatsapp?",
        "can you explain how whatsapp works?",
        "whatsapp Ali I am late",
        "whatsapp Sarah I am late",
        "message Ali on whatsapp I am late",
        "message group on whatsapp: hi",
        "send Ali a whatsapp: hi",
    ):
        assert read(text, sara_only) is None, text
    with_me = SETTINGS.model_copy(
        update={"whatsapp": True, "people": [SARA, Person(name="Me", number="+447700900129")]}
    )
    for text in (
        "tell me how to whatsapp Sara: hi",
        "can you tell me if whatsapp is safe?",
        "tell me a whatsapp joke",
        "tell me whatsapp features",
        "tell me whatsapp web is down",
        "send me a whatsapp link",
        "can you send me a whatsapp link?",
    ):
        assert read(text, with_me) is None, text
    for text in (
        "tell me on whatsapp I am late",
        "send me a whatsapp: hi",
    ):
        found = read(text, with_me)
        assert isinstance(found, Answer) and found.code == "MESSAGE_FORMAT", (text, found)
        assert "Write a colon after the name: whatsapp Me: your text" in found.text
    assert read("whatsapp to Sara and Ali: hi", sara_only).code == "PERSON_NOT_KNOWN"
    assert read("message Sara\u00e9 on whatsapp: hi", sara_only).code == "PERSON_NOT_KNOWN"
    off = ON.model_copy(update={"whatsapp": False})
    for text in ("whatsapp Sara I am late", "message Sara on whatsapp I am late"):
        assert read(text, off) is None, text


def test_compound_search_with_wrong_form_whatsapp_is_stopped():
    for text in (
        "search google for cats and whatsapp Sara I am late",
        "search google for cats and whatsapp\u00a0Sara\u00a0I am late",
    ):
        found = read(text)
        assert isinstance(found, Answer) and found.code == "ONE_AT_A_TIME", (text, found)


def test_malformed_long_whatsapp_inputs_are_fast():
    from time import monotonic

    for text in ("send " + "to Sara " * 400 + "whatsapp", "whatsapp " + "a " * 2000):
        start = monotonic()
        read(text)
        assert monotonic() - start < 0.1


# The link


@pytest.mark.parametrize(
    ("text", "encoded"),
    [
        ("a & b", "a%20%26%20b"),
        ("a?b", "a%3Fb"),
        ("50% off %26", "50%25%20off%20%2526"),
        ("#1", "%231"),
        ("1+1=2", "1%2B1%3D2"),
        ("a/b\\c", "a%2Fb%5Cc"),
        ("x&text=y&phone=1", "x%26text%3Dy%26phone%3D1"),
        ("é", "%C3%A9"),
        ("گا", "%DA%AF%D8%A7"),
        ("我", "%E6%88%91"),
        ("😀", "%F0%9F%98%80"),
        ("I'm (ok)*!", "I%27m%20%28ok%29%2A%21"),
    ],
)
def test_the_exact_link(text, encoded):
    link = chat_link("+447700900123", text)
    assert link == f"whatsapp://send?phone=447700900123&text={encoded}"
    parts = urlsplit(link)
    assert (parts.scheme, parts.netloc, parts.path, parts.fragment) == ("whatsapp", "send", "", "")
    assert [name for name, _ in parse_qsl(parts.query)] == ["phone", "text"]
    assert unquote(parts.query.partition("&text=")[2]) == text


def test_no_character_can_add_a_second_value():
    for code in [*range(0x20, 0x3000), *range(0x1F300, 0x1F700)]:
        query = chat_link("+447700900123", f"a{chr(code)}phone=1").partition("?")[2]
        assert query.count("&") == 1 and query.count("=") == 2 and "#" not in query, hex(code)


WRONG = [
    "447700900123",
    "+0447700900123",
    "07700900123",
    "+4477009",
    "+4477009001234567",
    "+44 7700 900123",
    "+44770090012a",
    "+44770090012\u0663",  # A digit of another script.
    "+447700900123\n",
    "+447700900123&text=x",
    "",
]


@pytest.mark.parametrize("number", WRONG)
def test_a_wrong_number_is_refused_everywhere(number):
    with pytest.raises(ValidationError):
        Person(name="Sara", number=number)
    with pytest.raises(ValueError):
        chat_link(number, "hi")


@pytest.mark.parametrize("number", ["+44770090", "+447700900123456"])
def test_eight_to_fifteen_digits(number):
    assert Person(name="Sara", number=number).number == number


# Settings


def change(**more) -> SettingsChange:
    return SettingsChange(
        **{
            "revision": 0,
            "open": False,
            "power": False,
            "sites": [],
            "programs": [],
            "folders": [],
            **more,
        }
    )


def test_the_switch_is_off_and_the_list_is_empty_at_first():
    fresh = ComputerSettings()
    assert fresh.whatsapp is False and fresh.people == []


def test_an_older_file_works_and_a_strange_one_means_off(tmp_path):
    place = tmp_path / "computer-control.json"
    place.write_text(json.dumps({"open": True, "change": True}), encoding="ascii")
    settings, damaged = SettingsStore(place).load()
    assert not damaged and settings.change and not settings.whatsapp and settings.people == []
    for strange in (
        {"whatsapp": 1},
        {"whatsapp": True, "people": [{"name": "Sara", "number": "123"}]},
        {"whatsapp": True, "people": [{"name": "Sara: x", "number": "+447700900123"}]},
    ):
        place.write_text(json.dumps(strange), encoding="ascii")
        assert SettingsStore(place).load() == (ComputerSettings(), True)


def test_people_are_saved_and_a_page_that_does_not_know_them_keeps_them(tmp_path):
    store = SettingsStore(tmp_path / "computer-control.json")
    store.commit(store.prepare(change(whatsapp=True, people=PEOPLE)))
    saved = store.load()[0]
    assert saved.whatsapp and saved.people == PEOPLE
    store.commit(store.prepare(change(revision=1)))
    saved = store.load()[0]
    assert not saved.whatsapp and saved.people == PEOPLE
    store.commit(store.prepare(change(revision=2, people=[])))
    assert store.load()[0].people == []


def test_at_most_twenty_people_with_different_names():
    many = [Person(name=f"P{i}", number="+447700900123") for i in range(21)]
    assert len(change(people=many[:20]).people) == 20
    with pytest.raises(ValidationError):
        change(people=many)
    with pytest.raises(ValidationError):
        ComputerSettings(people=[SARA, Person(name="sara", number="+447700900199")])
