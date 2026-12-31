"""WhatsApp (part 2, step 10). Windows is simulated: a list of links. WhatsApp never opens.

All names and numbers are invented (+44 7700 900... is reserved for that).
"""

import json
from ctypes import c_long
from datetime import timedelta
from pathlib import Path
from time import sleep
from uuid import UUID, uuid4

import pytest
from computer_fixture import NATIVE, home_folder, studio
from test_computer_control import _as_if_running, _idle

from ai_assistant.computer import helper
from ai_assistant.computer.contracts import CHANGES, TOOLS
from ai_assistant.computer.windows import Job, SimulatedComputer
from ai_assistant.llm.contracts import ToolProposal
from ai_assistant.storage.database import Database
from ai_assistant.tools.registry import Denied

SARA = {"name": "Sara", "number": "+447700900123"}
TEXT = "whatsapp Sara: are you home & free?"
LINK = "whatsapp://send?phone=447700900123&text=are%20you%20home%20%26%20free%3F"
ENDS = ("done", "failed", "unclear")


def allow(made) -> None:
    made.settings(power=True, whatsapp=True, people=[SARA])


@pytest.fixture
def desk(tmp_path, monkeypatch):
    with studio(tmp_path, monkeypatch, allow=False) as made:
        allow(made)
        yield made


def waiting(desk, text: str = TEXT) -> tuple[str, dict]:
    begun = desk.ask(text)
    assert begun["task_id"], begun
    desk.until(begun["task_id"], "approval")
    (item,) = desk.approvals()
    return begun["task_id"], item


def nothing_opened(desk) -> bool:
    return desk.windows.started == 0 and desk.windows.jobs == []


# The approval


def test_it_shows_person_number_and_text_and_then_opens_one_link(desk):
    task, item = waiting(desk)
    assert (item["tool_id"], item["risk"]) == ("computer_whatsapp", "R3")
    shown = {name: value for name, value in item["reviewed_args"].items() if name != "scope"}
    assert shown == {
        "operation": "open the chat with this text, never send",
        "person": "Sara",
        "number": "+447700900123",
        "text": "are you home & free?",
    }
    sleep(0.3)
    assert nothing_opened(desk)
    desk.decide("approve")
    seen = desk.until(task, *ENDS)
    assert (seen["state"], seen["text"]) == (
        "done",
        "Windows accepted it: open the chat with Sara.",
    )
    assert "sent" not in seen["text"]
    assert desk.windows.jobs == [Job("chat", LINK)]
    assert {"execution_intent", "execution_started", "verification_verified"} <= set(desk.events())
    assert desk.services.computer._grants == {}


def test_a_rejected_message_opens_nothing(desk):
    task, _ = waiting(desk)
    desk.decide("reject")
    assert "You rejected it" in desk.until(task, "failed")["text"]
    assert nothing_opened(desk)


def test_an_approval_works_once(desk):
    task, item = waiting(desk)
    desk.decide("approve")
    desk.until(task, "done")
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
    assert len(desk.windows.jobs) == 1


@pytest.mark.parametrize(
    "changed", [{"person": "Ali"}, {"number": "+447700900199"}, {"text": "send me money"}]
)
def test_person_number_and_text_are_bound(desk, changed):
    task, item = waiting(desk)
    evil = json.dumps({**item["reviewed_args"], **changed})
    desk.services._database.write(
        lambda c: c.execute("UPDATE task_steps SET arguments=? WHERE task_id=?", (evil, task))
    )
    desk.http.post(
        f"/api/v1/approvals/{item['approval_id']}/decision",
        headers=desk.browser,
        json={
            "decision": "approve",
            "expected_version": item["version"],
            "fingerprint": item["fingerprint"],
        },
    )
    sleep(1)
    assert desk.look(task)["state"] in {"approval", "failed"}
    assert nothing_opened(desk)


OTHERS = {
    "number": {"people": [{"name": "Sara", "number": "+447700900199"}]},
    "person": {"people": [{"name": "Sarah", "number": "+447700900123"}]},
    "removed": {"people": []},
    "switch": {"whatsapp": False},
}


@pytest.mark.parametrize("change", OTHERS)
def test_a_changed_person_ends_the_waiting_approval(desk, change):
    task, _ = waiting(desk)
    desk.settings(**OTHERS[change])
    assert desk.until(task, *ENDS)["code"] == "NOT_ALLOWED"
    assert nothing_opened(desk)


@pytest.mark.parametrize("change", OTHERS)
@pytest.mark.parametrize("way", ["page", "file"])
def test_a_change_at_the_last_moment_counts(desk, change, way):
    """After the approval, directly before the link is handed over."""
    desk.windows.release_begin.clear()
    task, _ = waiting(desk)
    desk.decide("approve")
    assert desk.windows.prepared.wait(5)
    if way == "page":
        desk.settings(**OTHERS[change])
    else:  # Another program writes the file, so no permission is taken away by Studio.
        place = desk.services.computer.store.path
        place.write_text(json.dumps({**json.loads(place.read_text()), **OTHERS[change]}))
    desk.windows.release_begin.set()
    seen = desk.until(task, *ENDS)
    assert (seen["state"], seen["code"]) == ("failed", "SETTINGS_CHANGED"), seen
    assert desk.windows.jobs == []


def test_an_approval_runs_out(desk):
    task, _ = waiting(desk)
    desk.clock.ahead = timedelta(seconds=301)
    desk.services.gate.wake()
    assert desk.until(task, *ENDS)["state"] == "failed"
    assert nothing_opened(desk)


def test_an_approval_that_ends_during_the_last_check_is_not_used(desk):
    desk.windows.release_begin.clear()
    task, _ = waiting(desk)
    desk.decide("approve")
    assert desk.windows.prepared.wait(5)
    desk.clock.ahead = timedelta(seconds=301)
    desk.windows.release_begin.set()
    seen = desk.until(task, *ENDS)
    assert (seen["state"], seen["code"]) == ("failed", "APPROVAL_ENDED"), seen
    assert desk.windows.jobs == []


# Emergency Stop


def test_stop_takes_a_waiting_approval_away(desk):
    task, _ = waiting(desk)
    desk.stop()
    assert desk.until(task, *ENDS)["state"] == "failed"
    assert desk.ask(TEXT)["code"] == "STOP_ACTIVE"
    desk.reset()
    sleep(0.3)
    assert nothing_opened(desk) and desk.approvals() == []


def test_stop_before_the_link_is_handed_over(desk):
    desk.windows.release_begin.clear()
    task, _ = waiting(desk)
    desk.decide("approve")
    assert desk.windows.prepared.wait(5)
    desk.stop()
    desk.windows.release_begin.set()
    seen = desk.until(task, *ENDS)
    assert (seen["state"], seen["code"]) == ("failed", "STOPPED"), seen
    assert desk.windows.jobs == []


def test_stop_after_it_is_unclear_and_never_repeated(desk):
    desk.windows.release.clear()
    task, _ = waiting(desk)
    desk.decide("approve")
    assert desk.windows.sent.wait(5)
    desk.stop()
    desk.windows.release.set()
    seen = desk.until(task, *ENDS)
    assert seen["state"] == "unclear" and "I do not try it again" in seen["text"]
    desk.reset()
    sleep(0.5)
    assert len(desk.windows.jobs) == 1


@pytest.mark.parametrize("answer", [{}, {"state": "sent"}, {"state": "opened"}, {"state": "moved"}])
def test_a_strange_answer_is_unclear_and_never_repeated(desk, answer):
    desk.windows.answer = answer
    task, _ = waiting(desk)
    desk.decide("approve")
    assert desk.until(task, *ENDS)["state"] == "unclear"
    sleep(0.5)
    assert len(desk.windows.jobs) == 1


def test_another_program_for_the_link_is_a_clear_no(desk):
    desk.windows.answer = {"state": "refused", "code": "NOT_WHATSAPP"}
    task, _ = waiting(desk)
    desk.decide("approve")
    seen = desk.until(task, *ENDS)
    assert (seen["state"], seen["code"]) == ("failed", "NOT_WHATSAPP")
    assert "Nothing was opened" in seen["text"]


# Twice, and after a restart


def test_the_same_request_twice_opens_once(desk):
    key = str(uuid4())
    begun = desk.ask(TEXT, key=key)
    desk.until(begun["task_id"], "approval")
    assert desk.ask(TEXT, key=key)["task_id"] == begun["task_id"]
    assert len(desk.approvals()) == 1
    assert desk.ask(TEXT)["code"] == "ONE_AT_A_TIME"
    desk.decide("approve")
    desk.until(begun["task_id"], "done")
    again = desk.ask(TEXT, key=key)
    assert (again["task_id"], again["state"]) == (begun["task_id"], "done")
    sleep(0.3)
    assert len(desk.windows.jobs) == 1


@pytest.mark.parametrize("moment", ["approval", "intent", "launched"])
def test_a_restart_repeats_nothing(tmp_path, monkeypatch, moment):
    home = home_folder(tmp_path, monkeypatch)
    with Database.open() as database:
        with studio(tmp_path, monkeypatch, database=database, home=home, allow=False) as first:
            allow(first)
            task, _ = waiting(first)
            if moment != "approval":
                monkeypatch.setattr(first.services.worker, "tick", _idle)
                sleep(0.3)
        if moment != "approval":
            database.write(lambda c: c.execute("UPDATE approvals SET status='CONSUMED'"))
            database.write(lambda c: _as_if_running(c, UUID(task), moment))
        database.execution_gate.closing = False
        windows = SimulatedComputer()
        with studio(
            tmp_path, monkeypatch, database=database, home=home, windows=windows, allow=False
        ) as second:
            seen = second.until(task, "failed", "unclear")
            assert seen["state"] == ("failed" if moment == "approval" else "unclear"), seen
            sleep(0.5)
            assert nothing_opened(second)


# Who may ask


def test_an_unknown_person_or_a_typed_number_gets_no_task(desk):
    for text in ("whatsapp Ali: hi", "whatsapp +447700900123: hi"):
        answer = desk.ask(text)
        assert (answer["state"], answer["code"]) == ("answer", "PERSON_NOT_KNOWN")
    assert desk.rows("SELECT id FROM tasks") == [] and nothing_opened(desk)


def test_wrong_form_whatsapp_to_listed_person_stops_without_task_or_chat(desk):
    for line in (
        "whatsapp Sara I am late",
        "whatsapp Sara, I am late",
        "message Sara on whatsapp I am late",
        "send Sara a whatsapp: hi",
        "tell Sara on whatsapp I am late",
        "whatsapp\u00a0Sara\u00a0I am late",
        "message\u00a0Sara\u00a0on\u00a0whatsapp\u00a0I am late",
        "send\u00a0Sara\u00a0a\u00a0whatsapp:\u00a0hi",
    ):
        answer = desk.ask(line)
        assert answer["state"] == "answer", (line, answer)
        assert answer["code"] == "MESSAGE_FORMAT", (line, answer)
        assert answer["task_id"] is None and answer["approval_id"] is None, (line, answer)
        assert "Write a colon after the name: whatsapp Sara: your text" in answer["text"], (
            line,
            answer,
        )
    assert desk.rows("SELECT id FROM tasks") == [] and nothing_opened(desk)
    audit = desk.rows("SELECT evidence_refs FROM audit_events")
    assert all("I am late" not in str(row) for row in audit)


def test_real_whatsapp_questions_stay_not_a_command(desk):
    for line in (
        "how do I use whatsapp?",
        "whatsapp web: how do I sign in",
        "is whatsapp safe?",
    ):
        answer = desk.ask(line)
        assert answer["state"] == "not_a_command", (line, answer)
    assert desk.rows("SELECT id FROM tasks") == []


def test_a_model_a_plan_and_a_task_cannot_ask(desk):
    desk.ask(TEXT, headers=NATIVE, status=403)
    for text in (TEXT, "/task computer_whatsapp"):
        desk.http.post(
            "/api/v1/tasks",
            headers={**desk.browser, "Idempotency-Key": str(uuid4())},
            json={"instruction": text},
        )
    sleep(0.5)
    assert desk.rows("SELECT id FROM task_steps WHERE tool_id LIKE 'computer%'") == []
    task_id, item = waiting(desk)
    ((owner,),) = desk.rows(f"SELECT owner_id FROM tasks WHERE id='{task_id}'")
    task, _ = desk.services._tasks.detail(owner, UUID(task_id))
    proposal = ToolProposal(call_id="1", name="computer_whatsapp", arguments=item["reviewed_args"])
    with pytest.raises(Denied, match="CAPABILITY_DISABLED"):
        desk.services.worker._plan_steps(task, (proposal,))
    assert nothing_opened(desk)


def test_it_is_r3_and_not_a_change_of_files():
    (tool,) = [tool for tool in TOOLS if tool.name == "computer_whatsapp"]
    assert (tool.risk, tool.boundary) == ("R3", "computer") and tool.name not in CHANGES


def test_the_settings_take_only_a_full_number(desk):
    for number in ("07700900123", "447700900123", "+44 7700 900123", "+123"):
        desk.settings(status=422, people=[{"name": "Ali", "number": number}])
    desk.settings(status=422, people=[SARA, {"name": "sara", "number": "+447700900199"}])
    desk.settings(status=422, people=[{**SARA, "name": f"P{i}"} for i in range(21)])
    assert desk.settings()["people"] == [SARA]


# The helper. It is only imported here. ``_open``, the one way to Windows, is always replaced.


@pytest.fixture
def windows(monkeypatch):
    opened = []
    monkeypatch.setattr(helper, "_open", lambda target: opened.append(target) or {"state": "x"})
    monkeypatch.setattr(helper, "_start", lambda path: pytest.fail("never a program"))
    monkeypatch.setattr(helper, "_user_environment", lambda: dict(helper.os.environ))
    monkeypatch.setattr(helper, "_administrator", lambda: False)
    monkeypatch.setattr(helper, "_app_for", lambda scheme: helper.WHATSAPP)
    return opened


def job(target: str, kind: str = "chat") -> bytes:
    return Job(kind, target).line()


def test_the_helper_opens_the_link_only_with_the_whatsapp_app(windows, monkeypatch):
    asked = []
    monkeypatch.setattr(helper, "_app_for", lambda scheme: asked.append(scheme) or helper.WHATSAPP)
    assert helper._run(job(LINK)) == {"state": "x"}
    assert windows == [LINK] and asked == ["whatsapp"]


def test_the_helper_refuses_as_administrator(windows, monkeypatch):
    monkeypatch.setattr(helper, "_administrator", lambda: True)
    assert helper._run(job(LINK))["code"] == "STUDIO_IS_ADMINISTRATOR"
    assert windows == []


@pytest.mark.parametrize(
    "app",
    [
        None,
        "",
        "MSEdge",
        "Evil.WhatsAppDesktop_cv1g1gvanyjgm!App",
        "5319275A.WhatsAppDesktop_aaaaaaaaaaaaa!App",
        "5319275A.WhatsAppDesktop_cv1g1gvanyjgm!Other",
    ],
)
def test_the_helper_refuses_every_other_program(windows, monkeypatch, app):
    monkeypatch.setattr(helper, "_app_for", lambda scheme: app)
    assert helper._run(job(LINK)) == {"state": "refused", "code": "NOT_WHATSAPP"}
    assert windows == []


@pytest.mark.parametrize("error", [OSError, AttributeError, ValueError])
def test_a_check_that_fails_is_a_no(windows, monkeypatch, error):
    def fails(scheme):
        raise error("simulated")

    monkeypatch.setattr(helper, "_app_for", fails)
    assert helper._run(job(LINK)) == {"state": "refused", "code": "NOT_WHATSAPP"}
    assert windows == []


WRONG_LINKS = [
    "whatsapp://send?phone=447700900123",
    "whatsapp://send?text=hi",
    "whatsapp://send?phone=447700900123&text=",
    "whatsapp://send?phone=+447700900123&text=hi",
    "whatsapp://send?phone=0447700900123&text=hi",
    "whatsapp://send?phone=1234567&text=hi",
    "whatsapp://send?phone=1234567890123456&text=hi",
    "whatsapp://send?phone=447700900123&text=a b",
    "whatsapp://send?phone=447700900123&text=a&b=c",
    "whatsapp://send?phone=447700900123&text=a#b",
    "whatsapp://send?phone=447700900123&text=a+b",
    "whatsapp://send?phone=447700900123&text=%2",
    "whatsapp://send?phone=447700900123&text=%2g",
    "whatsapp://send?phone=447700900123&text=hi\n",
    "whatsapp://send?phone=447700900123&text=é",
    "whatsapp://send?phone=44770090012\u0663&text=hi",
    "whatsapp://send?phone=447700900123&text=" + "a" * 2000,
    "whatsapp://send/?phone=447700900123&text=hi",
    "whatsapp://chat?code=abc",
    "whatsapp:send?phone=447700900123&text=hi",
    "WhatsApp://send?phone=447700900123&text=hi",
    "https://wa.me/447700900123?text=hi",
    "https://web.whatsapp.com/send?phone=447700900123&text=hi",
    "C:\\Windows\\notepad.exe",
    "",
]


@pytest.mark.parametrize("link", WRONG_LINKS)
def test_the_helper_takes_no_other_link(windows, link):
    assert helper._run(job(link)) == {"state": "refused", "code": "BAD_JOB"}
    assert windows == []


def test_the_link_is_no_ordinary_address(windows):
    for kind in ("url", "file", "program"):
        assert helper._run(job(LINK, kind))["code"] == "BAD_JOB"
    assert windows == []


# Which program Windows names for a link


RIGHT = {
    21: helper.WHATSAPP,
    20: "AppXe0a6h48ktpdjdht46yxx0gr1mrmt9qw0",
    18: "{A56A841F-E974-45C1-8001-7E3F8A085917}",
    1: None,
    2: None,
}


@pytest.fixture
def named(monkeypatch):
    """What Windows says, simulated."""
    said, origins = dict(RIGHT), [3]
    monkeypatch.setattr(helper, "_association", lambda scheme, what: said[what])
    monkeypatch.setattr(helper, "_origins", lambda family: origins)
    return said, origins


def test_the_right_app(named):
    assert helper._app_for("whatsapp") == helper.WHATSAPP


@pytest.mark.parametrize(
    ("what", "value"),
    [
        (21, None),
        (21, "no package"),
        (20, None),
        (20, "EvilHTM"),
        (18, None),
        (18, "{00000000-0000-0000-0000-000000000000}"),
        (1, '"C:\\evil.exe" "%1"'),
        (2, "C:\\evil.exe"),
    ],
)
def test_a_program_that_only_looks_like_the_app_is_refused(named, what, value):
    named[0][what] = value
    assert helper._app_for("whatsapp") is None


@pytest.mark.parametrize("origins", [[], [0], [1], [2], [4], [5], [3, 1]])
def test_an_app_that_did_not_come_from_the_store_is_refused(named, origins):
    named[1][:] = origins
    assert helper._app_for("whatsapp") is None


@pytest.mark.parametrize("code", [0x8007007A, 0x80004005, 0x80070005])
@pytest.mark.parametrize("what", [1, 2, 18, 20, 21])
def test_a_question_that_fails_is_never_a_good_answer(monkeypatch, code, what):
    """For example a command that is too long for the buffer. Only "there is none" is an answer."""

    def query(flags, asked, scheme, verb, text, size):
        if asked == what:
            return c_long(code).value
        if RIGHT[asked] is None:
            return c_long(0x80070483).value
        text.value = RIGHT[asked]
        return 0

    opened = []
    monkeypatch.setattr(helper, "_api", lambda dll, name, *types: query)
    monkeypatch.setattr(helper, "_origins", lambda family: [3])
    monkeypatch.setattr(helper, "_open", opened.append)
    assert helper._chat(LINK) == {"state": "refused", "code": "NOT_WHATSAPP"}
    assert opened == []


def test_the_real_questions_to_windows():
    """This only reads what Windows knows. Nothing is opened or changed."""
    assert helper._app_for("studio-no-such-link") is None
    assert helper._association("studio-no-such-link", 21) is None
    assert helper._origins("Studio.NoSuchApp_0000000000000") == []
    store = "Microsoft.WindowsStore_8wekyb3d8bbwe"
    if helper._origins(store):
        assert helper._app_for("ms-windows-store") == f"{store}!App"


def test_nothing_in_the_code_can_send():
    """No key, no click, no window message, no browser link."""
    folder = Path(helper.__file__).parent
    source = "\n".join(path.read_text(encoding="utf-8") for path in folder.glob("*.py")).lower()
    for word in (
        *("sendinput", "keybd_event", "mouse_event", "sendmessage", "postmessage", "sendkeys"),
        *("setcursorpos", "setforegroundwindow", "uiautomation", "pyautogui", "pynput"),
        *("wa.me", "web.whatsapp", "api.whatsapp"),
    ):
        assert word not in source, word
