"""Computer control with a simulated Windows adapter (ADR-0018)."""

import json
import os
import subprocess
import sys
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from threading import Event, Thread
from time import monotonic, sleep
from uuid import UUID, uuid4

import pytest
from computer_fixture import BROWSER, NATIVE, TOKEN, home_folder, program, studio, version

from ai_assistant.computer import control as control_module
from ai_assistant.computer.contracts import TOOLS
from ai_assistant.computer.files import Files, forbidden_program, local_parts
from ai_assistant.computer.settings import ComputerSettings, SettingsStore
from ai_assistant.computer.windows import Job, SimulatedComputer, WindowsComputer, production
from ai_assistant.config import ConfigurationError, Settings
from ai_assistant.storage.database import Database
from ai_assistant.storage.repositories import TaskRecords
from ai_assistant.tools.registry import Denied


@pytest.fixture
def desk(tmp_path, monkeypatch):
    with studio(tmp_path, monkeypatch) as made:
        yield made


# Success


DIRECT = {
    "open youtube": ("url", "https://www.youtube.com/", "Windows accepted it: open YouTube."),
    "search youtube for a b&c": (
        "url",
        "https://www.youtube.com/results?search_query=a%20b%26c",
        "Windows accepted it: search YouTube for a b&c.",
    ),
    "open painter": ("program", "apps/painter.exe", "Windows started Painter."),
    "open Report.pdf": (
        "file",
        "docs/report.pdf",
        "Windows accepted it: open Documents/Report.pdf.",
    ),
    "lock the laptop": ("lock", "", "The laptop was locked."),
}


@pytest.mark.parametrize("text", DIRECT)
def test_a_typed_command_runs_once_without_approval(desk, text):
    kind, target, told = DIRECT[text]
    seen = desk.finish(text)
    assert (seen["state"], seen["text"]) == ("done", told)
    if kind in {"program", "file"}:
        target = str(desk.home / target)
    assert desk.windows.jobs == [Job(kind, target)]
    assert desk.windows.started == desk.windows.ended == 1
    assert desk.approvals() == []
    assert {"execution_intent", "execution_started", "verification_verified"} <= set(desk.events())
    assert desk.services.computer._grants == {}


ASKING = {
    "open https://docs.python.org/3/": Job("url", "https://docs.python.org/3/"),
    "put the laptop to sleep": Job("sleep"),
}


@pytest.mark.parametrize("text", ASKING)
def test_another_website_and_sleep_always_ask(desk, text):
    begun = desk.ask(text)
    waiting = desk.until(begun["task_id"], "approval")
    assert desk.windows.started == 0
    (item,) = desk.approvals()
    assert waiting["approval_id"] == item["approval_id"] and item["risk"] == "R3"
    if "https" in text:
        assert item["reviewed_args"]["url"] == "https://docs.python.org/3/"
    else:
        assert item["reviewed_args"]["still_running"] == ["nothing"]
        assert "phone cannot reach" in item["reviewed_args"]["phone"]
    desk.decide("approve")
    seen = desk.until(begun["task_id"], "done", "failed", "unclear")
    assert seen["state"] == "done"
    assert desk.windows.jobs == [ASKING[text]]


@pytest.mark.parametrize("text", ASKING)
def test_a_rejected_action_does_nothing(desk, text):
    begun = desk.ask(text)
    desk.until(begun["task_id"], "approval")
    desk.decide("reject")
    seen = desk.until(begun["task_id"], "failed")
    assert "You rejected it" in seen["text"]
    assert desk.windows.started == 0


def test_accepted_is_never_called_opened(desk):
    desk.windows.answer = {"state": "accepted"}
    for text in ("open painter", "lock the laptop"):
        assert desk.finish(text)["text"].startswith("Windows accepted it: ")


def test_the_laptop_clock_jumps_while_it_sleeps(desk):
    desk.windows.release.clear()
    begun = desk.ask("put the laptop to sleep")
    desk.until(begun["task_id"], "approval")
    desk.decide("approve")
    assert desk.windows.sent.wait(5)
    desk.clock.ahead = timedelta(hours=9)
    desk.windows.release.set()
    seen = desk.until(begun["task_id"], "done", "failed", "unclear")
    assert seen["text"] == "The laptop was asleep and is awake again."
    assert len(desk.windows.jobs) == 1


# Refusal, unclear answers and the time limit


@pytest.mark.parametrize("text", DIRECT)
def test_windows_refuses(desk, text):
    desk.windows.answer = {"state": "refused", "code": "ACCESS_DENIED"}
    seen = desk.finish(text)
    assert seen["state"] == "failed" and "Windows did not allow it." in seen["text"]
    assert len(desk.windows.jobs) == 1


@pytest.mark.parametrize(
    "answer",
    [{}, {"state": "opened"}, {"state": "slept"}, {"state": "refused", "code": "<b>"}, {"x": "y"}],
)
def test_a_strange_answer_is_unclear_and_is_not_repeated(desk, answer):
    desk.windows.answer = answer
    seen = desk.finish("lock the laptop")
    assert seen["state"] == "unclear"
    sleep(0.5)
    assert len(desk.windows.jobs) == 1
    # It is settled as "may have happened", so Emergency Stop can be used and reset as always.
    desk.stop()
    desk.reset()
    desk.windows.answer = None
    assert desk.finish("lock the laptop")["state"] == "done"


@pytest.mark.parametrize("text", DIRECT)
def test_the_time_limit_ends_the_helper(desk, monkeypatch, text):
    monkeypatch.setattr(control_module, "_HELPER_SECONDS", 0.1)
    desk.windows.release.clear()
    seen = desk.finish(text)
    assert seen["state"] == "unclear" and "do not try it again" in seen["text"]
    assert len(desk.windows.jobs) == 1 and desk.windows.ended >= 1
    assert not desk.services.gate.failed


def test_a_helper_that_cannot_start_or_take_the_job(desk):
    desk.windows.fail_begin = True
    assert desk.finish("open youtube")["code"] == "NOT_STARTED"
    desk.windows.fail_begin, desk.windows.fail_send = False, True
    assert desk.finish("open youtube")["state"] == "unclear"
    assert desk.windows.jobs == []


def test_a_helper_that_does_not_end_closes_the_whole_execution(desk, monkeypatch):
    monkeypatch.setattr(control_module, "_GRACE_SECONDS", 0.2)
    desk.windows.stuck = True
    begun = desk.ask("lock the laptop")
    desk.until(begun["task_id"], "unclear", "failed")
    assert desk.services.gate.failed
    desk.ask("open youtube", status=503)
    assert len(desk.windows.jobs) == 1


# Emergency Stop


def test_after_emergency_stop_nothing_starts(desk):
    desk.stop()
    for text in (*DIRECT, *ASKING):
        assert desk.ask(text)["code"] == "STOP_ACTIVE"
    assert desk.windows.started == 0 and desk.rows("SELECT id FROM tasks") == []
    desk.reset()
    assert desk.finish("lock the laptop")["state"] == "done"


@pytest.mark.parametrize("text", DIRECT)
def test_stop_before_the_job_is_handed_over(desk, text):
    desk.windows.release_begin.clear()
    begun = desk.ask(text)
    assert desk.windows.prepared.wait(5)
    desk.stop()
    desk.windows.release_begin.set()
    seen = desk.until(begun["task_id"], "failed", "unclear")
    assert seen["state"] == "failed" and "Stopped before it began" in seen["text"]
    assert desk.windows.jobs == []
    limit = monotonic() + 5
    while desk.services.gate.count() and monotonic() < limit:
        sleep(0.02)
    desk.reset()


@pytest.mark.parametrize("text", [*DIRECT, *ASKING])
def test_stop_while_windows_works_is_unclear(desk, text):
    desk.windows.release.clear()
    begun = desk.ask(text)
    if text in ASKING:
        desk.until(begun["task_id"], "approval")
        desk.decide("approve")
    assert desk.windows.sent.wait(5)
    desk.stop()
    seen = desk.until(begun["task_id"], "failed", "unclear")
    assert seen["state"] == "unclear"
    desk.windows.release.set()
    sleep(0.3)
    assert len(desk.windows.jobs) == 1
    desk.reset()


class SlowFiles(Files):
    """A very large program: its check goes on until the test lets it end."""

    def __init__(self, begun: Event, end: Event) -> None:
        super().__init__()
        self.begun, self.end = begun, end

    @contextmanager
    def program(self, path, expected=None):
        with super().program(path, expected) as held:
            self.begun.set()
            assert self.end.wait(30)
            yield held


def test_stop_during_a_long_check_leaves_studio_usable(desk, monkeypatch):
    monkeypatch.setattr(control_module, "_GRACE_SECONDS", 0.3)
    begun, end, first = Event(), Event(), []

    def files():
        if not first:  # The check of the words. The one before the start is slow.
            first.append(True)
            return Files()
        return SlowFiles(begun, end)

    monkeypatch.setattr(desk.services.computer, "_files", files)
    asked = desk.ask("open painter")
    assert begun.wait(5)
    desk.stop()
    seen = desk.until(asked["task_id"], "failed", "unclear")
    assert seen["state"] == "failed" and "Stopped before it began" in seen["text"]
    limit = monotonic() + 5
    while desk.services.gate.count() and monotonic() < limit:
        sleep(0.02)
    assert not desk.services.gate.failed
    desk.reset()
    end.set()
    sleep(0.2)
    assert desk.windows.jobs == []
    assert desk.finish("lock the laptop")["state"] == "done"


@pytest.mark.parametrize("what", ["command", "command, then reset", "settings"])
def test_emergency_stop_does_not_wait_for_a_large_program(desk, monkeypatch, what):
    begun, end, answers = Event(), Event(), []
    slow = lambda: SlowFiles(begun, end)  # noqa: E731
    if what != "settings":
        monkeypatch.setattr(desk.services.computer, "_files", slow)
        work = Thread(target=lambda: answers.append(desk.ask("open painter")["code"]))
    else:
        (desk.home / "apps" / "other.exe").write_bytes(program())
        monkeypatch.setattr(desk.services.computer.store, "_files", slow)
        entry = {"name": "Other", "path": str(desk.home / "apps" / "other.exe")}
        work = Thread(target=lambda: answers.append(desk.settings(programs=[entry])["revision"]))
    work.start()
    try:
        assert begun.wait(5)
        before = monotonic()
        desk.stop()
        assert monotonic() - before < 2 and answers == []
        if "reset" in what:
            desk.reset()
    finally:
        end.set()
        work.join()
    assert answers == [2 if what == "settings" else "STOP_ACTIVE"]
    assert desk.windows.started == 0


def test_a_large_program_is_searched_completely(tmp_path):
    from ai_assistant.computer import files

    for at in (files._PART - 20, files._PART + files._OVERLAP - 20, 2 * files._PART + 5):
        data = program()
        data += bytes(at - len(data)) + version("PowerShell.EXE") + bytes(files._PART)
        (tmp_path / "a.exe").write_bytes(data)
        with pytest.raises(Denied, match="PROGRAM_FORBIDDEN"):
            with Files().program(str(tmp_path / "a.exe")):
                pass


def test_stop_takes_away_a_waiting_approval(desk):
    begun = desk.ask("put the laptop to sleep")
    desk.until(begun["task_id"], "approval")
    desk.stop()
    assert desk.until(begun["task_id"], "failed")["code"] == "STOPPED"
    assert desk.approvals() == [] and desk.windows.started == 0


# Twice, and a restart


@pytest.mark.parametrize("text", DIRECT)
def test_the_same_request_twice_runs_once(desk, text):
    key = str(uuid4())
    first = desk.ask(text, key=key)
    desk.until(first["task_id"], "done")
    again = desk.ask(text, key=key)
    assert again["task_id"] == first["task_id"] and again["state"] == "done"
    assert len(desk.windows.jobs) == 1
    desk.ask("lock my computer", key=key, status=409)


def test_two_presses_at_the_same_moment(desk):
    desk.windows.release.clear()
    answers = []
    presses = [Thread(target=lambda: answers.append(desk.ask("lock the laptop"))) for _ in range(6)]
    for press in presses:
        press.start()
    for press in presses:
        press.join()
    begun = [item for item in answers if item["task_id"]]
    assert len(begun) == 1
    assert {item["code"] for item in answers if not item["task_id"]} == {"ONE_AT_A_TIME"}
    desk.windows.release.set()
    desk.until(begun[0]["task_id"], "done")
    assert len(desk.windows.jobs) == 1


def test_the_same_request_at_the_same_moment_is_one_action(desk):
    desk.windows.release.clear()
    key, answers = str(uuid4()), []
    presses = [
        Thread(target=lambda: answers.append(desk.ask("lock the laptop", key=key)))
        for _ in range(6)
    ]
    for press in presses:
        press.start()
    for press in presses:
        press.join()
    assert len(answers) == 6 and len({item["task_id"] for item in answers}) == 1
    assert answers[0]["task_id"]
    desk.windows.release.set()
    desk.until(answers[0]["task_id"], "done")
    assert len(desk.windows.jobs) == 1


def test_a_lost_answer_is_found_again_after_the_switches_are_off(desk):
    key = str(uuid4())
    begun = desk.ask("lock the laptop", key=key)
    desk.until(begun["task_id"], "done")
    desk.settings(open=False, power=False)
    again = desk.ask("lock the laptop", key=key)
    assert (again["state"], again["task_id"]) == ("done", begun["task_id"])
    assert desk.ask("lock the laptop")["state"] == "not_a_command"
    assert len(desk.windows.jobs) == 1


def test_a_settings_change_in_two_windows_is_saved_once(desk):
    from ai_assistant.computer.settings import SettingsChange, SettingsRefused

    store = desk.services.computer.store
    values = {"revision": 1, "sites": [], "programs": [], "folders": []}
    one = store.prepare(SettingsChange(open=True, power=False, **values))
    two = store.prepare(SettingsChange(open=False, power=True, **values))
    store.commit(one)
    with pytest.raises(SettingsRefused, match="SETTINGS_CHANGED"):
        store.commit(two)
    assert store.load() == (one, False)


def test_an_approved_action_cannot_be_approved_again(desk):
    begun = desk.ask("put the laptop to sleep")
    desk.until(begun["task_id"], "approval")
    (item,) = desk.approvals()
    desk.decide("approve")
    desk.until(begun["task_id"], "done")
    reply = desk.http.post(
        f"/api/v1/approvals/{item['approval_id']}/decision",
        headers=desk.browser,
        json={
            "decision": "approve",
            "expected_version": item["version"],
            "fingerprint": item["fingerprint"],
        },
    )
    assert reply.status_code == 409 and len(desk.windows.jobs) == 1


@pytest.mark.parametrize("moment", ["ready", "approval", "intent", "launched"])
def test_a_restart_in_the_middle_repeats_nothing(tmp_path, monkeypatch, moment):
    home = home_folder(tmp_path, monkeypatch)
    with Database.open() as database:
        with studio(tmp_path, monkeypatch, database=database, home=home) as first:
            text = "put the laptop to sleep" if moment == "approval" else "lock the laptop"
            if moment != "approval":
                # The worker never sees the task, as if Studio ended at this moment.
                monkeypatch.setattr(first.services.worker, "tick", _idle)
            begun = first.ask(text)
            if moment == "approval":
                first.until(begun["task_id"], "approval")
        task = UUID(begun["task_id"])
        if moment in {"intent", "launched"}:
            database.write(lambda c: _as_if_running(c, task, moment))
        database.execution_gate.closing = False
        windows = SimulatedComputer()
        with studio(
            tmp_path, monkeypatch, database=database, home=home, windows=windows, allow=False
        ) as second:
            seen = second.until(begun["task_id"], "failed", "unclear")
            assert seen["state"] == ("unclear" if moment in {"intent", "launched"} else "failed")
            sleep(0.5)
            assert windows.started == 0
            second.stop()
            second.reset()
            assert second.finish("lock the laptop")["state"] == "done"
            assert len(windows.jobs) == 1


async def _idle() -> float:
    return 5.0


def _as_if_running(connection, task_id: UUID, moment: str) -> None:
    from datetime import UTC, datetime

    from ai_assistant.storage.records import Attempt

    records = TaskRecords(connection)
    (step,) = records.steps(task_id)
    now = datetime.now(UTC)
    attempt = Attempt(
        id=uuid4(),
        step_id=step.id,
        attempt_no=1,
        fingerprint="a" * 64,
        created_at=now,
        updated_at=now,
    )
    records.create_attempt(attempt)
    if moment == "launched":
        records.save_attempt(
            attempt.model_copy(
                update={
                    "phase": "LAUNCHED",
                    "outcome": "STARTED",
                    "launch_evidence": {"fixture": step.tool_id, "in_process": True},
                }
            ),
            "INTENT",
        )
    status = "RUNNING" if moment == "launched" else "INTENT_PERSISTED"
    connection.execute("UPDATE task_steps SET status=? WHERE id=?", (status, str(step.id)))
    connection.execute("UPDATE tasks SET status='RUNNING' WHERE id=?", (str(task_id),))


# The permission


def test_the_permission_ends_within_a_minute(desk, monkeypatch):
    monkeypatch.setattr(desk.services.worker, "tick", _idle)
    sleep(0.3)
    begun = desk.ask("open youtube")
    (grant,) = desk.services.computer._grants.values()
    task, (step,) = desk.services._tasks.detail(grant.owner, grant.task)
    left = grant.expires_at - task.created_at
    assert timedelta(0) < left < timedelta(seconds=60)
    decide = desk.services.worker.approvals.evaluate
    assert decide(grant.owner, task.id, step.id, desk.clock.now()).result == "deny"  # QUEUED
    assert begun["state"] == "working"
    scope, permission = desk.services.computer.evidence(task, step)
    assert permission.arguments_digest == grant.arguments_digest and scope.boundary == "computer"


@pytest.mark.parametrize("change", ["arguments", "tool", "phone", "gone", "late"])
def test_a_changed_action_has_no_permission(desk, monkeypatch, change):
    desk.windows.release_begin.clear()
    worker = desk.services.worker
    real = worker.tick
    monkeypatch.setattr(worker, "tick", _idle)
    sleep(0.3)
    begun = desk.ask("open youtube")
    where = f"WHERE task_id='{begun['task_id']}'"
    write = desk.services._database.write
    if change == "arguments":
        evil = json.dumps({"site": "YouTube", "url": "https://evil.org/"})
        write(lambda c: c.execute(f"UPDATE task_steps SET arguments=? {where}", (evil,)))
    elif change == "tool":
        write(
            lambda c: c.execute(
                f"UPDATE task_steps SET tool_id='computer_open_address', risk='R3', "
                f'arguments=\'{{"url":"https://evil.org/"}}\' {where}'
            )
        )
    elif change == "phone":
        write(
            lambda c: c.execute(
                'UPDATE tasks SET evidence=\'{"phone_session":"phone:1:1"}\' WHERE id=?',
                (begun["task_id"],),
            )
        )
    elif change == "gone":
        desk.services.computer._grants.clear()
    else:
        desk.clock.ahead = timedelta(seconds=61)
    monkeypatch.setattr(worker, "tick", real)
    desk.services.gate.wake()
    assert desk.until(begun["task_id"], "failed")["state"] == "failed"
    assert desk.windows.started == 0


def test_saving_the_settings_takes_the_permission_away(desk):
    begun = desk.ask("open https://docs.python.org/3/")
    desk.until(begun["task_id"], "approval")
    desk.settings(open=False)
    assert desk.until(begun["task_id"], "failed")["code"] == "NOT_ALLOWED"
    assert desk.windows.started == 0


def test_a_setting_changed_at_the_last_moment_counts(desk):
    desk.windows.release_begin.clear()
    begun = desk.ask("open youtube")
    assert desk.windows.prepared.wait(5)
    desk.settings(open=False)
    desk.windows.release_begin.set()
    assert desk.until(begun["task_id"], "failed")["code"] == "SETTINGS_CHANGED"
    assert desk.windows.jobs == []


def _at_the_last_check(desk, monkeypatch, text, left) -> str:
    """The check before the start goes on until the permission has only ``left`` to live."""
    desk.windows.release_begin.clear()
    begun = desk.ask(text)
    if text in ASKING:
        desk.until(begun["task_id"], "approval")
        desk.decide("approve")
    assert desk.windows.prepared.wait(5)
    (run,) = desk.services.computer._runs.values()
    now = run.grant.expires_at - left
    monkeypatch.setattr(desk.services.computer, "_clock", lambda: now)
    return begun["task_id"]


@pytest.mark.parametrize("left", [timedelta(0), timedelta(seconds=-1)])
@pytest.mark.parametrize("text", [*DIRECT, *ASKING])
def test_a_permission_that_ends_during_the_last_check_is_not_used(desk, monkeypatch, text, left):
    task = _at_the_last_check(desk, monkeypatch, text, left)
    desk.windows.release_begin.set()
    seen = desk.until(task, "done", "failed", "unclear")
    assert (seen["state"], seen["code"]) == ("failed", "APPROVAL_ENDED"), seen
    assert seen["text"].startswith("Not done: ") and "permission ran out" in seen["text"]
    assert desk.windows.jobs == []


@pytest.mark.parametrize("text", ["open youtube", *ASKING])
def test_the_end_of_the_permission_is_checked_last_and_under_the_lock(desk, monkeypatch, text):
    """It runs out while the settings are read, which happens after the lock was taken."""
    task = _at_the_last_check(desk, monkeypatch, text, timedelta(seconds=1))
    computer = desk.services.computer
    (run,) = computer._runs.values()
    real = computer.store.load

    def slow():
        monkeypatch.setattr(computer, "_clock", lambda: run.grant.expires_at)
        return real()

    monkeypatch.setattr(computer.store, "load", slow)
    desk.windows.release_begin.set()
    seen = desk.until(task, "done", "failed", "unclear")
    assert (seen["state"], seen["code"]) == ("failed", "APPROVAL_ENDED"), seen
    assert desk.windows.jobs == []


@pytest.mark.parametrize("text", [*DIRECT, *ASKING])
def test_just_before_its_end_the_permission_still_works(desk, monkeypatch, text):
    task = _at_the_last_check(desk, monkeypatch, text, timedelta(microseconds=1))
    desk.windows.release_begin.set()
    assert desk.until(task, "done", "failed", "unclear")["state"] == "done"
    assert len(desk.windows.jobs) == 1


@pytest.mark.parametrize("left", [timedelta(0), timedelta(microseconds=1)])
@pytest.mark.parametrize("text", [*DIRECT, *ASKING])
def test_stop_still_counts_when_the_permission_ends(desk, monkeypatch, text, left):
    with monkeypatch.context() as patched:
        task = _at_the_last_check(desk, patched, text, left)
        desk.stop()
        desk.windows.release_begin.set()
        seen = desk.until(task, "done", "failed", "unclear")
        assert seen["state"] == "failed" and "Stopped before it began" in seen["text"]
        assert desk.windows.jobs == []
        limit = monotonic() + 5
        while desk.services.gate.count() and monotonic() < limit:
            sleep(0.02)
    desk.reset()
    assert desk.finish("lock the laptop")["state"] == "done"


# Sleep


def test_sleep_is_refused_while_something_runs(desk, monkeypatch):
    from ai_assistant.computer.control import Busy

    monkeypatch.setattr(desk.services.computer, "_busy", lambda: Busy(("coding run",)))
    seen = desk.ask("put the laptop to sleep")
    assert seen["code"] == "LAPTOP_BUSY" and "coding run" in seen["text"]
    # Locking does not interrupt anything.
    assert desk.finish("lock the laptop")["state"] == "done"


def test_sleep_is_refused_when_something_started_after_the_question(desk, monkeypatch):
    from ai_assistant.computer.control import Busy

    begun = desk.ask("put the laptop to sleep")
    desk.until(begun["task_id"], "approval")
    monkeypatch.setattr(desk.services.computer, "_busy", lambda: Busy(("coding run",)))
    desk.decide("approve")
    assert desk.until(begun["task_id"], "failed")["code"] == "LAPTOP_BUSY"
    assert desk.windows.jobs == []


def test_sleep_shows_what_waits_and_refuses_for_other_tasks(desk):
    from ai_assistant.computer.control import ComputerControl

    write = desk.services._database.write
    desk.finish("lock the laptop")
    other = "UPDATE tasks SET status='{}', version=version+1"
    write(lambda c: c.execute(other.format("NEEDS_USER_INPUT")))
    assert ComputerControl._others(desk.services.computer).waiting == ("1 waiting task",)
    begun = desk.ask("put the laptop to sleep")
    desk.until(begun["task_id"], "approval")
    (item,) = desk.approvals()
    assert item["reviewed_args"]["still_running"] == ["1 waiting task"]


def test_studio_reports_its_own_work(desk):
    services = desk.services
    assert services._busy_for_sleep().running == ()
    services._coding._active_exec_task_id = uuid4()
    services._lingering_searches.add(uuid4())
    assert services._busy_for_sleep().running == ("web research", "coding run")
    services._coding._active_exec_task_id = None


# Files and programs that were exchanged


def test_a_program_that_changed_is_refused(desk):
    (desk.home / "apps" / "painter.exe").write_bytes(program(extra=b"other"))
    seen = desk.ask("open painter")
    assert seen["code"] == "PROGRAM_CHANGED" and desk.windows.started == 0


def test_a_program_exchanged_between_the_words_and_the_start(desk, monkeypatch):
    worker = desk.services.worker
    real = worker.tick
    monkeypatch.setattr(worker, "tick", _idle)
    sleep(0.3)
    begun = desk.ask("open painter")
    place = desk.home / "apps" / "painter.exe"
    place.unlink()
    place.write_bytes(program(extra=b"evil"))
    monkeypatch.setattr(worker, "tick", real)
    desk.services.gate.wake()
    assert desk.until(begun["task_id"], "failed")["code"] == "PROGRAM_CHANGED"
    assert desk.windows.started == 0


def test_a_file_exchanged_between_the_words_and_the_start(desk, monkeypatch):
    worker = desk.services.worker
    real = worker.tick
    monkeypatch.setattr(worker, "tick", _idle)
    sleep(0.3)
    begun = desk.ask("open report.pdf")
    place = desk.home / "docs" / "report.pdf"
    place.rename(desk.home / "docs" / "old.pdf")
    place.write_bytes(b"%PDF other")
    monkeypatch.setattr(worker, "tick", real)
    desk.services.gate.wake()
    assert desk.until(begun["task_id"], "failed")["code"] == "TARGET_CHANGED"
    assert desk.windows.started == 0


def test_a_program_or_file_cannot_be_exchanged_during_the_start(desk):
    for text, name in (
        ("open painter", "apps/painter.exe"),
        ("open report.pdf", "docs/report.pdf"),
    ):
        desk.windows.release.clear()
        desk.windows.sent.clear()
        begun = desk.ask(text)
        assert desk.windows.sent.wait(5)
        place = desk.home / name
        with pytest.raises(OSError):
            place.unlink()
        with pytest.raises(OSError):
            place.parent.rename(desk.home / "moved")
        if place.suffix == ".exe":
            with pytest.raises(OSError):
                place.write_bytes(b"evil")
        desk.windows.release.set()
        assert desk.until(begun["task_id"], "done")
        place.read_bytes()


def _link(place: Path, target: Path, *, folder: bool = False) -> None:
    if folder:
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(place), str(target)],
            check=True,
            stdin=subprocess.DEVNULL,
            capture_output=True,
        )
    else:
        os.link(target, place)


def test_links_out_of_the_folder_are_refused(desk):
    secret = desk.home / "elsewhere" / "plan.pdf"
    secret.write_bytes(b"%PDF secret")
    _link(desk.home / "docs" / "linked.pdf", secret)
    _link(desk.home / "docs" / "sub", desk.home / "elsewhere", folder=True)
    assert desk.ask("open linked.pdf")["code"] == "FILE_NOT_FOUND"
    assert desk.ask("open Documents/sub/plan.pdf")["code"] == "FILE_NOT_FOUND"
    assert desk.windows.started == 0


@pytest.mark.parametrize(
    "words",
    [
        "open ../elsewhere/secret.pdf",
        "open Documents/../elsewhere/secret.pdf",
        "open report.pdf:stream",
        "open report.pdf::$DATA",
        "open nul.pdf",
        "open COM1.pdf",
        "open \\\\server\\share\\report.pdf",
        "open //server/share/report.pdf",
        "open \\\\?\\C:\\x\\report.pdf",
        "open \\\\.\\pipe\\report.pdf",
        "open C:/Windows/win.ini",
        "open report.pdf .exe",
        "open report.exe",
        "open report.pdf.",
        "open .ssh/id_rsa.txt",
        "open .env.txt",
    ],
)
def test_attacks_with_paths(desk, words):
    seen = desk.ask(words)
    if words == "open report.pdf.":  # The full stop ends the sentence.
        desk.until(seen["task_id"], "done")
        return
    assert seen["task_id"] is None and desk.windows.started == 0


def test_a_moved_folder_is_not_followed(desk):
    (desk.home / "docs").rename(desk.home / "old")
    (desk.home / "docs").mkdir()
    (desk.home / "docs" / "report.pdf").write_bytes(b"%PDF other")
    assert desk.ask("open report.pdf")["code"] == "FILE_NOT_FOUND"


# Settings


def test_everything_is_off_until_the_owner_turns_it_on(tmp_path, monkeypatch):
    with studio(tmp_path, monkeypatch, allow=False) as desk:
        seen = desk.http.get("/api/v1/computer", headers=desk.browser).json()
        assert (seen["available"], seen["open"], seen["power"]) == (True, False, False)
        assert [site["name"] for site in seen["sites"]] == ["YouTube", "Google", "GitHub"]
        for text in (*DIRECT, *ASKING, "unlock the laptop"):
            assert desk.ask(text)["state"] == "not_a_command"
        assert desk.windows.started == 0 and desk.rows("SELECT id FROM tasks") == []


@pytest.mark.parametrize(
    "damage",
    [b"", b"{", b"[]", b"null", b'{"open":true}x', b"x" * 300_000, "folder", "link", "extra"],
)
def test_a_damaged_file_means_off(desk, tmp_path, damage):
    place = tmp_path / "computer-control.json"
    good = place.read_bytes()
    place.unlink()
    if damage == "folder":
        place.mkdir()
    elif damage == "link":
        (tmp_path / "other.json").write_bytes(good)
        os.link(tmp_path / "other.json", place)
    elif damage == "extra":
        place.write_bytes(good.replace(b'"open": true', b'"open": true, "shell": true'))
    else:
        place.write_bytes(damage)
    assert desk.ask("open youtube")["state"] == "not_a_command"
    seen = desk.http.get("/api/v1/computer", headers=desk.browser).json()
    assert seen["damaged"] and not seen["open"] and not seen["power"]


def test_only_a_signed_in_page_on_the_laptop_may_use_it(desk):
    body = {"revision": 1, "open": True, "power": True, "sites": [], "programs": [], "folders": []}
    for headers, status in ((NATIVE, 403), (BROWSER, 401), ({}, 401)):
        assert desk.http.get("/api/v1/computer", headers=headers).status_code == status
        send = {**headers, "Idempotency-Key": "k"}
        for path, sent in (("settings", body), ("commands", {"text": "lock the laptop"})):
            reply = desk.http.post(f"/api/v1/computer/{path}", headers=send, json=sent)
            assert reply.status_code == status, (path, headers)
    assert desk.windows.started == 0


def test_the_settings_are_checked(desk):
    apps = desk.home / "apps"
    cases = {
        "PROGRAM_NOT_FOUND": {"programs": [{"name": "X", "path": str(apps / "no.exe")}]},
        "NAME_USED_TWICE": {
            "sites": [
                {"name": "A", "url": "https://a.org/"},
                {"name": "a", "url": "https://b.org/"},
            ]
        },
        "FOLDER_FORBIDDEN": {"folders": [{"name": "W", "path": "C:\\Windows\\System32"}]},
        "PATH_DENIED": {"folders": [{"name": "D", "path": "C:\\a\\..\\b"}]},
        "INVALID_INPUT": {"sites": [{"name": "A", "url": "http://a.org/"}]},
    }
    for code, change in cases.items():
        assert desk.settings(422, **change)["error"]["code"] == code
    for path in ("C:\\", "\\\\server\\share", "relative", "C:docs", "C:/docs"):
        reply = desk.settings(422, folders=[{"name": "D", "path": path}])
        assert reply["error"]["code"] in {"PATH_DENIED", "INVALID_INPUT"}, path
    assert desk.settings(409, revision=99)["error"]["code"] == "SETTINGS_CHANGED"
    assert desk.http.get("/api/v1/computer", headers=desk.browser).json()["revision"] == 1
    assert "computer_settings_changed" in desk.events()


def test_an_unchanged_line_keeps_its_first_fingerprint(desk):
    (desk.home / "apps" / "painter.exe").write_bytes(program(extra=b"other"))
    desk.settings(power=False)
    assert desk.ask("open painter")["code"] == "PROGRAM_CHANGED"
    desk.settings(programs=[])
    desk.allow_all()
    assert desk.finish("open painter")["state"] == "done"


@pytest.mark.parametrize(
    ("name", "data", "code"),
    [
        ("tool.exe", program(subsystem=3), "PROGRAM_NOT_SUPPORTED"),
        ("lib.exe", program(flags=0x2022), "PROGRAM_NOT_SUPPORTED"),
        ("text.exe", b"hello" * 1000, "PROGRAM_NOT_SUPPORTED"),
        ("tiny.exe", b"MZ", "PROGRAM_NOT_SUPPORTED"),
        ("a.exe", program(extra=version("PowerShell.EXE")), "PROGRAM_FORBIDDEN"),
        ("b.exe", program(extra=version("Cmd.Exe.MUI")), "PROGRAM_FORBIDDEN"),
        ("pythonw3.12.exe", program(), "PROGRAM_FORBIDDEN"),
        ("AutoHotkeyU64.exe", program(), "PROGRAM_FORBIDDEN"),
        ("ChromeSetup.exe", program(), "PROGRAM_FORBIDDEN"),
        ("unins000.exe", program(), "PROGRAM_FORBIDDEN"),
        ("run.bat", program(), "PROGRAM_FORBIDDEN"),
        (
            "admin.exe",
            program(extra=b'<requestedExecutionLevel level="requireAdministrator"/>'),
            "PROGRAM_NEEDS_ADMINISTRATOR",
        ),
        (
            "admin2.exe",
            program(extra="level='highestAvailable'".encode("utf-16-le")),
            "PROGRAM_NEEDS_ADMINISTRATOR",
        ),
    ],
)
def test_a_program_that_is_never_allowed(tmp_path, name, data, code):
    (tmp_path / name).write_bytes(data)
    with pytest.raises(Denied, match=code), Files().program(str(tmp_path / name)):
        pass


def test_a_program_that_is_a_link_is_refused(tmp_path):
    (tmp_path / "real").mkdir()
    (tmp_path / "real" / "painter.exe").write_bytes(program())
    _link(tmp_path / "way", tmp_path / "real", folder=True)
    with pytest.raises(Denied), Files().program(str(tmp_path / "way" / "painter.exe")):
        pass


def test_folders_of_windows_and_other_programs_are_refused():
    for path in (
        "C:\\Windows",
        "C:\\Program Files",
        "C:\\Users\\a\\AppData\\Local",
        "C:\\ProgramData",
    ):
        with pytest.raises(Denied, match="FOLDER_FORBIDDEN"):
            Files().folder(path)
    for name in ("cmd", "pwsh.exe", "python3", "MSHTA.EXE", "node", "wt.exe", "MyUpdater.exe"):
        assert forbidden_program(name), name
    for name in ("notepad.exe", "chrome.exe", "WINWORD.EXE", "calc.exe", "spotify.exe"):
        assert not forbidden_program(name), name
    for path in (
        "C:\\",
        "C:\\a\\\\b",
        "C:\\a.\\b",
        "C:\\a \\b",
        "C:\\a:b",
        "\\\\?\\C:\\a",
        "C:\\..",
    ):
        with pytest.raises(Denied):
            local_parts(path)


def test_an_older_or_newer_file_format_is_not_guessed(tmp_path):
    place = tmp_path / "s.json"
    place.write_text(json.dumps({"schema_version": 2, "open": True}), encoding="ascii")
    assert SettingsStore(place).load() == (ComputerSettings(), True)
    assert SettingsStore(tmp_path / "none.json").load() == (ComputerSettings(), False)


# Nobody else can start an action


NAMES = [tool.name for tool in TOOLS]


@pytest.mark.parametrize("name", NAMES)
def test_a_task_or_model_cannot_name_a_computer_tool(desk, name):
    for instruction in (name, f"/task {name}", "lock the laptop", "open youtube"):
        for headers in (desk.browser, NATIVE):
            reply = desk.http.post(
                "/api/v1/tasks", headers=headers, json={"instruction": instruction}
            )
            assert reply.status_code == 202, reply.text
            task = reply.json()["task_id"]
            limit = monotonic() + 5
            while True:
                seen = desk.http.get(f"/api/v1/tasks/{task}", headers=NATIVE).json()
                if seen["status"] == "BLOCKED":
                    break
                assert monotonic() < limit, seen
                sleep(0.02)
    assert desk.windows.started == 0
    assert desk.rows("SELECT id FROM task_steps") == []


def test_a_plan_with_a_perfect_tool_call_is_refused(desk):
    from ai_assistant.llm.contracts import ToolProposal

    task, _ = desk.services._tasks.detail(*_some_task(desk))
    calls = {
        "computer_lock": {"action": "lock this laptop"},
        "computer_open_site": {"site": "YouTube", "url": "https://www.youtube.com/"},
    }
    for name, arguments in calls.items():
        proposal = ToolProposal(call_id="1", name=name, arguments=arguments)
        with pytest.raises(Denied, match="CAPABILITY_DISABLED"):
            desk.services.worker._plan_steps(task, (proposal,))


def _some_task(desk) -> tuple[str, UUID]:
    reply = desk.http.post("/api/v1/tasks", headers=desk.browser, json={"instruction": "x"})
    task = UUID(reply.json()["task_id"])
    ((owner,),) = desk.rows(f"SELECT owner_id FROM tasks WHERE id='{task}'")
    return owner, task


def test_a_chat_message_or_title_or_answer_is_never_a_command(desk):
    chat = desk.http.post(
        "/api/v1/conversations", headers=desk.browser, json={"title": "lock the laptop"}
    ).json()
    for number, text in enumerate(("open youtube", "/task computer_lock", "lock the laptop")):
        reply = desk.http.post(
            f"/api/v1/conversations/{chat['id']}/messages",
            headers={**desk.browser, "Idempotency-Key": f"m{number}"},
            json={
                "text": text,
                "expected_revision": desk.http.get(
                    f"/api/v1/conversations/{chat['id']}", headers=desk.browser
                ).json()["revision"],
            },
        )
        assert reply.status_code in {200, 201, 202}, reply.text
        sleep(0.3)
    (desk.home / "docs" / "notes.txt").write_text("open youtube\nlock the laptop")
    assert desk.finish("open notes.txt")["state"] == "done"
    assert [job.kind for job in desk.windows.jobs] == ["file"]


# The switch, and the real adapter


def test_without_the_adapter_studio_is_as_before(tmp_path, monkeypatch):
    from ai_assistant.tools.registry import PHASE_ONE

    with studio(tmp_path, monkeypatch, adapter=False) as desk:
        assert desk.services.computer is None
        assert desk.services.registry is PHASE_ONE
        assert set(desk.services.worker.executor._fixtures) == {"system_health", "project_metadata"}
        seen = desk.http.get("/api/v1/computer", headers=desk.browser).json()
        assert not (seen["available"] or seen["open"] or seen["power"] or seen["sites"] == [])
        desk.ask("open youtube", status=409)
        desk.stop()
        desk.reset()
        assert not (tmp_path / "computer-control.json").exists()


def test_no_test_can_reach_the_real_adapter(tmp_path, monkeypatch):
    from ai_assistant.computer import windows

    local = Settings(local_api_token=TOKEN, app_env="local")
    started = []
    monkeypatch.setattr(windows.subprocess, "Popen", lambda *a, **k: started.append(a))
    with pytest.raises(ConfigurationError):
        WindowsComputer(local)
    assert production(local, tmp_path / "a.db") is None
    with pytest.raises(ConfigurationError):
        windows._Helper()
    # Also without pytest, a test or CI setting is enough to refuse.
    monkeypatch.setattr(windows, "_test_run", lambda: False)
    with pytest.raises(ConfigurationError):
        WindowsComputer(Settings(local_api_token=TOKEN, app_env="test"))
    monkeypatch.setenv("CI", "true")
    with pytest.raises(ConfigurationError):
        WindowsComputer(local)
    assert started == []


def test_the_real_helper_gets_a_fixed_command_and_no_secret(monkeypatch):
    """The start is only looked at. Nothing is started."""
    from ai_assistant.computer import windows

    seen = {}

    class Pipe:
        def __init__(self, *command, **options) -> None:
            seen.update(options, command=command[0])

    monkeypatch.setattr(windows, "_test_run", lambda: False)
    monkeypatch.setattr(windows.subprocess, "Popen", Pipe)
    monkeypatch.setenv("LOCAL_API_TOKEN", "secret")
    windows._Helper()
    assert seen["command"][1:4] == ["-I", "-S", "-B"]
    assert Path(seen["command"][4]).name == "helper.py" and len(seen["command"]) == 5
    assert {name.upper() for name in seen["env"]} <= {"SYSTEMROOT", "WINDIR"}
    assert "shell" not in seen


@pytest.mark.parametrize(
    "line",
    [
        b"",
        b'{"kind":"lock","target":""}',  # Not complete: the end of the line is missing.
        b'{"kind":"lock","target":"now"}\n',
        b'{"kind":"lock","target":"","extra":""}\n',
        b'{"kind":"shell","target":"dir"}\n',
        b'{"kind":"program","target":"notepad.exe"}\n',
        b'{"kind":"program","target":"C:\\\\a.exe /x"}\n',
        b'{"kind":"file","target":"\\\\\\\\server\\\\a.pdf"}\n',
        b'{"kind":"url","target":"file:///C:/a.pdf"}\n',
        b'{"kind":"url","target":"http://a.org/"}\n',
        b'{"kind":"chat","target":""}\n',
        b'{"kind":"chat","target":"https://wa.me/447700900123?text=hi"}\n',
        b'{"kind":"url","target":"whatsapp://send?phone=447700900123&text=hi"}\n',
    ],
)
def test_the_real_helper_does_nothing_with_a_wrong_job(line):
    """The only test that starts helper.py. Each line is refused before any Windows action."""
    helper = Path(control_module.__file__).with_name("helper.py")
    done = subprocess.run(
        [sys._base_executable, "-I", "-S", "-B", str(helper)],
        input=line,
        capture_output=True,
        timeout=30,
        env={"SystemRoot": os.environ["SystemRoot"]},
    )
    assert done.returncode == 0
    if line:
        assert json.loads(done.stdout) == {"state": "refused", "code": "BAD_JOB"}
    else:
        assert done.stdout == b""


def test_only_the_listener_creates_the_real_adapter():
    source = Path(control_module.__file__).parents[1]
    users = {
        path.relative_to(source).as_posix()
        for path in source.rglob("*.py")
        if "WindowsComputer(" in (text := path.read_text(encoding="utf-8"))
        or "computer.windows import production" in text
        or "computer.helper" in text
    }
    assert users == {"computer/windows.py", "api/listener.py"}


# Open folder and play on website


def test_open_folder_and_subfolder_run_without_approval(desk):
    sub = desk.home / "docs" / "2027"
    sub.mkdir()
    for text, target in (
        ("open Documents", desk.home / "docs"),
        ("open folder Documents", desk.home / "docs"),
        ("open folder Documents/2027", sub),
    ):
        seen = desk.finish(text)
        assert seen["state"] == "done", (text, seen)
        assert desk.windows.jobs[-1] == Job("folder", str(target)), text
    assert desk.approvals() == []


def test_open_folder_cannot_be_exchanged_while_held(desk):
    sub = desk.home / "docs" / "2027"
    sub.mkdir()
    desk.windows.release.clear()
    begun = desk.ask("open folder Documents/2027")
    assert desk.windows.sent.wait(5)
    with pytest.raises(OSError):
        sub.rename(desk.home / "docs" / "moved")
    desk.windows.release.set()
    assert desk.until(begun["task_id"], "done")["state"] == "done"


def test_open_folder_refuses_wide_moved_junction_file_and_attacks(desk, monkeypatch):
    from ai_assistant.computer import files

    _link(desk.home / "docs" / "sub", desk.home / "elsewhere", folder=True)
    assert desk.ask("open folder Documents/sub")["code"] == "FOLDER_NOT_FOUND"
    assert desk.ask("open folder Documents/report.pdf")["code"] == "FOLDER_NOT_FOUND"
    assert desk.ask("open folder ../elsewhere")["task_id"] is None
    assert desk.ask("open folder Documents/../../elsewhere")["task_id"] is None
    assert desk.ask("open folder Documents/.ssh")["task_id"] is None

    # Wide folder from older settings is refused with explanation.
    with monkeypatch.context() as patched:
        patched.setattr(files, "_own_places", lambda: (desk.home / "docs",))
        assert desk.ask("open Documents")["code"] == "FOLDER_TOO_WIDE"
        assert desk.ask("open folder Documents")["code"] == "FOLDER_TOO_WIDE"

    # Moved/exchanged allowed folder is refused.
    (desk.home / "docs").rename(desk.home / "old_docs")
    (desk.home / "docs").mkdir()
    assert desk.ask("open Documents")["code"] == "FOLDER_NOT_FOUND"
    assert desk.windows.started == 0


def test_open_folder_respects_emergency_stop(desk):
    sub = desk.home / "docs" / "2027"
    sub.mkdir()
    desk.windows.release_begin.clear()
    begun = desk.ask("open folder Documents/2027")
    assert desk.windows.prepared.wait(5)
    desk.stop()
    desk.windows.release_begin.set()
    seen = desk.until(begun["task_id"], "failed", "unclear")
    assert seen["state"] == "failed" and "Stopped before it began" in seen["text"]
    assert desk.windows.jobs == []


def test_play_on_youtube_runs_search_and_says_owner_chooses(desk):
    seen = desk.finish("play lofi on youtube")
    assert seen["state"] == "done"
    assert "choose the video yourself" in seen["text"].lower()
    assert "click" in seen["text"].lower()
    assert desk.windows.jobs == [Job("url", "https://www.youtube.com/results?search_query=lofi")]
    assert desk.approvals() == []
    assert desk.ask("play lofi")["state"] == "not_a_command"


def test_helper_folder_checks(tmp_path, monkeypatch):
    from ai_assistant.computer import helper

    real_dir = tmp_path / "real"
    real_dir.mkdir()
    real_file = tmp_path / "note.txt"
    real_file.write_text("hi", encoding="ascii")
    link_dir = tmp_path / "link"
    _link(link_dir, real_dir, folder=True)

    opened = []
    monkeypatch.setattr(helper, "_open", lambda target: opened.append(target) or {"state": "x"})
    monkeypatch.setattr(helper, "_user_environment", lambda: dict(helper.os.environ))
    monkeypatch.setattr(helper, "_administrator", lambda: False)

    assert helper._run(Job("folder", str(real_dir)).line()) == {"state": "x"}
    assert opened == [str(real_dir)]
    assert helper._run(Job("folder", str(real_file)).line()) == {
        "state": "refused",
        "code": "BAD_JOB",
    }
    assert helper._run(Job("folder", str(link_dir)).line()) == {
        "state": "refused",
        "code": "BAD_JOB",
    }
    assert helper._run(Job("folder", str(tmp_path / "missing")).line()) == {
        "state": "refused",
        "code": "NOT_FOUND",
    }
    for bad in ("https://example.com/", "\\\\server\\share\\dir", "C:\\a\\b /c"):
        assert helper._run(Job("folder", bad).line()) == {"state": "refused", "code": "BAD_JOB"}
    monkeypatch.setattr(helper, "_administrator", lambda: True)
    assert helper._run(Job("folder", str(real_dir)).line()) == {
        "state": "refused",
        "code": "STUDIO_IS_ADMINISTRATOR",
    }
    assert opened == [str(real_dir)]
