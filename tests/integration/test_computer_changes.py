"""Create folder, rename and move with real files in a temporary folder (part 2, steps 4 and 5)."""

import _winapi
import ctypes
import json
import msvcrt
import os
from contextlib import contextmanager
from datetime import timedelta
from threading import Barrier, Event, Thread
from time import sleep
from uuid import UUID, uuid4

import pytest
from computer_change_fixture import changing, folders, tree
from computer_fixture import NATIVE
from test_computer_control import _as_if_running, _idle

from ai_assistant.computer import changes as changes_module
from ai_assistant.computer import files
from ai_assistant.computer.changes import Changes, Handles
from ai_assistant.computer.contracts import CHANGES, TOOLS
from ai_assistant.computer.settings import ComputerSettings, SettingsStore
from ai_assistant.computer.words import MoveItem, RenameItem
from ai_assistant.config import resolve_project_paths
from ai_assistant.llm.contracts import ToolProposal
from ai_assistant.storage.database import Database
from ai_assistant.tools.registry import Denied


@pytest.fixture
def desk(tmp_path, monkeypatch):
    with changing(tmp_path, monkeypatch) as made:
        yield made
        assert made.windows.started == 0  # No change ever needs the helper process.


def waiting(desk, text: str) -> tuple[str, dict]:
    begun = desk.ask(text)
    assert begun["task_id"], begun
    desk.until(begun["task_id"], "approval")
    (item,) = desk.approvals()
    return begun["task_id"], item


def approved(desk, text: str) -> dict:
    task, _ = waiting(desk, text)
    desk.decide("approve")
    return desk.until(task, "done", "failed", "unclear")


ACTIONS = {
    "create folder 2027 in Work": (
        "computer_create_folder",
        None,
        "work/2027",
        "The folder Work/2027 was created.",
    ),
    "rename report.pdf to final.pdf": (
        "computer_rename",
        "work/report.pdf",
        "work/final.pdf",
        "Work/report.pdf is now called final.pdf.",
    ),
    "move report.pdf to Archive": (
        "computer_move",
        "work/report.pdf",
        "archive/report.pdf",
        "Work/report.pdf is now in Archive.",
    ),
    "rename folder Drafts to Old": (
        "computer_rename",
        "work/Drafts",
        "work/Old",
        "Work/Drafts is now called Old.",
    ),
    "move Work/Drafts to Archive": (
        "computer_move",
        "work/Drafts",
        "archive/Drafts",
        "Work/Drafts is now in Archive.",
    ),
}


# The approval


@pytest.mark.parametrize("text", ACTIONS)
def test_each_change_waits_for_an_approval_and_then_happens_once(desk, text):
    tool, source, target, told = ACTIONS[text]
    before = tree(desk.home)
    task, item = waiting(desk, text)
    assert tree(desk.home) == before
    assert (item["tool_id"], item["risk"]) == (tool, "R3")
    args = item["reviewed_args"]
    assert args["target"] == str(desk.home / target)
    assert args["target_folder_identity"] and item["expires_at"]
    if source is not None:
        assert args["source"] == str(desk.home / source)
        assert args["item_identity"].endswith(f"{before[source][0]:032x}"[-16:])
    desk.decide("approve")
    seen = desk.until(task, "done", "failed", "unclear")
    assert (seen["state"], seen["text"]) == ("done", told)
    after = tree(desk.home)
    if source is None:
        assert after.pop(target)[1] is None and after == before
    else:
        moved = {
            name.replace(source, target, 1) if name.startswith(source) else name: value
            for name, value in before.items()
        }
        assert after == moved
    assert {"execution_intent", "execution_started", "verification_verified"} <= set(desk.events())
    assert desk.services.computer._grants == {}


@pytest.mark.parametrize("text", ACTIONS)
def test_a_rejected_change_does_nothing(desk, text):
    before = tree(desk.home)
    task, _ = waiting(desk, text)
    desk.decide("reject")
    assert "You rejected it" in desk.until(task, "failed")["text"]
    assert tree(desk.home) == before


def test_an_approval_belongs_to_one_exact_action(desk):
    before = tree(desk.home)
    task, item = waiting(desk, "move report.pdf to Archive")
    for wrong in ({"fingerprint": "0" * 64}, {"expected_version": item["version"] + 1}):
        body = {
            "decision": "approve",
            "expected_version": item["version"],
            "fingerprint": item["fingerprint"],
            **wrong,
        }
        reply = desk.http.post(
            f"/api/v1/approvals/{item['approval_id']}/decision", headers=desk.browser, json=body
        )
        assert reply.status_code == 409
    changed = {**item["reviewed_args"], "target": str(desk.home / "work" / "evil.pdf")}
    desk.services._database.write(
        lambda c: c.execute(
            "UPDATE task_steps SET arguments=? WHERE task_id=?", (json.dumps(changed), task)
        )
    )
    reply = desk.http.post(
        f"/api/v1/approvals/{item['approval_id']}/decision",
        headers=desk.browser,
        json={
            "decision": "approve",
            "expected_version": item["version"],
            "fingerprint": item["fingerprint"],
        },
    )
    seen = desk.until(task, "failed", "done", "unclear") if reply.status_code == 200 else None
    assert seen is None or seen["state"] == "failed", seen
    sleep(1)
    assert desk.look(task)["state"] == "failed"
    assert "execution_intent" not in desk.events()
    assert tree(desk.home) == before


def test_an_approval_works_once(desk):
    task, item = waiting(desk, "move report.pdf to Archive")
    desk.decide("approve")
    desk.until(task, "done")
    (desk.home / "work" / "report.pdf").write_bytes(b"a new one")
    before = tree(desk.home)
    reply = desk.http.post(
        f"/api/v1/approvals/{item['approval_id']}/decision",
        headers=desk.browser,
        json={
            "decision": "approve",
            "expected_version": item["version"],
            "fingerprint": item["fingerprint"],
        },
    )
    assert reply.status_code == 409
    sleep(0.3)
    assert tree(desk.home) == before


def test_an_approval_runs_out(desk):
    before = tree(desk.home)
    task, _ = waiting(desk, "move report.pdf to Archive")
    desk.clock.ahead = timedelta(seconds=301)
    desk.services.gate.wake()
    assert desk.until(task, "failed")["state"] == "failed"
    assert tree(desk.home) == before


def test_an_approval_that_ran_out_during_the_last_check_is_not_used(desk, monkeypatch):
    """For example if the laptop slept between the check and the change."""
    before = tree(desk.home)
    real = Changes.prepared

    @contextmanager
    def slow(self, *args):
        with real(self, *args) as ready:
            desk.clock.ahead = timedelta(seconds=301)
            yield ready

    task, _ = waiting(desk, "move report.pdf to Archive")
    monkeypatch.setattr(Changes, "prepared", slow)
    desk.decide("approve")
    seen = desk.until(task, "done", "failed", "unclear")
    assert (seen["state"], seen["code"]) == ("failed", "APPROVAL_ENDED"), seen
    assert tree(desk.home) == before


# Nothing is replaced


@pytest.mark.parametrize("text", ACTIONS)
@pytest.mark.parametrize("kind", ["file", "folder"])
def test_an_existing_name_is_refused_before_the_question(desk, text, kind):
    target = desk.home / ACTIONS[text][2]
    target.write_bytes(b"older") if kind == "file" else target.mkdir()
    before = tree(desk.home)
    answer = desk.ask(text)
    assert (answer["state"], answer["code"]) == ("answer", "NAME_TAKEN"), answer
    assert tree(desk.home) == before and desk.approvals() == []


@pytest.mark.parametrize("text", ACTIONS)
@pytest.mark.parametrize("kind", ["file", "folder"])
def test_a_name_that_appears_during_the_approval_is_not_replaced(desk, text, kind):
    task, _ = waiting(desk, text)
    target = desk.home / ACTIONS[text][2]
    target.write_bytes(b"older") if kind == "file" else target.mkdir()
    before = tree(desk.home)
    desk.decide("approve")
    seen = desk.until(task, "done", "failed", "unclear")
    assert (seen["state"], seen["code"]) == ("failed", "NAME_TAKEN"), seen
    assert tree(desk.home) == before


@contextmanager
def at_the_last_moment(monkeypatch, happens):
    """Between the last check and the one Windows call."""
    for name in ("create_folder", "rename"):
        real = getattr(Handles, name)

        def late(self, *args, real=real):
            happens()
            return real(self, *args)

        monkeypatch.setattr(Handles, name, late)
    yield


@pytest.mark.parametrize("text", ACTIONS)
def test_windows_itself_refuses_a_name_that_appears_at_the_last_moment(desk, monkeypatch, text):
    target = desk.home / ACTIONS[text][2]
    task, _ = waiting(desk, text)
    with at_the_last_moment(monkeypatch, lambda: target.write_bytes(b"older")):
        desk.decide("approve")
        seen = desk.until(task, "done", "failed", "unclear")
    assert (seen["state"], seen["code"]) == ("failed", "NAME_TAKEN"), seen
    assert target.read_bytes() == b"older"
    source = ACTIONS[text][1]
    assert source is None or (desk.home / source).exists()


# Everything is checked again


def _swap_file(home):
    (home / "work" / "report.pdf").unlink()
    (home / "work" / "report.pdf").write_bytes(b"%PDF original")


def _swap_target(home):
    (home / "archive").rename(home / "elsewhere" / "archive")
    (home / "archive").mkdir()


def _swap_source_folder(home):
    (home / "work").rename(home / "elsewhere" / "work")
    (home / "work").mkdir()
    (home / "work" / "report.pdf").write_bytes(b"%PDF original")


SWAPS = {
    "content": lambda home: (home / "work" / "report.pdf").write_bytes(b"%PDF 0riginal"),
    "file": _swap_file,
    "gone": lambda home: (home / "work" / "report.pdf").unlink(),
    "target folder": _swap_target,
    "source folder": _swap_source_folder,
}


@pytest.mark.parametrize("swap", SWAPS)
def test_a_change_during_the_approval_stops_a_move(desk, swap):
    task, _ = waiting(desk, "move report.pdf to Archive")
    SWAPS[swap](desk.home)
    before = tree(desk.home)
    desk.decide("approve")
    seen = desk.until(task, "done", "failed", "unclear")
    assert seen["state"] == "failed", seen
    assert tree(desk.home) == before


@pytest.mark.parametrize("what", ["new file", "changed file"])
def test_a_change_inside_a_folder_during_the_approval_counts(desk, what):
    task, _ = waiting(desk, "move Work/Drafts to Archive")
    deep = desk.home / "work" / "Drafts" / "deep"
    (deep / ("b.txt" if what == "new file" else "a.zip")).write_bytes(b"changed")
    desk.decide("approve")
    seen = desk.until(task, "done", "failed", "unclear")
    assert (seen["state"], seen["code"]) == ("failed", "CHANGED_SINCE"), seen
    assert deep.is_dir()


def test_a_new_setting_during_the_approval_takes_the_permission_away(desk):
    before = tree(desk.home)
    task, _ = waiting(desk, "move report.pdf to Archive")
    desk.settings(change=False)
    assert desk.until(task, "failed", "done")["state"] == "failed"
    assert tree(desk.home) == before


def test_a_file_that_is_in_use_is_refused_clearly(desk):
    path = desk.home / "work" / "report.pdf"
    with path.open("rb"):
        answer = desk.ask("move report.pdf to Archive")
        assert (answer["state"], answer["code"]) == ("answer", "IN_USE")
    task, _ = waiting(desk, "move report.pdf to Archive")
    with path.open("rb"):
        desk.decide("approve")
        seen = desk.until(task, "done", "failed", "unclear")
    assert (seen["state"], seen["code"]) == ("failed", "IN_USE")
    assert path.exists() and not (desk.home / "archive" / "report.pdf").exists()


def test_a_folder_with_an_open_file_stays(desk):
    task, _ = waiting(desk, "move Work/Drafts to Archive")
    with (desk.home / "work" / "Drafts" / "deep" / "a.zip").open("rb"):
        desk.decide("approve")
        seen = desk.until(task, "done", "failed", "unclear")
    assert seen["state"] == "failed", seen
    assert (desk.home / "work" / "Drafts" / "deep" / "a.zip").read_bytes() == b"a"


# Places and limits


def test_the_right_to_open_is_not_the_right_to_change(desk):
    before = tree(desk.home)
    assert desk.ask("open seen.pdf")["state"] in {"working", "done"}
    desk.windows.started = 0
    sleep(0.5)
    desk.windows.started = 0
    for text in (
        "move Shown/seen.pdf to Archive",
        "move report.pdf to Shown",
        "rename seen.pdf to b.pdf",
        "create folder x in Shown",
    ):
        answer = desk.ask(text)
        assert (answer["state"], answer["code"]) == ("answer", "NOT_CHANGEABLE"), answer
        assert "May be changed" in answer["text"]
    assert tree(desk.home) == before


@pytest.mark.parametrize(
    "text",
    [
        "move Work/Private/x.pdf to Archive",
        "move Private/x.pdf to Archive",
        "move report.pdf to Work/Private",
        "move report.pdf to Work/Private/deep",
        "rename Work/Private/x.pdf to y.pdf",
        "create folder new in Work/Private",
    ],
)
def test_a_folder_without_the_tick_inside_one_with_it_is_not_changed(desk, text):
    (desk.home / "work" / "Private" / "deep").mkdir(parents=True)
    (desk.home / "work" / "Private" / "x.pdf").write_bytes(b"x")
    current = desk.http.get("/api/v1/computer", headers=desk.browser).json()["folders"]
    line = {"name": "Private", "path": str(desk.home / "work" / "Private"), "change": False}
    desk.settings(folders=[*current, line])
    before = tree(desk.home)
    answer = desk.ask(text)
    assert (answer["state"], answer["code"]) == ("answer", "NOT_CHANGEABLE"), answer
    desk.settings(folders=[*current, {**line, "change": True}])
    assert approved(desk, text)["state"] == "done"
    assert tree(desk.home) != before


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("move Work/Other/x.pdf to Archive", "NOT_CHANGEABLE"),
        ("move report.pdf to Work/Other/deep", "NOT_CHANGEABLE"),
        ("create folder new in Work/Other", "NOT_CHANGEABLE"),
        ("move Work/Other to Archive", "CONTAINS_ALLOWED"),
        ("rename Work/Outer to New", "CONTAINS_ALLOWED"),
    ],
)
def test_a_folder_without_the_tick_stays_protected_under_a_new_name(desk, text, code):
    work = desk.home / "work"
    for name in ("Private", "Outer/Inner"):
        (work / name / "deep").mkdir(parents=True)
    (work / "Private" / "x.pdf").write_bytes(b"x")
    current = desk.http.get("/api/v1/computer", headers=desk.browser).json()["folders"]
    lines = [
        {"name": "Private", "path": str(work / "Private"), "change": False},
        {"name": "Inner", "path": str(work / "Outer" / "Inner"), "change": False},
    ]
    desk.settings(folders=[*current, *lines])
    (work / "Private").rename(work / "Other")
    (work / "Outer" / "Inner").rename(work / "Outer" / "Changed")
    before = tree(desk.home)
    answer = desk.ask(text)
    assert (answer["state"], answer["code"]) == ("answer", code), answer
    assert tree(desk.home) == before


def test_the_real_place_is_checked_and_not_only_the_written_path(desk, monkeypatch):
    """With "subst" a drive letter can hide that a folder is below a protected one."""
    before = tree(desk.home)
    monkeypatch.setattr(files, "_NO_FOLDER", files._NO_FOLDER | {"home"})
    for text in ACTIONS:
        assert desk.ask(text)["code"] == "PLACE_PROTECTED"
    assert tree(desk.home) == before


def test_the_switch_is_needed_too(desk):
    desk.settings(change=False)
    answer = desk.ask("move report.pdf to Archive")
    assert (answer["state"], answer["code"]) == ("answer", "GROUP_OFF")


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("rename report.pdf to report.exe", "ENDING_CHANGED"),
        ("rename report.pdf to report", "ENDING_CHANGED"),
        ("rename report.pdf to Report.pdf", "SAME_NAME"),
        ("move report.pdf to Work", "SAME_PLACE"),
        ("move Work/Drafts to Work/Drafts/deep", "INTO_ITSELF"),
        ("move Work/Drafts to Work/Drafts", "INTO_ITSELF"),
        ("move tool.exe to Archive", "FILE_TYPE_DENIED"),
        ("rename tool.exe to tool2.exe", "FILE_TYPE_DENIED"),
        ("create folder AppData2 in Work/Windows", "PLACE_PROTECTED"),
        ("create folder Windows in Work", "PLACE_PROTECTED"),
        ("move Work/secretive to Archive", "PRIVATE_INSIDE"),
        ("move Work/many to Archive", "TOO_MANY_ENTRIES"),
        ("move Work/linked to Archive", "LINK_REFUSED"),
        ("move Work/link to Archive", "LINK_REFUSED"),
        ("create folder x in Work/link", "LINK_REFUSED"),
        ("move twice.pdf to Archive", "LINK_REFUSED"),
        ("rename cloud.pdf to c.pdf", "CLOUD_ONLY"),
        ("move Work/Drafts to Archive/deep", "PLACE_NOT_FOUND"),
        ("move Work/outer to Archive", "CONTAINS_ALLOWED"),
        ("rename Work/outer to other", "CONTAINS_ALLOWED"),
        ("rename Work/outer/inner to other", "CONTAINS_ALLOWED"),
        ("create folder " + "x" * 120 + " in Work/" + "y" * 100, "PATH_TOO_LONG"),
    ],
)
def test_limits(desk, monkeypatch, text, code):
    work = desk.home / "work"
    (work / "tool.exe").write_bytes(b"MZ")
    (work / "Windows").mkdir()
    (work / ("y" * 100)).mkdir()
    (work / "secretive").mkdir()
    (work / "secretive" / ".env").write_bytes(b"x")
    (work / "linked").mkdir()
    _winapi.CreateJunction(str(desk.home / "elsewhere"), str(work / "linked" / "out"))
    _winapi.CreateJunction(str(desk.home / "elsewhere"), str(work / "link"))
    (work / "twice.pdf").write_bytes(b"x")
    os.link(work / "twice.pdf", desk.home / "elsewhere" / "other name.pdf")
    (work / "cloud.pdf").write_bytes(b"x")
    ctypes.windll.kernel32.SetFileAttributesW(str(work / "cloud.pdf"), 0x1000)
    (work / "outer" / "inner").mkdir(parents=True)
    current = desk.http.get("/api/v1/computer", headers=desk.browser).json()["folders"]
    inner = {"name": "Inner", "path": str(work / "outer" / "inner"), "change": False}
    desk.settings(folders=[*current, inner])
    (work / "many").mkdir()
    if "many" in text:
        for number in range(501):
            (work / "many" / str(number)).touch()
    before = tree(work)
    answer = desk.ask(text)
    assert (answer["state"], answer["code"]) == ("answer", code), answer
    assert tree(work) == before and desk.approvals() == []


def test_a_folder_with_500_entries_moves(desk):
    (desk.home / "work" / "many").mkdir()
    for number in range(500):
        (desk.home / "work" / "many" / str(number)).touch()
    assert approved(desk, "move Work/many to Archive")["state"] == "done"
    assert len(list((desk.home / "archive" / "many").iterdir())) == 500


def test_a_strange_date_is_refused_clearly(desk):
    handle = os.open(desk.home / "work" / "report.pdf", os.O_RDWR)
    try:
        far = ctypes.c_int64(9_000_000_000_000_000_000)
        native = ctypes.c_void_p(msvcrt.get_osfhandle(handle))
        assert ctypes.windll.kernel32.SetFileTime(native, None, None, ctypes.byref(far))
    finally:
        os.close(handle)
    assert desk.ask("move report.pdf to Archive")["code"] == "DATE_NOT_USABLE"


def test_a_name_with_other_letters_is_not_taken_for_a_plain_one(desk):
    (desk.home / "work" / "stra\u00dfe.pdf").write_bytes(b"other")
    before = tree(desk.home)
    assert desk.ask("move strasse.pdf to Archive")["code"] == "FILE_NOT_FOUND"
    (desk.home / "work" / "strasse.pdf").write_bytes(b"right")
    assert approved(desk, "move strasse.pdf to Archive")["state"] == "done"
    assert (desk.home / "archive" / "strasse.pdf").read_bytes() == b"right"
    assert (desk.home / "work" / "stra\u00dfe.pdf").read_bytes() == b"other" and before


def test_a_long_path_inside_a_folder_counts(desk):
    deep = desk.home / "work" / "long" / ("a" * 60)
    deep.mkdir(parents=True)
    room = 236 - len(str(deep)) - 1
    (deep / ("b" * room)).touch()
    (desk.home / "archive" / ("c" * 20)).mkdir()
    answer = desk.ask("move Work/long to Archive/" + "c" * 20)
    assert (answer["state"], answer["code"]) == ("answer", "PATH_TOO_LONG"), answer


def test_a_folder_from_settings_that_was_exchanged_says_so(desk):
    (desk.home / "work").rename(desk.home / "elsewhere" / "work")
    (desk.home / "work").mkdir()
    answer = desk.ask("create folder x in Work")
    assert "add it again" in answer["text"], answer


def _settings(tmp_path, home, *names) -> ComputerSettings:
    from ai_assistant.computer.settings import NamedPath, SettingsChange

    store = SettingsStore(tmp_path / "s.json")
    return store.prepare(
        SettingsChange(
            revision=0,
            open=False,
            power=False,
            change=True,
            sites=[],
            programs=[],
            folders=[NamedPath(name=name, path=str(home / name), change=True) for name in names],
        )
    )


@pytest.mark.parametrize("protected", ["work/Drafts", "work/Drafts/deep", "work", ""])
def test_the_folders_of_studio_are_never_touched(tmp_path, monkeypatch, protected):
    """It is Studio's folder, it contains it, or it lies in it."""
    home = folders(tmp_path, monkeypatch)
    allowed = _settings(tmp_path, home, "work", "archive")
    work, archive = allowed.folders
    guarded = Changes([home / protected, home / "missing"])
    change = MoveItem(work, "Drafts", archive, "")
    with (
        pytest.raises(Denied, match="PLACE_PROTECTED"),
        guarded.prepared(change, allowed),
    ):
        pass
    with Changes([home / "elsewhere"]).prepared(change, allowed) as ready:
        assert ready.shown["entries"] == 2


def test_studio_protects_its_program_and_its_data(desk, tmp_path):
    protected = desk.services.computer.protected
    assert tmp_path / "data" in protected
    root = next(item for item in protected if (item / "pyproject.toml").is_file())
    assert (root / "src" / "ai_assistant").is_dir()
    assert desk.services._workspace_root in protected
    paths = resolve_project_paths(verify_filesystem=False)
    assert {paths.credentials_dir, paths.models_dir, paths.temp_dir} <= set(protected)


def test_another_drive_is_refused(tmp_path, monkeypatch):
    from dataclasses import replace

    home = folders(tmp_path, monkeypatch)
    allowed = _settings(tmp_path, home, "work", "archive")
    real = Handles.place

    @contextmanager
    def elsewhere(self, root, *more):
        with real(self, root, *more) as held:
            if root.name == "archive":
                held = replace(held, identity=replace(held.identity, volume=1))
            yield held

    monkeypatch.setattr(Handles, "place", elsewhere)
    change = MoveItem(allowed.folders[0], "report.pdf", allowed.folders[1], "")
    with pytest.raises(Denied, match="OTHER_DRIVE"), Changes().prepared(change, allowed):
        pass


def test_a_folder_that_is_too_wide_is_never_changed(tmp_path, monkeypatch):
    home = folders(tmp_path, monkeypatch)
    allowed = _settings(tmp_path, home, "work")
    monkeypatch.setattr(files, "too_wide", lambda path: True)
    change = RenameItem(allowed.folders[0], "report.pdf", "b.pdf")
    with pytest.raises(Denied, match="FOLDER_TOO_WIDE"), Changes().prepared(change, allowed):
        pass


def test_studio_as_administrator_changes_nothing(desk, monkeypatch):
    before = tree(desk.home)
    monkeypatch.setattr(changes_module, "_administrator", lambda: True)
    assert desk.ask("move report.pdf to Archive")["code"] == "STUDIO_IS_ADMINISTRATOR"
    assert tree(desk.home) == before


# Emergency Stop


def test_emergency_stop_prevents_every_new_change(desk):
    before = tree(desk.home)
    desk.stop()
    for text in ACTIONS:
        reply = desk.http.post(
            "/api/v1/computer/commands",
            headers={**desk.browser, "Idempotency-Key": str(uuid4())},
            json={"text": text},
        )
        assert reply.status_code == 409 or reply.json()["code"] == "STOP_ACTIVE", reply.text
    assert desk.rows("SELECT id FROM tasks") == [] and tree(desk.home) == before
    desk.reset()
    assert approved(desk, "move report.pdf to Archive")["state"] == "done"


def test_stop_takes_a_waiting_approval_away(desk):
    before = tree(desk.home)
    task, _ = waiting(desk, "move report.pdf to Archive")
    desk.stop()
    assert desk.until(task, "failed", "done", "unclear")["state"] == "failed"
    assert desk.approvals() == []
    desk.reset()
    sleep(0.3)
    assert tree(desk.home) == before


@pytest.mark.parametrize("text", ACTIONS)
def test_stop_before_the_marked_moment(desk, monkeypatch, text):
    before = tree(desk.home)
    reached, go = Event(), Event()
    real = Changes.prepared

    @contextmanager
    def slow(self, *args):
        with real(self, *args) as ready:
            reached.set()
            go.wait(20)
            yield ready

    task, _ = waiting(desk, text)
    monkeypatch.setattr(Changes, "prepared", slow)
    desk.decide("approve")
    assert reached.wait(10)
    desk.stop()
    go.set()
    seen = desk.until(task, "done", "failed", "unclear")
    assert (seen["state"], seen["code"]) == ("failed", "STOPPED"), seen
    sleep(0.2)
    assert tree(desk.home) == before
    desk.reset()


@pytest.mark.parametrize("text", ACTIONS)
@pytest.mark.parametrize("taken", [False, True])
def test_stop_after_the_marked_moment_tells_what_was_seen(desk, monkeypatch, text, taken):
    reached, go = Event(), Event()
    target = desk.home / ACTIONS[text][2]

    def happens():
        reached.set()
        assert go.wait(20)
        if taken:
            target.write_bytes(b"older")

    task, _ = waiting(desk, text)
    with at_the_last_moment(monkeypatch, happens):
        desk.decide("approve")
        assert reached.wait(10)
        desk.stop()
        go.set()
        seen = desk.until(task, "done", "failed", "unclear")
    if taken:
        assert (seen["state"], seen["code"]) == ("failed", "NAME_TAKEN"), seen
        assert target.read_bytes() == b"older"
        outcome = "effect_absent"
    else:
        assert seen["state"] == "done" and target.exists(), seen
        outcome = "effect_present"
    computer = desk.services.computer
    (run,) = computer._runs.values()
    from ai_assistant.storage.repositories import TaskRecords

    attempt = desk.services._database.read(lambda c: TaskRecords(c).attempt(run.attempt))
    assert computer._effect(attempt, None).outcome == outcome
    desk.reset()


def test_an_unclear_result_is_not_repeated(desk, monkeypatch):
    calls = []

    def strange(self, *args):
        calls.append(args)
        raise RuntimeError("simulated")

    monkeypatch.setattr(Handles, "rename", strange)
    seen = approved(desk, "move report.pdf to Archive")
    assert seen["state"] == "unclear", seen
    # Studio looks and says what is there. It does not decide that nothing happened.
    assert "Work/report.pdf is there" in seen["text"]
    assert "Archive/report.pdf is not there" in seen["text"]
    sleep(1)
    assert len(calls) == 1


# Two requests at once, and a restart


@pytest.mark.parametrize("seconds", [0, 0.5])
def test_the_same_request_twice_is_one_change(desk, monkeypatch, seconds):
    """Also if both look at the file at the same time: Studio is not "another program"."""
    real = Changes.prepared

    @contextmanager
    def slow(self, *args):
        with real(self, *args) as ready:
            sleep(seconds)
            yield ready

    monkeypatch.setattr(Changes, "prepared", slow)
    key = str(uuid4())
    results = []
    start = Barrier(2)

    def ask():
        start.wait(10)
        results.append(desk.ask("move report.pdf to Archive", key=key)["task_id"])

    threads = [Thread(target=ask) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(20)
    assert len(results) == 2 and len(set(results)) == 1 and results[0]
    desk.until(results[0], "approval")
    assert len(desk.approvals()) == 1
    desk.decide("approve")
    desk.until(results[0], "done")
    assert desk.ask("move report.pdf to Archive", key=key)["state"] == "done"


def test_two_different_changes_at_once_leave_one(desk):
    results = []
    start = Barrier(2)

    def ask(text):
        start.wait(10)
        results.append(desk.ask(text))

    texts = ("move report.pdf to Archive", "rename report.pdf to b.pdf")
    threads = [Thread(target=ask, args=(text,)) for text in texts]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(20)
    assert sorted(bool(item["task_id"]) for item in results) == [False, True]
    assert next(item for item in results if not item["task_id"])["code"] == "ONE_AT_A_TIME"


@pytest.mark.parametrize("moment", ["approval", "intent", "launched"])
def test_a_restart_repeats_nothing_and_says_what_is_there(tmp_path, monkeypatch, moment):
    home = folders(tmp_path, monkeypatch)
    with Database.open() as database:
        with changing(tmp_path, monkeypatch, database=database, home=home) as first:
            from computer_change_fixture import allow

            allow(first)
            task, _ = waiting(first, "move report.pdf to Archive")
            if moment != "approval":
                monkeypatch.setattr(first.services.worker, "tick", _idle)
                sleep(0.3)
        if moment != "approval":
            database.write(lambda c: c.execute("UPDATE approvals SET status='CONSUMED'"))
            database.write(lambda c: _as_if_running(c, UUID(task), moment))
        if moment == "launched":  # As if the change happened directly before the end.
            (home / "work" / "report.pdf").rename(home / "archive" / "report.pdf")
        before = tree(home)
        database.execution_gate.closing = False
        with changing(tmp_path, monkeypatch, database=database, home=home) as second:
            seen = second.until(task, "failed", "unclear")
            assert seen["state"] == ("failed" if moment == "approval" else "unclear"), seen
            if moment == "launched":
                assert "Archive/report.pdf is there" in seen["text"]
                assert "Work/report.pdf is not there" in seen["text"]
            sleep(0.5)
            assert tree(home) == before


# Who may ask


def test_a_model_or_a_plan_cannot_ask_even_with_perfect_arguments(desk):
    task_id, item = waiting(desk, "move report.pdf to Archive")
    ((owner,),) = desk.rows(f"SELECT owner_id FROM tasks WHERE id='{task_id}'")
    task, _ = desk.services._tasks.detail(owner, UUID(task_id))
    proposal = ToolProposal(call_id="1", name="computer_move", arguments=item["reviewed_args"])
    with pytest.raises(Denied, match="CAPABILITY_DISABLED"):
        desk.services.worker._plan_steps(task, (proposal,))


def test_the_command_line_and_a_page_without_sign_in_are_refused(desk):
    before = tree(desk.home)
    desk.ask("move report.pdf to Archive", headers=NATIVE, status=403)
    assert desk.approvals() == [] and tree(desk.home) == before


def test_every_change_is_r3_and_r2_stays_refused(desk):
    from dataclasses import replace

    from ai_assistant.tools.policy import Policy
    from ai_assistant.tools.registry import ToolRegistry

    named = {tool.name: tool for tool in TOOLS}
    assert set(CHANGES) == {
        "computer_copy",
        "computer_create_folder",
        "computer_move",
        "computer_rename",
        "computer_undo",
    }
    assert {named[name].risk for name in CHANGES} == {"R3"}
    assert {named[name].boundary for name in CHANGES} == {"computer"}
    task_id, _ = waiting(desk, "move report.pdf to Archive")
    ((owner,),) = desk.rows(f"SELECT owner_id FROM tasks WHERE id='{task_id}'")
    task, (step,) = desk.services._tasks.detail(owner, UUID(task_id))
    scope, permission = desk.services.computer.evidence(task, step)
    now = desk.clock.now()
    ask = {"owner": owner, "now": now, "stopped": False, "scope": scope, "permission": permission}
    right = Policy(ToolRegistry(TOOLS)).evaluate(task, step, **ask)
    assert right.result == "approval_required"
    lower = Policy(ToolRegistry((replace(named["computer_move"], risk="R2"),)))
    refused = lower.evaluate(task, step.model_copy(update={"risk": "R2"}), **ask)
    assert (refused.result, refused.code) == ("deny", "CAPABILITY_DISABLED")


@pytest.mark.parametrize(
    "text",
    [
        "delete report.pdf",
        "whatsapp Sara: I am late",
    ],
)
def test_what_is_not_built_says_so_and_does_nothing(desk, text):
    before = tree(desk.home)
    answer = desk.ask(text)
    assert (answer["state"], answer["code"], answer["task_id"]) == ("answer", "NOT_YET", None)
    assert "not available yet" in answer["text"]
    assert tree(desk.home) == before
    assert desk.rows("SELECT id FROM tasks") == []
