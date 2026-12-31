"""Undo of the last move or rename (part 2, step 7), and what comes into a folder too late."""

import os
from contextlib import contextmanager
from datetime import timedelta
from threading import Event
from time import sleep

import pytest
from computer_change_fixture import allow, changing, folders, tree
from test_computer_changes import approved, waiting

from ai_assistant.computer.changes import Handles
from ai_assistant.storage.database import Database

DONE = {
    "move report.pdf to Archive": ("work/report.pdf", "archive/report.pdf"),
    "rename report.pdf to final.pdf": ("work/report.pdf", "work/final.pdf"),
    "move Work/Drafts to Archive": ("work/Drafts", "archive/Drafts"),
    "rename folder Drafts to Old": ("work/Drafts", "work/Old"),
    "move Work/Drafts/deep to Archive": ("work/Drafts/deep", "archive/deep"),
}


@pytest.fixture
def desk(tmp_path, monkeypatch):
    with changing(tmp_path, monkeypatch) as made:
        yield made


@contextmanager
def before_rename(monkeypatch, happens):
    real = Handles.rename

    def late(self, *args):
        happens()
        return real(self, *args)

    with monkeypatch.context() as patched:
        patched.setattr(Handles, "rename", late)
        yield


def refused(desk, code: str, *words: str) -> None:
    at_first, tasks = tree(desk.home), len(desk.rows("SELECT id FROM tasks"))
    answer = desk.ask("undo")
    assert (answer["state"], answer["code"]) == ("answer", code), answer
    assert all(word in answer["text"] for word in words), answer
    assert tree(desk.home) == at_first
    assert len(desk.rows("SELECT id FROM tasks")) == tasks


# Success


@pytest.mark.parametrize("text", DONE)
@pytest.mark.parametrize("words", ["undo", "undo the last action"])
def test_undo_brings_the_last_change_back_after_a_new_approval(desk, text, words):
    at_first = tree(desk.home)
    old, new = DONE[text]
    assert approved(desk, text)["state"] == "done"
    changed = tree(desk.home)
    task, item = waiting(desk, words)
    assert tree(desk.home) == changed  # Nothing before the approval.
    assert (item["tool_id"], item["risk"]) == ("computer_undo", "R3")
    args = item["reviewed_args"]
    assert args["operation"] == f"undo the last {text.split()[0]}, never replace"
    assert args["source"] == str(desk.home / new) and args["target"] == str(desk.home / old)
    desk.decide("approve")
    seen = desk.until(task, "done", "failed", "unclear")
    assert seen["state"] == "done" and seen["text"].startswith("Undone: "), seen
    assert tree(desk.home) == at_first
    refused(desk, "UNDO_USED")


def test_only_the_last_change_counts(desk):
    assert approved(desk, "move report.pdf to Archive")["state"] == "done"
    assert approved(desk, "rename folder Drafts to Old")["state"] == "done"
    assert approved(desk, "undo")["state"] == "done"
    assert (desk.home / "work" / "Drafts").is_dir()
    assert (desk.home / "archive" / "report.pdf").exists()
    refused(desk, "UNDO_USED")


def test_a_rejected_undo_can_be_asked_again(desk):
    approved(desk, "move report.pdf to Archive")
    task, _ = waiting(desk, "undo")
    desk.decide("reject")
    assert desk.until(task, "failed")["state"] == "failed"
    assert approved(desk, "undo")["state"] == "done"


def test_an_undo_whose_approval_ran_out_can_be_asked_again(desk):
    approved(desk, "move report.pdf to Archive")
    task, _ = waiting(desk, "undo")
    desk.clock.ahead = timedelta(seconds=301)
    desk.services.gate.wake()
    assert desk.until(task, "failed")["state"] == "failed"
    assert approved(desk, "undo")["state"] == "done"


def test_a_change_that_was_not_done_is_not_the_last_one(desk):
    approved(desk, "move report.pdf to Archive")
    task, _ = waiting(desk, "rename folder Drafts to Old")
    (desk.home / "work" / "Old").mkdir()
    desk.decide("approve")
    assert desk.until(task, "failed", "done")["code"] == "NAME_TAKEN"
    assert approved(desk, "undo")["state"] == "done"
    assert (desk.home / "work" / "report.pdf").exists()


# Refused, with the reason


def _other_file(home):
    path = home / "archive" / "report.pdf"
    data = path.read_bytes()
    path.unlink()
    path.write_bytes(data)


def _date(home):
    os.utime(home / "archive" / "report.pdf", (1, 1))


def _property(home):
    """Only the time that Windows keeps for itself."""
    path = home / "archive" / "report.pdf"
    path.chmod(0o444)
    path.chmod(0o666)


def _old_folder(home):
    (home / "work").rename(home / "elsewhere" / "work")
    (home / "work").mkdir()


SINCE = {
    "content": (
        lambda home: (home / "archive" / "report.pdf").write_bytes(b"%PDF 0riginal"),
        "UNDO_CHANGED",
    ),
    "size": (
        lambda home: (home / "archive" / "report.pdf").write_bytes(b"longer than before"),
        "UNDO_CHANGED",
    ),
    "date": (_date, "UNDO_CHANGED"),
    "property": (_property, "UNDO_CHANGED"),
    "another file": (_other_file, "UNDO_EXCHANGED"),
    "gone": (lambda home: (home / "archive" / "report.pdf").unlink(), "NAME_NOT_FOUND"),
    "old name taken": (
        lambda home: (home / "work" / "report.pdf").write_bytes(b"new"),
        "NAME_TAKEN",
    ),
    "old folder": (_old_folder, "ROOT_IDENTITY_MISMATCH"),
}


@pytest.mark.parametrize("since", SINCE)
@pytest.mark.parametrize("when", ["before the question", "during the approval"])
def test_undo_only_if_nothing_changed(desk, since, when):
    happens, code = SINCE[since]
    approved(desk, "move report.pdf to Archive")
    if when == "before the question":
        sleep(0.02)
        happens(desk.home)
        refused(desk, code)
        return
    task, _ = waiting(desk, "undo")
    sleep(0.02)
    happens(desk.home)
    at_first = tree(desk.home)
    desk.decide("approve")
    assert desk.until(task, "done", "failed", "unclear")["state"] == "failed"
    assert tree(desk.home) == at_first


def test_an_inner_old_folder_that_was_exchanged_counts(desk):
    approved(desk, "move Work/Drafts/deep to Archive")
    (desk.home / "work" / "Drafts").rename(desk.home / "work" / "Before")
    (desk.home / "work" / "Drafts").mkdir()
    refused(desk, "UNDO_EXCHANGED")


@pytest.mark.parametrize("what", ["new", "changed", "gone", "renamed"])
def test_everything_inside_a_folder_counts(desk, what):
    approved(desk, "move Work/Drafts to Archive")
    deep = desk.home / "archive" / "Drafts" / "deep"
    sleep(0.02)
    if what == "new":
        (deep / "b.txt").write_bytes(b"b")
    elif what == "changed":
        (deep / "a.zip").write_bytes(b"b")
    elif what == "gone":
        (deep / "a.zip").unlink()
    else:
        (deep / "a.zip").rename(deep / "c.zip")
    refused(desk, "UNDO_CHANGED")


def test_after_a_change_of_the_settings_nothing_is_undone(desk):
    approved(desk, "move report.pdf to Archive")
    desk.settings(power=True)
    refused(desk, "UNDO_SETTINGS", "settings")
    approved(desk, "rename folder Drafts to Old")
    task, _ = waiting(desk, "undo")
    desk.settings(power=False)
    assert desk.until(task, "failed", "done")["state"] == "failed"
    assert (desk.home / "work" / "Old").is_dir()


def test_after_a_restart_nothing_is_undone(tmp_path, monkeypatch):
    home = folders(tmp_path, monkeypatch)
    with Database.open() as database:
        with changing(tmp_path, monkeypatch, database=database, home=home) as first:
            allow(first)
            approved(first, "move report.pdf to Archive")
            task, _ = waiting(first, "undo")
        database.execution_gate.closing = False
        at_first = tree(home)
        with changing(tmp_path, monkeypatch, database=database, home=home) as second:
            assert second.until(task, "failed", "done")["state"] == "failed"
            refused(second, "UNDO_NOTHING", "started")
            assert tree(home) == at_first


def test_without_a_change_there_is_nothing_to_undo(desk):
    refused(desk, "UNDO_NOTHING")
    desk.settings(change=False)
    assert desk.ask("undo")["code"] == "GROUP_OFF"


def test_after_an_unclear_change_nothing_is_undone(desk, monkeypatch):
    approved(desk, "move report.pdf to Archive")

    def strange(self, *args):
        raise RuntimeError("simulated")

    with monkeypatch.context() as patched:
        patched.setattr(Handles, "rename", strange)
        assert approved(desk, "rename folder Drafts to Old")["state"] == "unclear"
    refused(desk, "UNDO_UNCLEAR")


@pytest.mark.parametrize("how", ["refused", "unclear"])
def test_there_is_no_second_try_after_the_marked_moment(desk, monkeypatch, how):
    approved(desk, "move report.pdf to Archive")
    task, _ = waiting(desk, "undo")

    def happens():
        if how == "unclear":
            raise RuntimeError("simulated")
        (desk.home / "work" / "report.pdf").write_bytes(b"new")

    with before_rename(monkeypatch, happens):
        desk.decide("approve")
        seen = desk.until(task, "done", "failed", "unclear")
    assert seen["state"] == ("failed" if how == "refused" else "unclear"), seen
    if how == "refused":
        (desk.home / "work" / "report.pdf").unlink()
        assert "done or tried" in desk.ask("undo")["text"]
    refused(desk, "UNDO_USED" if how == "refused" else "UNDO_UNCLEAR")


def test_stop_before_the_marked_moment_keeps_the_undo(desk, monkeypatch):
    approved(desk, "move report.pdf to Archive")
    task, _ = waiting(desk, "undo")
    desk.stop()
    assert desk.until(task, "failed", "done")["state"] == "failed"
    assert desk.ask("undo")["code"] == "STOP_ACTIVE"
    desk.reset()
    assert approved(desk, "undo")["state"] == "done"


def test_a_change_seen_after_a_stop_can_be_undone(desk, monkeypatch):
    reached, go = Event(), Event()

    def wait():
        reached.set()
        assert go.wait(20)

    task, _ = waiting(desk, "move report.pdf to Archive")
    with before_rename(monkeypatch, wait):
        desk.decide("approve")
        assert reached.wait(10)
        desk.stop()
        go.set()
        assert desk.until(task, "done", "failed", "unclear")["state"] == "done"
    desk.reset()
    assert approved(desk, "undo")["state"] == "done"
    assert (desk.home / "work" / "report.pdf").exists()


# A new folder and a copy: only where it is


@pytest.mark.parametrize(
    ("text", "path"),
    [
        ("create folder 2027 in Work", "work/2027"),
        ("copy report.pdf to Archive", "archive/report.pdf"),
    ],
)
def test_a_new_folder_or_copy_is_only_named(desk, text, path):
    approved(desk, text)
    for _ in range(2):  # It says the same again, and nothing is used up.
        refused(
            desk, "UNDO_BY_HAND", str(desk.home / path), "I delete nothing", "this name is there"
        )
    there = desk.home / path
    there.rmdir() if there.is_dir() else there.unlink()
    refused(desk, "UNDO_BY_HAND", "is not there")


# Something that comes into a folder in the last moment


@pytest.mark.parametrize("text", ["move Work/Drafts to Archive", "rename folder Drafts to Old"])
@pytest.mark.parametrize("what", ["file", "folder", "link", "nothing"])
def test_something_new_inside_a_folder_is_said(desk, monkeypatch, text, what):
    """The owner accepts that it moves with the folder. Studio looks again and says so."""
    inside = desk.home / "work" / "Drafts"

    def late():
        if what == "file":
            (inside / "deep" / "late.txt").write_bytes(b"late")
        elif what == "folder":
            (inside / "late").mkdir()
        elif what == "link":
            import _winapi

            _winapi.CreateJunction(str(desk.home / "elsewhere"), str(inside / "late"))

    task, _ = waiting(desk, text)
    with before_rename(monkeypatch, late):
        desk.decide("approve")
        seen = desk.until(task, "done", "failed", "unclear")
    assert seen["state"] == "done", seen
    new = desk.home / DONE[text][1]
    assert not inside.exists() and (new / "deep" / "a.zip").read_bytes() == b"a"
    assert ("Something new" in seen["text"]) is (what != "nothing"), seen
    if what == "file":
        assert (new / "deep" / "late.txt").read_bytes() == b"late"
    if what == "link":
        refused(desk, "UNDO_UNKNOWN")


def test_a_folder_that_cannot_be_looked_at_again_says_so(desk, monkeypatch):
    real, broken = Handles.inside, []

    def inside(self, *args):
        if broken:
            raise OSError("simulated")
        return real(self, *args)

    monkeypatch.setattr(Handles, "inside", inside)
    task, _ = waiting(desk, "move Work/Drafts to Archive")
    with before_rename(monkeypatch, lambda: broken.append(True)):
        desk.decide("approve")
        seen = desk.until(task, "done", "failed", "unclear")
    assert seen["state"] == "done" and "could not look inside" in seen["text"], seen
    broken.clear()
    refused(desk, "UNDO_UNKNOWN")
