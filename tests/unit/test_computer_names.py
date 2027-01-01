"""Polite forms, search addresses from Settings, short names, and folders that are too wide."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError
from test_computer_words import COMMANDS, FILES, SETTINGS, folder, short

from ai_assistant.computer import files
from ai_assistant.computer.addresses import search_address
from ai_assistant.computer.files import Files
from ai_assistant.computer.settings import ComputerSettings, Program, SettingsStore, Site
from ai_assistant.computer.words import parse
from ai_assistant.tools.registry import Denied

WIKI = "https://en.wikipedia.org/w/index.php?search={text}&go=1"


def find(name, folders):
    return [item for item in folders if name.casefold() in FILES[item.name]]


LISTS = ComputerSettings(
    open=True,
    power=True,
    sites=[
        Site(name="YouTube", url="https://www.youtube.com/", short=["yt", "tube"]),
        Site(name="Google", url="https://www.google.com/"),
        Site(name="Wikipedia", url="https://en.wikipedia.org/", search=WIKI, short=["wiki"]),
        Site(name="GitHub", url="https://github.com/", short=["gh"]),
    ],
    programs=[
        Program(name="Notepad", path="C:\\Apps\\n.exe", sha256="a" * 64, short=["np", "gh"]),
    ],
    folders=[folder("Documents")],
)


def said(text, settings=LISTS):
    return short(parse(text, settings, find))


# Polite forms


@pytest.mark.parametrize(
    "polite",
    [
        "can you {}",
        "Can you {}?",
        "could you {}",
        "would you {}?",
        "can you please {}?",
        "please can you {}",
        "hey {}",
        "hey, {}",
        "Hey can you {} please",
        "hey, could you please {}, please?",
        "please {}?",
        "can you {} please",
        "can you {} please?",
    ],
)
@pytest.mark.parametrize(
    "plain",
    [
        "open YouTube",
        "opne youtube",
        "lock the laptop",
        "put the laptop to sleep",
        "open report.pdf",
        "search google for cats",
        "open docs.python.org",
        "unlock the laptop",
        "open youtube and lock the laptop",
        "open youtube and google",
    ],
)
def test_a_polite_command_equals_the_plain_one(polite, plain):
    expected = parse(plain, LISTS, find)
    assert expected is not None
    assert parse(polite.format(plain), LISTS, find) == expected


@pytest.mark.parametrize(
    "text",
    [
        "can you open a bank account online?",
        "can you open bank accounts?",
        "can you open bank accounts online",
        "could you open an account for me?",
        "can you open pdf files?",
        "can you open .docx files?",
        "how do I open YouTube?",
        "open youtube?",
        "lock the laptop?",
        "can I open YouTube?",
        "can you tell me how to open YouTube?",
        "can you explain lock the laptop",
        "why can you not open YouTube?",
        "can you not open YouTube",
        "you can open YouTube",
        "can you",
        "can you?",
        "please",
        "hey",
        "hey?",
        "would you lock the laptop before leaving?",
        "can you open youtube? I have a question about it",
        "hey team, open youtube",
        "can you can you open youtube",
        'can you "open youtube"?',
        "can you\nopen youtube",
        "should you open youtube?",
        "can you search my notes?",
        "can you search google for me?",
        "can you search google for this?",
        "can you search Google for flights and tell me which is cheapest?",
        "can you search Google for the latest news and summarize it?",
        "would you search Google for medical advice or ask a doctor?",
        "can you search GitHub for good python libraries?",
        "please open bank accounts?",
    ],
)
def test_a_real_question_stays_ordinary_chat(text):
    assert said(text) == "-"


def test_please_at_the_end_of_a_polite_search_is_not_searched():
    for polite in ("please", "hey", "can you"):
        assert said(f"{polite} search google for cats please") == "search Google: cats"
    assert said("can you search youtube for rock and roll?") == "search YouTube: rock and roll"
    assert said("search youtube for please please me") == "search YouTube: please please me"


# Search addresses


def test_a_search_uses_the_address_of_the_owner():
    result = parse("search wikipedia for a&b #1/../{text}", LISTS, find)
    assert result.url == (
        "https://en.wikipedia.org/w/index.php?search=a%26b%20%231%2F..%2F%7Btext%7D&go=1"
    )
    assert said("search for black holes on Wikipedia") == "search Wikipedia: black holes"
    assert said("search black holes on wiki") == "search Wikipedia: black holes"
    assert said("search github for cats") == "NO_SEARCH_ADDRESS"
    assert said("search google for projects on github") == "search Google: projects on github"
    assert said("search wiki for cats on google") == "WHICH_SITE"


@pytest.mark.parametrize(
    "search",
    [
        "https://a.org/?q=",  # No place.
        "https://a.org/?q={text}&r={text}",
        "https://a.org/?q={text}{",
        "https://a.org/?q={other}",
        "https://b.org/?q={text}",
        "https://www.a.org/?q={text}",
        "https://a.org.evil.com/?q={text}",
        "https://a.org{text}",
        "https://{text}.a.org/",
        "https://{text}/",
        "https://a.org@evil.com/?q={text}",
        "https://{text}@a.org/",
        "https://a.org:8443/?q={text}",
        "http://a.org/?q={text}",
        "https://a.org/%{text}",
        "https://a.org/%4{text}",
        "https://a.org/a/../{text}",
        "https://a.org/?token=abc&q={text}",
        "https://a.org/ ?q={text}",
        "javascript:{text}",
        "",
    ],
)
def test_an_unsafe_search_address_is_refused(search):
    with pytest.raises(ValidationError):
        Site(name="A", url="https://a.org/", search=search)


def test_a_search_text_cannot_leave_its_place_in_a_path():
    assert search_address("https://a.org/s/{text}/x", "a/b") == "https://a.org/s/a%2Fb/x"
    for text in (".", ".."):
        with pytest.raises(ValueError):
            search_address("https://a.org/s/{text}/x", text)
    with pytest.raises(ValueError):
        search_address("https://a.org/s/.{text}/x", ".")


def test_the_defaults_are_youtube_and_google():
    assert {site.name for site in ComputerSettings().sites if site.search} == {"YouTube", "Google"}
    assert Site(name="YouTube", url="https://www.youtube.com/", search=None).search is None


def test_the_usual_search_needs_a_host_that_has_it():
    for host in ("www.youtube.com", "youtube.com", "m.youtube.com"):
        site = Site(name="youtube", url=f"https://{host}/")
        assert site.search == f"https://{host}/results?search_query={{text}}"
    assert Site(name="Google", url="https://www.google.com.pk/").search is not None
    for host in ("youtu.be", "music.youtube.com", "a.org"):
        assert Site(name="YouTube", url=f"https://{host}/").search is None


def test_the_question_which_site_names_only_listed_sites():
    only = LISTS.model_copy(update={"sites": LISTS.sites[2:]})
    answer = parse("search wiki for cats on google", only, find)
    assert answer.code == "WHICH_SITE" and "Google" not in answer.text
    assert said("search google for cats on youtube", only) == "SITE_NOT_LISTED"


# Short names


def test_short_names_open_and_search():
    assert said("open yt") == said("open YouTube") == "site YouTube"
    assert said("can you open TUBE please?") == "site YouTube"
    assert said("search yt for lofi") == "search YouTube: lofi"
    assert said("start np") == "program Notepad"
    assert said("open website yt") == "site YouTube"


def test_two_matches_still_ask_and_the_answers_work():
    answer = parse("open gh", LISTS, find)
    assert answer.code == "WHICH_ONE"
    assert '"open website GitHub"' in answer.text and '"open program Notepad"' in answer.text
    assert said("open website gh") == "site GitHub"
    assert said("open program gh") == "program Notepad"


@pytest.mark.parametrize(
    "shorts",
    [
        ["a", "b", "c", "d", "e", "f"],
        ["YT"],
        ["one", "ONE"],
        ["Other"],
        ["taken"],
        ["a, lock the laptop"],
        [""],
        ["x" * 41],
    ],
)
def test_a_short_name_that_is_not_allowed(shorts):
    with pytest.raises(ValidationError):
        ComputerSettings(
            sites=[
                Site(name="YT", url="https://www.youtube.com/", short=shorts),
                Site(name="Other", url="https://a.org/", short=["Taken"]),
            ]
        )


# An older file


def test_an_older_file_keeps_working(tmp_path):
    place = tmp_path / "s.json"
    old = SETTINGS.model_dump(mode="json")
    for entry in old["sites"] + old["programs"]:
        entry.pop("short", None)
        entry.pop("search", None)
    place.write_text(json.dumps(old), encoding="ascii")
    settings, damaged = SettingsStore(place).load()
    assert not damaged and settings.open and settings.power
    for text, expected in COMMANDS.items():
        assert said(text, settings) == expected


def test_a_bad_search_address_in_the_file_means_off(tmp_path):
    place = tmp_path / "s.json"
    good = LISTS.model_dump(mode="json")
    place.write_text(json.dumps(good), encoding="ascii")
    assert SettingsStore(place).load() == (LISTS, False)
    good["sites"][2]["search"] = "https://evil.com/?q={text}"
    place.write_text(json.dumps(good), encoding="ascii")
    assert SettingsStore(place).load() == (ComputerSettings(), True)


# Folders


@pytest.fixture
def profile(tmp_path, monkeypatch):
    monkeypatch.setattr(files, "_NO_FOLDER", files._NO_FOLDER - {"appdata"})
    home = tmp_path / "Users" / "Me"
    for name in ("Documents/Invoices", "Desktop/Work", "Downloads/Music", "Projects"):
        (home / name).mkdir(parents=True)
    moved = tmp_path / "Moved" / "Papers"
    (moved / "Tax").mkdir(parents=True)
    wide = (home, home / "Documents", home / "Desktop", home / "Downloads", moved)
    monkeypatch.setattr(files, "_own_places", lambda: wide)
    return tmp_path


@pytest.mark.parametrize(
    "path",
    [
        "Users",
        "Users/Me",
        "users/ME",
        "Users/Me/Documents",
        "Users/Me/Desktop",
        "Users/Me/Downloads",
        "Moved",
        "Moved/Papers",
    ],
)
def test_a_folder_that_is_too_wide_is_refused(profile, path):
    with pytest.raises(Denied, match="FOLDER_TOO_WIDE"):
        Files().folder(str(profile / Path(path)))


@pytest.mark.parametrize(
    "path",
    [
        "Users/Me/Documents/Invoices",
        "Users/Me/Desktop/Work",
        "Users/Me/Downloads/Music",
        "Users/Me/Projects",
        "Moved/Papers/Tax",
    ],
)
def test_a_single_folder_is_allowed(profile, path):
    place = profile / Path(path)
    (place / "a.pdf").write_bytes(b"x")
    exact, identity = Files().folder(str(place))
    with Files().file(exact, identity, "a.pdf") as (found, _):
        assert found == exact / "a.pdf"


def test_a_wide_folder_from_an_older_file_is_not_used(profile):
    place = profile / "Users" / "Me" / "Documents"
    (place / "a.pdf").write_bytes(b"x")
    identity = Files()._guard.inspect_root_for_enrollment(place)
    with pytest.raises(Denied, match="FOLDER_TOO_WIDE"):
        with Files().file(place, identity, "a.pdf"):
            pass


def test_windows_names_the_real_places():
    places = files._own_places()
    home = Path.home()
    assert home in places and len(places) >= 4
    for place in (home, home.parent, *places):
        assert files.too_wide(place)
    assert not files.too_wide(home / "Documents" / "Invoices")


def test_without_an_answer_from_windows_no_folder_is_allowed(monkeypatch, tmp_path):
    def broken():
        raise Denied("FOLDER_FORBIDDEN")

    monkeypatch.setattr(files, "_NO_FOLDER", files._NO_FOLDER - {"appdata"})
    monkeypatch.setattr(files, "_own_places", broken)
    with pytest.raises(Denied):
        Files().folder(str(tmp_path))
