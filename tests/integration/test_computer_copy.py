"""Copy one file with real files in a temporary folder (part 2, step 6)."""

import ctypes
import os
import subprocess
import sys
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from threading import Event
from time import monotonic, sleep
from uuid import UUID

import pytest
from computer_change_fixture import allow, changing, folders, tree
from test_computer_changes import approved, waiting
from test_computer_control import _as_if_running, _idle

from ai_assistant.computer import changes as changes_module
from ai_assistant.computer import control as control_module
from ai_assistant.computer import files
from ai_assistant.computer.changes import Handles, unfinished
from ai_assistant.storage.database import Database
from ai_assistant.tools.registry import Denied

COPY = "copy report.pdf to Archive"
PART = 1024 * 1024
DATA = os.urandom(4 * PART + 1234)
MARK = b"[ZoneTransfer]\r\nZoneId=3\r\nHostUrl=https://example.org/\r\n"


@pytest.fixture
def desk(tmp_path, monkeypatch):
    with changing(tmp_path, monkeypatch) as made:
        (made.home / "work" / "report.pdf").write_bytes(DATA)
        yield made
        assert made.windows.started == 0


def names(home: Path) -> list[str]:
    return sorted(item.name for item in (home / "archive").iterdir())


@contextmanager
def before(monkeypatch, name: str, happens, at: int = 1):
    """Something happens directly before this Windows call, the first or a later time."""
    real, calls = getattr(Handles, name), []

    def late(self, *args):
        calls.append(name)
        if len(calls) == at:
            happens()
        return real(self, *args)

    with monkeypatch.context() as patched:
        patched.setattr(Handles, name, late)
        yield calls


# Success


def test_a_copy_waits_for_its_own_approval_and_then_is_complete(desk):
    source = desk.home / "work" / "report.pdf"
    os.utime(source, (1_600_000_000, 1_600_000_000))
    at_first = tree(desk.home)
    task, item = waiting(desk, COPY)
    assert tree(desk.home) == at_first
    assert (item["tool_id"], item["risk"]) == ("computer_copy", "R3")
    args = item["reviewed_args"]
    assert args["operation"] == "copy, never replace"
    assert (args["source"], args["target"]) == (
        str(source),
        str(desk.home / "archive" / "report.pdf"),
    )
    assert args["bytes"] == len(DATA)
    desk.decide("approve")
    seen = desk.until(task, "done", "failed", "unclear")
    assert (seen["state"], seen["text"]) == (
        "done",
        "A copy of Work/report.pdf is now in Archive.",
    )
    copied = desk.home / "archive" / "report.pdf"
    assert names(desk.home) == ["report.pdf"] and copied.read_bytes() == DATA
    assert int(copied.stat().st_mtime) == 1_600_000_000
    assert not Path(f"{copied}:Zone.Identifier").exists()
    assert tree(desk.home / "work") == {
        name.removeprefix("work/"): value
        for name, value in at_first.items()
        if name.startswith("work/")
    }


@pytest.mark.parametrize("data", [b"", b"x", b"x" * PART, b"x" * (PART + 1)])
def test_each_size_is_copied_exactly(desk, data):
    (desk.home / "work" / "report.pdf").write_bytes(data)
    assert approved(desk, COPY)["state"] == "done"
    assert (desk.home / "archive" / "report.pdf").read_bytes() == data


def test_the_mark_of_the_internet_is_kept(desk):
    Path(f"{desk.home / 'work' / 'report.pdf'}:Zone.Identifier").write_bytes(MARK)
    assert approved(desk, COPY)["state"] == "done"
    copied = desk.home / "archive" / "report.pdf"
    assert Path(f"{copied}:Zone.Identifier").read_bytes() == MARK
    assert copied.read_bytes() == DATA


@pytest.mark.parametrize("name", ["read_mark", "write_mark"])
def test_without_a_sure_mark_there_is_no_copy(desk, monkeypatch, name):
    """Without the mark Word would open a downloaded file without its protected view."""
    Path(f"{desk.home / 'work' / 'report.pdf'}:Zone.Identifier").write_bytes(MARK)

    def fails(self, *args):
        raise Denied("MARK_UNCLEAR")

    monkeypatch.setattr(Handles, name, fails)
    seen = approved(desk, COPY)
    assert (seen["state"], seen["code"]) == ("failed", "MARK_UNCLEAR"), seen
    assert names(desk.home) == []


def test_a_copy_may_come_from_a_folder_without_the_tick(desk):
    assert approved(desk, "copy seen.pdf to Archive")["state"] == "done"
    assert (desk.home / "archive" / "seen.pdf").read_bytes() == b"%PDF seen"
    assert desk.ask("copy report.pdf to Shown")["code"] == "NOT_CHANGEABLE"


def test_a_copy_may_be_read_by_others_and_not_written(desk):
    source = desk.home / "work" / "report.pdf"
    with source.open("rb"):
        task, _ = waiting(desk, COPY)
    with source.open("r+b"):
        desk.decide("approve")
        seen = desk.until(task, "done", "failed", "unclear")
    assert (seen["state"], seen["code"]) == ("failed", "IN_USE"), seen
    assert names(desk.home) == []


# Limits


def test_the_limits_are_those_of_the_design():
    assert changes_module.COPY_LIMIT == 2 * 1024**3
    assert changes_module.COPY_SECONDS == 120
    assert changes_module.COPY_FREE == 1024**3


def test_a_file_that_is_too_large(desk, monkeypatch):
    monkeypatch.setattr(changes_module, "COPY_LIMIT", len(DATA) - 1)
    assert desk.ask(COPY)["code"] == "TOO_LARGE"
    monkeypatch.setattr(changes_module, "COPY_LIMIT", len(DATA))
    assert approved(desk, COPY)["state"] == "done"


def test_enough_must_stay_free(desk, monkeypatch):
    free = [1024**3 + len(DATA) - 1]
    monkeypatch.setattr(Handles, "free_space", lambda self, path: free[0])
    answer = desk.ask(COPY)
    assert (answer["state"], answer["code"]) == ("answer", "LITTLE_SPACE"), answer
    free[0] += 1
    task, _ = waiting(desk, COPY)
    free[0] -= 1
    desk.decide("approve")
    assert desk.until(task, "done", "failed", "unclear")["code"] == "LITTLE_SPACE"
    assert names(desk.home) == []


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("copy folder Drafts to Archive", "FOLDER_NOT_COPIED"),
        ("copy tool.exe to Archive", "FILE_TYPE_DENIED"),
        ("copy report.pdf to Work", "SAME_PLACE"),
        ("copy twice.pdf to Archive", "LINK_REFUSED"),
        ("copy report.pdf to Archive/none", "PLACE_NOT_FOUND"),
    ],
)
def test_what_is_never_copied(desk, text, code):
    work = desk.home / "work"
    (work / "tool.exe").write_bytes(b"MZ")
    (work / "twice.pdf").write_bytes(b"x")
    os.link(work / "twice.pdf", desk.home / "elsewhere" / "second.pdf")
    at_first = tree(desk.home)
    answer = desk.ask(text)
    assert (answer["state"], answer["code"]) == ("answer", code), answer
    assert tree(desk.home) == at_first and desk.approvals() == []


def test_an_encrypted_file_is_not_copied_without_its_encryption(desk, monkeypatch):
    real = Handles.listed

    def listed(self, folder, name):
        entry, attributes = real(self, folder, name)
        return entry, attributes | (0x4000 if name == "report.pdf" else 0)

    monkeypatch.setattr(Handles, "listed", listed)
    answer = desk.ask(COPY)
    assert (answer["state"], answer["code"]) == ("answer", "ENCRYPTED"), answer
    assert names(desk.home) == []


def test_a_file_that_is_only_in_the_cloud_is_not_copied(desk):
    path = str(desk.home / "shown" / "seen.pdf")
    ctypes.windll.kernel32.SetFileAttributesW(path, 0x1000)
    assert desk.ask("copy seen.pdf to Archive")["code"] == "CLOUD_ONLY"


@pytest.mark.parametrize("how", ["folder of Studio", "folder of Windows"])
def test_nothing_is_copied_out_of_a_protected_place(desk, monkeypatch, how):
    """Also from a folder without the tick, where the other checks for a change do not run."""
    if how == "folder of Studio":
        computer = desk.services.computer
        monkeypatch.setattr(computer, "protected", (desk.home / "shown",))
    else:
        monkeypatch.setattr(files, "_NO_FOLDER", files._NO_FOLDER | {"shown"})
    assert desk.ask("copy seen.pdf to Archive")["code"] == "PLACE_PROTECTED"
    assert names(desk.home) == []


# Nothing is replaced, and an unfinished copy never has the final name


def test_an_existing_name_is_refused(desk):
    (desk.home / "archive" / "report.pdf").write_bytes(b"older")
    assert desk.ask(COPY)["code"] == "NAME_TAKEN"
    assert (desk.home / "archive" / "report.pdf").read_bytes() == b"older"


@pytest.mark.parametrize("kind", ["file", "folder"])
def test_a_name_taken_at_the_last_moment_is_not_replaced(desk, monkeypatch, kind):
    target = desk.home / "archive" / "report.pdf"
    task, _ = waiting(desk, COPY)
    make = target.mkdir if kind == "folder" else (lambda: target.write_bytes(b"older"))
    with before(monkeypatch, "rename", make):
        desk.decide("approve")
        seen = desk.until(task, "done", "failed", "unclear")
    assert (seen["state"], seen["code"]) == ("failed", "NAME_TAKEN"), seen
    assert names(desk.home) == ["report.pdf"]
    assert kind == "folder" or target.read_bytes() == b"older"


def test_the_final_name_appears_only_at_the_end(desk, monkeypatch):
    seen_names = []

    def look():
        seen_names.append(names(desk.home))

    task, _ = waiting(desk, COPY)
    with (
        before(monkeypatch, "write_part", look),
        before(monkeypatch, "set_date", look),
        before(monkeypatch, "rename", look),
    ):
        desk.decide("approve")
        assert desk.until(task, "done", "failed", "unclear")["state"] == "done"
    ((run_part,),) = {tuple(item) for item in seen_names}
    assert len(seen_names) == 3
    assert run_part.startswith("studio-unfinished-") and run_part.endswith(".part")


# A changed source


def test_a_source_changed_during_the_approval_is_not_copied(desk):
    task, _ = waiting(desk, COPY)
    (desk.home / "work" / "report.pdf").write_bytes(DATA[::-1])
    desk.decide("approve")
    seen = desk.until(task, "done", "failed", "unclear")
    assert (seen["state"], seen["code"]) == ("failed", "CHANGED_SINCE"), seen
    assert names(desk.home) == []


def test_the_source_cannot_be_changed_while_it_is_copied(desk, monkeypatch):
    source, tries = desk.home / "work" / "report.pdf", []

    def attack():
        for act in (lambda: source.write_bytes(b"x"), source.unlink):
            with pytest.raises(OSError):
                act()
            tries.append(True)

    task, _ = waiting(desk, COPY)
    with before(monkeypatch, "write_part", attack, at=3):
        desk.decide("approve")
        assert desk.until(task, "done", "failed", "unclear")["state"] == "done"
    assert len(tries) == 2 and (desk.home / "archive" / "report.pdf").read_bytes() == DATA


@pytest.mark.parametrize("how", ["shorter", "longer"])
def test_a_copy_that_is_not_complete_gets_no_name(desk, monkeypatch, how):
    real, first = Handles.read_part, []

    def strange(self, item, buffer):
        size = real(self, item, buffer)
        if how == "shorter":
            return 0 if first else (first.append(True) or size)
        return size or (0 if len(first) > 1 else (first.append(True) or 1))

    monkeypatch.setattr(Handles, "read_part", strange)
    seen = approved(desk, COPY)
    assert (seen["state"], seen["code"]) == ("failed", "COPY_INCOMPLETE"), seen
    assert names(desk.home) == []


# A full disk, and too slow


@pytest.mark.parametrize("at", [1, 3, 5])
def test_a_full_disk_leaves_nothing(desk, monkeypatch, at):
    real, calls = Handles.write_part, []

    def full(self, *args):
        calls.append(True)
        if len(calls) == at:
            raise Denied("DISK_FULL")
        return real(self, *args)

    task, _ = waiting(desk, COPY)
    monkeypatch.setattr(Handles, "write_part", full)
    desk.decide("approve")
    seen = desk.until(task, "done", "failed", "unclear")
    assert (seen["state"], seen["code"]) == ("failed", "DISK_FULL"), seen
    assert names(desk.home) == []
    assert (desk.home / "work" / "report.pdf").read_bytes() == DATA


def test_the_free_space_is_looked_at_during_the_copy_too(desk, monkeypatch):
    monkeypatch.setattr(changes_module, "_FLUSH_PARTS", 2)
    looks = []

    def space(self, path):
        looks.append(path)
        return 1024**4 if len(looks) < 3 else 1024**3 - 1

    monkeypatch.setattr(Handles, "free_space", space)
    seen = approved(desk, COPY)
    assert (seen["state"], seen["code"]) == ("failed", "LITTLE_SPACE"), seen
    assert names(desk.home) == []


def test_a_copy_that_is_too_slow_ends(desk, monkeypatch):
    task, _ = waiting(desk, COPY)
    monkeypatch.setattr(changes_module, "COPY_SECONDS", 0.2)
    with before(monkeypatch, "write_part", lambda: sleep(0.4), at=2):
        desk.decide("approve")
        seen = desk.until(task, "done", "failed", "unclear")
    assert (seen["state"], seen["code"]) == ("failed", "TOO_SLOW"), seen
    assert names(desk.home) == []


# The permission


def test_the_approval_must_be_valid_when_the_copy_begins(desk, monkeypatch):
    task, _ = waiting(desk, COPY)
    with before(monkeypatch, "properties", lambda: _later(desk, 301)):
        desk.decide("approve")
        seen = desk.until(task, "done", "failed", "unclear")
    assert (seen["state"], seen["code"]) == ("failed", "APPROVAL_ENDED"), seen
    assert names(desk.home) == []


def _later(desk, seconds: int) -> None:
    desk.clock.ahead = timedelta(seconds=seconds)


@pytest.mark.parametrize(("late", "state"), [(100, "done"), (125, "failed")])
def test_a_copy_that_began_in_time_has_its_own_time_to_end(desk, monkeypatch, late, state):
    """Approved after 250 of 300 seconds. The copy may end later, but not after 120 seconds."""
    task, _ = waiting(desk, COPY)
    _later(desk, 250)
    with before(monkeypatch, "write_part", lambda: _later(desk, 250 + late)):
        desk.decide("approve")
        seen = desk.until(task, "done", "failed", "unclear")
    assert seen["state"] == state, seen
    assert state == "done" or seen["code"] == "TOO_SLOW"
    assert names(desk.home) == (["report.pdf"] if state == "done" else [])


def test_new_settings_during_the_copy_end_it(desk, monkeypatch):
    task, _ = waiting(desk, COPY)
    with before(monkeypatch, "write_part", lambda: desk.settings(change=False), at=2):
        desk.decide("approve")
        seen = desk.until(task, "done", "failed", "unclear")
    assert (seen["state"], seen["code"]) == ("failed", "SETTINGS_CHANGED"), seen
    assert names(desk.home) == []


# Emergency Stop


@pytest.mark.parametrize(
    ("call", "at"),
    [("read_mark", 1), ("write_part", 1), ("write_part", 3), ("write_part", 5), ("set_date", 1)],
)
def test_stop_before_the_marked_moment_leaves_no_copy(desk, monkeypatch, call, at):
    reached, go = Event(), Event()

    def wait():
        reached.set()
        assert go.wait(60)

    task, _ = waiting(desk, COPY)
    with (
        before(monkeypatch, "to_disk", lambda: None) as ends,
        before(monkeypatch, call, wait, at=at) as calls,
    ):
        desk.decide("approve")
        assert reached.wait(30)
        began = monotonic()
        desk.stop()
        assert monotonic() - began < 3  # Stop does not wait for the copy.
        go.set()
        seen = desk.until(task, "done", "failed", "unclear")
    assert (seen["state"], seen["code"]) == ("failed", "STOPPED"), seen
    limit = monotonic() + 5
    while names(desk.home) and monotonic() < limit:
        sleep(0.02)
    assert names(desk.home) == []
    assert "There is no copy" in desk.look(task)["text"]
    # It ended there, and did not write the rest first.
    assert len(calls) == at and (call == "set_date" or ends == [])
    assert not desk.services.gate.failed
    desk.reset()
    assert approved(desk, COPY)["state"] == "done"


@pytest.mark.parametrize("taken", [False, True])
def test_stop_after_the_marked_moment_tells_what_was_seen(desk, monkeypatch, taken):
    reached, go = Event(), Event()
    target = desk.home / "archive" / "report.pdf"

    def wait():
        reached.set()
        assert go.wait(60)
        if taken:
            target.write_bytes(b"older")

    task, _ = waiting(desk, COPY)
    with before(monkeypatch, "rename", wait):
        desk.decide("approve")
        assert reached.wait(30)
        desk.stop()
        go.set()
        seen = desk.until(task, "done", "failed", "unclear")
    assert seen["state"] == ("failed" if taken else "done"), seen
    assert names(desk.home) == ["report.pdf"]
    assert target.read_bytes() == (b"older" if taken else DATA)
    desk.reset()


def test_a_write_that_hangs_after_a_stop_does_not_claim_that_the_file_is_gone(desk, monkeypatch):
    monkeypatch.setattr(control_module, "_GRACE_SECONDS", 0.3)
    reached, go = Event(), Event()

    def wait():
        reached.set()
        assert go.wait(60)

    task, _ = waiting(desk, COPY)
    with before(monkeypatch, "write_part", wait, at=2):
        desk.decide("approve")
        assert reached.wait(30)
        desk.stop()
        seen = desk.until(task, "failed", "done", "unclear")
        assert (seen["state"], seen["code"]) == ("failed", "STOPPED"), seen
        (part,) = names(desk.home)
        assert f"Archive/{part}" in seen["text"] and "still removing" in seen["text"]
        go.set()
        limit = monotonic() + 10
        while names(desk.home) and monotonic() < limit:
            sleep(0.02)
    assert names(desk.home) == []
    assert "still removing" not in desk.look(task)["text"]
    desk.reset()


def test_a_file_that_was_never_begun_is_not_mentioned(desk, monkeypatch):
    task, _ = waiting(desk, COPY)
    (desk.home / "archive").rename(desk.home / "elsewhere" / "archive")
    (desk.home / "archive").mkdir()
    desk.decide("approve")
    seen = desk.until(task, "done", "failed", "unclear")
    assert seen["code"] == "ROOT_IDENTITY_MISMATCH" and "unfinished" not in seen["text"], seen
    (desk.home / "archive").rmdir()
    (desk.home / "elsewhere" / "archive").rename(desk.home / "archive")

    monkeypatch.setattr(control_module, "_GRACE_SECONDS", 0.3)
    reached, go = Event(), Event()

    def wait():
        reached.set()
        assert go.wait(60)

    task, _ = waiting(desk, COPY)
    with before(monkeypatch, "read_mark", wait):
        desk.decide("approve")
        assert reached.wait(30)
        desk.stop()
        seen = desk.until(task, "failed", "done", "unclear")
        go.set()
    assert seen["code"] == "STOPPED" and "unfinished" not in seen["text"], seen
    assert "There is no copy" in seen["text"]
    desk.reset()


def test_another_change_during_a_copy_is_refused_at_once(desk, monkeypatch):
    reached, go = Event(), Event()

    def wait():
        reached.set()
        assert go.wait(60)

    task, _ = waiting(desk, COPY)
    with before(monkeypatch, "write_part", wait, at=2):
        desk.decide("approve")
        assert reached.wait(30)
        began = monotonic()
        assert desk.ask("create folder x in Work")["code"] == "ONE_AT_A_TIME"
        assert monotonic() - began < 2
        assert desk.look(task)["state"] == "working"
        go.set()
        assert desk.until(task, "done", "failed", "unclear")["state"] == "done"


# Studio ends


COPIER = """
import sys, time
from pathlib import Path
from uuid import UUID
from ai_assistant.computer import files
from ai_assistant.computer.changes import Changes, Handles, unfinished
from ai_assistant.computer.settings import SettingsStore
from ai_assistant.computer.words import CopyItem

files._NO_FOLDER = files._NO_FOLDER - {"appdata"}
store, attempt, call, at = Path(sys.argv[1]), UUID(sys.argv[2]), sys.argv[3], int(sys.argv[4])
real, calls = getattr(Handles, call), []

def wait(self, *args):
    calls.append(call)
    if len(calls) == at:
        print("there", flush=True)
        time.sleep(60)
    return real(self, *args)

setattr(Handles, call, wait)
settings, damaged = SettingsStore(store).load()
assert not damaged
work, archive = settings.folders[:2]
with Changes().prepared(CopyItem(work, "report.pdf", archive, ""), settings) as ready:
    ready.work(lambda: unfinished(attempt), lambda: None)
    ready.commit()
print("done", flush=True)
"""


def killed(tmp_path: Path, attempt: UUID, call: str, at: int, home: Path) -> list[str]:
    """The product's copy in its own process, ended while it is directly before this call."""
    process = subprocess.Popen(
        [
            *(sys.executable, "-c", COPIER),
            *(str(tmp_path / "data" / "computer-control.json"), str(attempt), call, str(at)),
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        text=True,
    )
    assert process.stdout is not None
    try:
        assert process.stdout.readline() == "there\n"
        during = names(home)
    finally:
        process.kill()
        process.wait(10)
        process.stdout.close()
    return during


@pytest.mark.parametrize(("call", "at"), [("write_part", 1), ("write_part", 3), ("set_date", 1)])
def test_a_copy_that_was_killed_is_removed_by_windows(desk, tmp_path, call, at):
    attempt = UUID(int=7)
    assert killed(tmp_path, attempt, call, at, desk.home) == [unfinished(attempt)]
    limit = monotonic() + 5
    while names(desk.home) and monotonic() < limit:
        sleep(0.05)
    assert names(desk.home) == []
    assert (desk.home / "work" / "report.pdf").read_bytes() == DATA


@pytest.mark.parametrize("call", ["rename", "write_part"])
def test_studio_ends_during_a_copy_and_says_what_is_left(tmp_path, monkeypatch, call):
    """ "rename": the automatic removal is taken back, and the final name is not given yet."""
    home = folders(tmp_path, monkeypatch)
    (home / "work" / "report.pdf").write_bytes(DATA)
    with Database.open() as database:
        with changing(tmp_path, monkeypatch, database=database, home=home) as first:
            allow(first)
            task, _ = waiting(first, COPY)
            monkeypatch.setattr(first.services.worker, "tick", _idle)
            sleep(0.3)
        database.write(lambda c: c.execute("UPDATE approvals SET status='CONSUMED'"))
        database.write(lambda c: _as_if_running(c, UUID(task), "launched"))
        ((attempt,),) = database.read(
            lambda c: [tuple(row) for row in c.execute("SELECT id FROM execution_attempts")]
        )
        part = unfinished(UUID(attempt))
        assert killed(tmp_path, UUID(attempt), call, 1, home) == [part]
        sleep(0.5)
        left = [part] if call == "rename" else []
        assert names(home) == left
        at_first = tree(home)
        database.execution_gate.closing = False
        with changing(tmp_path, monkeypatch, database=database, home=home) as second:
            seen = second.until(task, "failed", "unclear")
            assert seen["state"] == "unclear", seen
            assert "Work/report.pdf is there" in seen["text"]
            assert "Archive/report.pdf is not there" in seen["text"]
            assert (f"Archive/{part}" in seen["text"]) is bool(left)
            assert ("I do not delete it" in seen["text"]) is bool(left)
            sleep(0.5)
            # Nothing is deleted and nothing is repeated.
            assert tree(home) == at_first
            # The unfinished file is in nobody's way.
            assert approved(second, COPY)["state"] == "done"
            assert names(home) == sorted([*left, "report.pdf"])
            assert (home / "archive" / "report.pdf").read_bytes() == DATA


def test_an_unfinished_file_that_stays_is_named(desk, monkeypatch):
    """The name was refused, and Windows did not take the order to remove the file."""
    real, calls = Handles.remove_at_end, []

    def broken(self, handle, on):
        calls.append(on)
        if calls == [True, False, True]:
            raise Denied("WINDOWS_REFUSED")
        return real(self, handle, on)

    monkeypatch.setattr(Handles, "remove_at_end", broken)
    task, _ = waiting(desk, COPY)
    target = desk.home / "archive" / "report.pdf"
    with before(monkeypatch, "rename", lambda: target.write_bytes(b"older")):
        desk.decide("approve")
        seen = desk.until(task, "done", "failed", "unclear")
    (part,) = [name for name in names(desk.home) if name.endswith(".part")]
    assert seen["state"] == "failed" and seen["code"] == "NAME_TAKEN", seen
    assert f"Archive/{part}" in seen["text"] and "I do not delete it" in seen["text"]
    assert target.read_bytes() == b"older"
    # Studio cannot look any more after the folder was taken out of the list. It says so.
    current = desk.http.get("/api/v1/computer", headers=desk.browser).json()["folders"]
    desk.settings(folders=[item for item in current if item["name"] != "Archive"])
    text = desk.look(task)["text"]
    assert part in text and "could not look" in text and str(desk.home / "archive") in text
