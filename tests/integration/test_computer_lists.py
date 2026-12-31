"""Search addresses, short names and folders through the real routes. Windows is simulated."""

import json

import pytest
from computer_fixture import SITES, studio

from ai_assistant.computer import files
from ai_assistant.computer.windows import Job

WIKI = {
    "name": "Wikipedia",
    "url": "https://en.wikipedia.org/",
    "search": "https://en.wikipedia.org/w/index.php?search={text}",
    "short": ["wiki"],
}


@pytest.fixture
def desk(tmp_path, monkeypatch):
    with studio(tmp_path, monkeypatch) as made:
        yield made


def test_a_polite_command_runs_once(desk):
    assert desk.finish("can you open YouTube please")["state"] == "done"
    assert desk.windows.jobs == [Job("url", "https://www.youtube.com/")]
    assert desk.ask("how do I open YouTube?")["state"] == "not_a_command"
    assert desk.ask("can you open a bank account online?")["state"] == "not_a_command"


def test_polite_words_do_not_skip_an_approval(desk):
    begun = desk.ask("could you open docs.python.org please?")
    desk.until(begun["task_id"], "approval")
    assert desk.windows.jobs == []
    desk.decide("reject")
    desk.until(begun["task_id"], "failed")
    assert desk.windows.jobs == []


def test_a_search_with_the_address_of_the_owner(desk):
    saved = desk.settings(sites=[*SITES, WIKI])
    assert saved["sites"][2] == WIKI
    assert saved["sites"][0]["search"] == "https://www.youtube.com/results?search_query={text}"
    seen = desk.finish("search wiki for a b&c")
    assert seen["text"] == "Windows accepted it: search Wikipedia for a b&c."
    assert desk.windows.jobs == [
        Job("url", "https://en.wikipedia.org/w/index.php?search=a%20b%26c")
    ]
    bad = {**WIKI, "search": "https://evil.com/?q={text}"}
    assert desk.settings(422, sites=[bad])["error"]["code"] == "INVALID_INPUT"


def test_short_names_are_saved_and_unique(desk):
    painter = {"name": "Painter", "path": str(desk.home / "apps" / "painter.exe")}
    saved = desk.settings(programs=[{**painter, "short": ["pp"]}])
    assert saved["programs"] == [{**painter, "short": ["pp"]}]
    assert desk.finish("open pp")["text"] == "Windows started Painter."
    twice = [{**SITES[0], "short": ["g"]}, {**SITES[1], "short": ["G"]}]
    assert desk.settings(422, sites=twice)["error"]["code"] == "NAME_USED_TWICE"
    folder = {"name": "D", "path": str(desk.home / "docs"), "short": ["d"]}
    assert desk.settings(422, folders=[folder])["error"]["code"] == "INVALID_INPUT"


def test_new_short_names_do_not_accept_a_changed_program(desk):
    place = desk.home / "apps" / "painter.exe"
    place.write_bytes(place.read_bytes() + b"other")
    desk.settings(programs=[{"name": "Painter", "path": str(place), "short": ["pp"]}])
    assert desk.ask("open pp")["code"] == "PROGRAM_CHANGED"


def test_an_older_file_works_and_a_wide_folder_in_it_is_explained(desk, tmp_path, monkeypatch):
    place = tmp_path / "computer-control.json"
    old = json.loads(place.read_bytes())
    for entry in old["sites"] + old["programs"]:
        entry.pop("short")
        entry.pop("search", None)
    place.write_text(json.dumps(old), encoding="ascii")
    assert desk.finish("search google for cats")["state"] == "done"
    assert desk.finish("open report.pdf")["state"] == "done"

    monkeypatch.setattr(files, "_own_places", lambda: (desk.home / "docs",))
    seen = desk.ask("open report.pdf")
    assert (seen["state"], seen["code"]) == ("answer", "FOLDER_TOO_WIDE")
    assert "Documents" in seen["text"]
    assert len(desk.windows.jobs) == 2
    # The owner can always switch everything off, also with such a line in the list.
    assert desk.settings(open=False, power=False)["open"] is False


def test_a_wide_folder_cannot_be_added(desk, monkeypatch):
    monkeypatch.setattr(files, "_own_places", lambda: (desk.home / "elsewhere",))
    entry = {"name": "All", "path": str(desk.home / "elsewhere")}
    reply = desk.settings(422, folders=[entry])["error"]
    assert reply["code"] == "FOLDER_TOO_WIDE" and "single folder" in reply["message"]


@pytest.mark.parametrize("ending", ["reject", "stop"])
def test_an_action_can_be_asked_again_after_a_rejection_or_stop(desk, ending):
    begun = desk.ask("put the laptop to sleep")
    desk.until(begun["task_id"], "approval")
    if ending == "reject":
        desk.decide("reject")
    else:
        desk.stop()
    desk.until(begun["task_id"], "failed")
    if ending == "stop":
        desk.reset()
    again = desk.ask("put the laptop to sleep")
    desk.until(again["task_id"], "approval")
    assert desk.windows.jobs == []
    desk.decide("approve")
    assert desk.until(again["task_id"], "done", "failed", "unclear")["state"] == "done"
    assert desk.windows.jobs == [Job("sleep")]
