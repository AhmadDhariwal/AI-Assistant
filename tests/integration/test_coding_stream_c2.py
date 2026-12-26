"""C2: the coding event stream ends with its sign-in, has limits, and can be resumed."""

import asyncio
import gc
import json
import re
import sqlite3
import time
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as Late
from threading import Event, Thread
from uuid import UUID, uuid4

import pytest
from orchestration_fixture import PRICING, Runtime
from test_consent_session_c3 import sign_in, sign_out
from test_http_chat import BROWSER

from ai_assistant.api import events
from ai_assistant.api.errors import PublicError
from ai_assistant.api.services import Services
from ai_assistant.coding import history
from ai_assistant.coding.codex import CODEX_AGENT_ID

CLOSE = 2.0  # A stream must end this many seconds after its sign-in ended.


@pytest.fixture
def studio(tmp_path, monkeypatch) -> Iterator["Studio"]:
    seen: list[Services] = []
    original = Services.__init__

    def keep(self, *args, **kwargs):
        original(self, *args, **kwargs)
        seen.append(self)

    monkeypatch.setattr(Services, "__init__", keep)
    runtime = Runtime(tmp_path, monkeypatch)
    with ThreadPoolExecutor(16) as pool, runtime.boot() as owner:
        owner.native = owner.headers
        result = Studio(runtime, owner, seen, pool)
        try:
            yield result
        finally:
            result.finish_all()


class Studio:
    def __init__(self, runtime, owner, seen, pool):
        self.runtime, self.owner, self.pool, self._seen = runtime, owner, pool, seen
        self.tasks: list[dict] = []

    @property
    def coding(self):
        return self._seen[-1]._coding

    def task(self) -> str:
        workspaces = self.owner.get("/coding/agents")["workspaces"]
        task = self.owner.post(
            "/coding/tasks",
            201,
            agent_id=CODEX_AGENT_ID,
            workspace_id=workspaces[0]["workspace_id"],
            goal="Fix the discount calculation",
            target_paths=[PRICING],
            verification_profile="unittest",
            requested_spend_cap_micro_usd=50_000,
        )
        self.tasks.append(task)
        return task["task_id"]

    def emit(self, task: str, count: int = 1, *, first: int = 1) -> None:
        state = self.coding._state[UUID(task)]
        for number in range(first, first + count):
            self.coding._emit(state, "agent_event", f"step {number}")

    def finish(self, task: dict) -> None:
        if self.coding._state[UUID(task["task_id"])].status == "awaiting_execution_approval":
            self.owner.headers = self.owner.native
            self.owner.decide(task, "reject", 200)

    def finish_all(self) -> None:
        """Ends every open stream, so that a failed test does not hang."""
        self.coding.expire_approvals("owner")
        for task in self.tasks:
            if UUID(task["task_id"]) in self.coding._state:
                self.finish(task)

    def read(self, task: str, headers=None, position: int | str | None = None):
        extra = {} if position is None else {"Last-Event-ID": str(position)}
        return self.owner.http.get(
            f"/api/v1/coding/tasks/{task}/events", headers=(headers or self.owner.native) | extra
        )

    def open(self, task: str, headers=None, position=None) -> Future:
        """Return when the stream is open, or when the request was already answered."""
        before = self.coding.open_streams()
        future = self.pool.submit(self.read, task, headers, position)
        deadline = time.monotonic() + 10
        while not future.done() and self.coding.open_streams() <= before:
            assert time.monotonic() < deadline, "The stream did not open."
            time.sleep(0.01)
        time.sleep(0.2)  # Let it read the events that are already there.
        return future

    def call(self, work: Callable):
        return self.owner.http.portal.call(work)


def numbers(text: str) -> list[int]:
    return [int(n) for n in re.findall(r"^id: (\d+)$", text, re.MULTILINE)]


def messages(text: str) -> list[str]:
    return [json.loads(d)["message"] for d in re.findall(r"^data: (.*)$", text, re.MULTILINE)]


def ends_within(future: Future, seconds: float) -> str:
    try:
        reply = future.result(timeout=seconds)
    except Late:
        pytest.fail(f"The stream was still open after {seconds} seconds.")
    assert reply.status_code == 200, reply.text
    return reply.text


@pytest.mark.parametrize("busy", [False, True], ids=["idle", "busy"])
@pytest.mark.parametrize("ending", ["sign_out", "replaced", "expired"])
def test_stream_closes_when_its_sign_in_ends(studio, ending, busy):
    task = studio.task()
    browser = sign_in(studio.owner)
    stop = Event()
    ended: list[float] = []

    def work() -> None:
        number = 0
        while not stop.is_set():
            number += 1
            studio.emit(task, first=number)
            stop.wait(0.02)

    worker = Thread(target=work)
    future = studio.open(task, browser)
    if busy:
        worker.start()
        time.sleep(0.3)
    try:
        assert not future.done()
        if ending == "sign_out":
            sign_out(studio.owner, browser)
        elif ending == "replaced":
            sign_in(studio.owner)
        else:
            studio.runtime.pass_time(seconds=901)
        ended.append(time.monotonic())
        text = ends_within(future, CLOSE)
    finally:
        stop.set()
        if busy:
            worker.join()
    assert time.monotonic() - ended[0] < CLOSE
    assert numbers(text)[0] == 1
    assert messages(text)[0].startswith("R3 execution proposal created")


def test_account_sign_out_closes_its_stream_only(studio):
    owner = studio.owner
    task = studio.task()
    owner.http.base_url = "https://127.0.0.1:8000"

    def account(action, **body):
        owner.http.cookies.clear()
        reply = owner.http.post(f"/api/v1/account/{action}", headers=BROWSER, json=body)
        assert reply.status_code == 200, reply.text
        cookie = "; ".join(f"{k}={v}" for k, v in owner.http.cookies.items())
        owner.http.cookies.clear()
        return {**BROWSER, "X-Studio-CSRF": reply.json()["csrf"], "Cookie": cookie}

    code = owner.post("/auth/pairings", 201)["code"]
    first = account("enroll", password="fixture passphrase for owner", code=code)
    second = account("login", password="fixture passphrase for owner")
    gone, kept = studio.open(task, first), studio.open(task, second)
    sign_out(owner, first)
    ends_within(gone, CLOSE)
    assert not kept.done()
    studio.finish(studio.tasks[0])
    assert "rejected" in ends_within(kept, CLOSE)


def test_stream_has_a_maximum_time_and_the_client_can_continue(studio, monkeypatch):
    monkeypatch.setattr(events, "STREAM_SECONDS", 0.6, raising=False)
    task = studio.task()
    studio.emit(task, 2)
    started = time.monotonic()
    text = ends_within(studio.open(task), CLOSE)
    assert 0.5 < time.monotonic() - started < CLOSE
    assert numbers(text) == [1, 2, 3]
    assert "event: error" not in text
    studio.emit(task, 2, first=3)
    assert numbers(ends_within(studio.open(task, position=3), CLOSE)) == [4, 5]


def test_default_limits_match_the_chat_stream():
    assert events.STREAM_SECONDS == 120
    assert events.HEARTBEAT_SECONDS == 10
    assert events.POLL_SECONDS <= 0.5


def test_quiet_stream_sends_a_heartbeat(studio, monkeypatch):
    monkeypatch.setattr(events, "STREAM_SECONDS", 0.8, raising=False)
    monkeypatch.setattr(events, "HEARTBEAT_SECONDS", 0.2, raising=False)
    text = ends_within(studio.open(studio.task()), CLOSE)
    assert text.count(":\n\n") >= 2
    assert numbers(text) == [1]


def test_reconnect_at_every_position(studio):
    task = studio.task()
    studio.emit(task, 9)
    studio.finish(studio.tasks[0])
    last = 11  # Proposal, nine steps, rejection.
    assert numbers(studio.read(task).text) == list(range(1, last + 1))
    for position in range(last + 1):
        text = studio.read(task, position=position).text
        assert numbers(text) == list(range(position + 1, last + 1)), position
    query = studio.owner.http.get(
        f"/api/v1/coding/tasks/{task}/events?cursor=4", headers=studio.owner.native
    )
    assert numbers(query.text) == list(range(5, last + 1))


def test_reconnect_during_a_busy_run_misses_and_repeats_nothing(studio, monkeypatch):
    monkeypatch.setattr(events, "STREAM_SECONDS", 0.15, raising=False)
    task = studio.task()
    total = 40

    def work() -> None:
        for number in range(1, total + 1):
            studio.emit(task, first=number)
            time.sleep(0.02)

    worker = Thread(target=work)
    worker.start()
    got: list[int] = []
    text: list[str] = []
    deadline = time.monotonic() + 15
    try:
        while len(got) < total + 1 and time.monotonic() < deadline:
            future = studio.pool.submit(studio.read, task, None, got[-1] if got else None)
            part = ends_within(future, 5)
            got += numbers(part)
            text += messages(part)
    finally:
        worker.join()
    assert got == list(range(1, total + 2))
    assert text[1:] == [f"step {n}" for n in range(1, total + 1)]


def test_removed_or_unknown_position_asks_for_a_reload(studio):
    task = studio.task()
    studio.emit(task, events_kept() + 5)  # Events 1 to 6 are gone.
    studio.finish(studio.tasks[0])
    last = events_kept() + 7
    for position in (0, 5, last + 1, "x", "-1", "1" * 17):
        reply = studio.read(task, position=position)
        assert reply.status_code == 409, (position, reply.text)
        assert reply.json()["error"]["code"] == "STREAM_RESYNC_REQUIRED"
    first = last - events_kept() + 1
    assert numbers(studio.read(task, position=first - 1).text) == list(range(first, last + 1))
    # Without a position the client starts at the oldest event that is still kept.
    assert numbers(studio.read(task).text) == list(range(first, last + 1))


def events_kept() -> int:
    from ai_assistant.coding.workflow import MAX_PROGRESS_EVENTS

    return MAX_PROGRESS_EVENTS


def test_stream_after_a_restart_asks_for_a_reload(tmp_path, monkeypatch):
    runtime = Runtime(tmp_path, monkeypatch)
    with runtime.boot() as owner:
        owner.native = owner.headers
        studio = Studio(runtime, owner, [], None)
        task = studio.task()
    with runtime.boot() as owner:
        assert owner.get(f"/coding/tasks/{task}")["status"] == "cancelled"
        for extra in ({}, {"Last-Event-ID": "1"}):
            reply = owner.http.get(
                f"/api/v1/coding/tasks/{task}/events", headers=owner.headers | extra
            )
            assert reply.status_code == 409
            assert reply.json()["error"]["code"] == "STREAM_RESYNC_REQUIRED"
        unknown = owner.http.get(f"/api/v1/coding/tasks/{uuid4()}/events", headers=owner.headers)
        assert unknown.status_code == 404


def test_slow_client_is_dropped_and_blocks_nobody(studio):
    """The slow client never takes a byte. It runs through the real ASGI application."""
    task = studio.task()
    owner = studio.owner
    good = studio.open(task)
    opened = Event()

    async def slow() -> float:
        began = 0.0

        async def receive():
            if not opened.is_set():
                opened.set()
                return {"type": "http.request", "body": b"", "more_body": False}
            await asyncio.Event().wait()

        async def send(message) -> None:
            nonlocal began
            if message["type"] == "http.response.body":
                began = began or time.monotonic()
                await asyncio.Event().wait()

        await owner.http.app(
            {
                "type": "http",
                "asgi": {"version": "3.0", "spec_version": "2.3"},
                "http_version": "1.1",
                "method": "GET",
                "scheme": "http",
                "path": f"/api/v1/coding/tasks/{task}/events",
                "raw_path": f"/api/v1/coding/tasks/{task}/events".encode(),
                "query_string": b"",
                "root_path": "",
                "headers": [
                    (b"host", b"127.0.0.1:8000"),
                    (b"authorization", owner.native["Authorization"].encode()),
                ],
                "client": ("127.0.0.1", 50000),
                "server": ("127.0.0.1", 8000),
            },
            receive,
            send,
        )
        return time.monotonic() - began

    blocked = owner.http.portal.start_task_soon(slow)
    try:
        assert opened.wait(2)
        started = time.monotonic()
        studio.emit(task, 20)
        assert time.monotonic() - started < 2  # The run did not wait for the slow client.
        try:
            assert blocked.result(timeout=3) < CLOSE
        except Late:
            pytest.fail("The slow client kept its stream.")
    finally:
        blocked.cancel()
    studio.finish(studio.tasks[0])
    assert numbers(ends_within(good, CLOSE)) == list(range(1, 23))
    assert studio.coding.open_streams() == 0


def test_client_that_falls_behind_is_told_to_reload(studio):
    task = studio.task()

    async def run() -> list[bytes]:
        source = studio._seen[-1].subscribe_coding_events("owner", UUID(task), active=lambda: True)
        got = [await anext(source)]
        await asyncio.to_thread(studio.emit, task, events_kept() + 3)
        got += [chunk async for chunk in source]
        return got

    got = studio.call(run)
    assert numbers(b"".join(got).decode()) == [1]
    assert got[-1] == b'event: error\ndata: {"status":"unavailable"}\n\n'


def test_too_many_clients(studio):
    tasks = [studio.task() for _ in range(5)]
    held = [studio.open(t) for t in (tasks[0], tasks[0])]
    third = studio.pool.submit(studio.read, tasks[0]).result(timeout=CLOSE)
    assert third.status_code == 429
    assert third.json()["error"]["code"] == "STREAM_LIMIT"
    assert third.headers["retry-after"] == "2"
    held += [studio.open(t) for t in tasks[1:4] for _ in range(2)]
    ninth = studio.pool.submit(studio.read, tasks[4]).result(timeout=CLOSE)
    assert (ninth.status_code, ninth.json()["error"]["code"]) == (429, "STREAM_LIMIT")
    studio.finish(studio.tasks[0])
    for future in held[:2]:
        ends_within(future, CLOSE)
    again = studio.open(tasks[4])
    studio.finish_all()
    for future in (*held[2:], again):
        ends_within(future, CLOSE)
    assert studio.coding.open_streams() == 0


def test_place_is_free_again_after_close_drop_or_end(studio):
    """Track C may refuse a stream after asking for it, and then never reads it."""
    task = studio.task()

    async def run() -> None:
        services = studio._seen[-1]

        def ask():
            return services.subscribe_coding_events("owner", UUID(task), active=lambda: True)

        for _ in range(3):
            first, second = ask(), ask()
            with pytest.raises(PublicError) as error:
                ask()
            assert error.value.status == 429
            await first.aclose()
            await first.aclose()
            with pytest.raises(StopAsyncIteration):
                await anext(first)
            del second
            gc.collect()
            assert studio.coding.open_streams() == 0

    studio.call(run)


def test_phone_form_uses_its_own_check(studio):
    """Track C passes its own active(), without an HTTP request or a laptop principal."""
    task = studio.task()

    async def run() -> tuple[list[bytes], float, int]:
        allowed, checks = True, 0

        def active() -> bool:
            nonlocal checks
            checks += 1
            return allowed

        source = studio._seen[-1].subscribe_coding_events(
            "owner", UUID(task), active=active, after=0
        )
        got = [await anext(source)]
        waiting = asyncio.ensure_future(anext(source, b"end"))
        await asyncio.sleep(1.2)
        assert checks >= 3  # At least every half second, also without an event.
        assert not waiting.done()
        allowed = False
        ended = time.monotonic()
        got.append(await asyncio.wait_for(waiting, CLOSE))
        return got, time.monotonic() - ended, checks

    got, seconds, _ = studio.call(run)
    assert numbers(got[0].decode()) == [1]
    assert got[1] == b"end"
    assert seconds <= 0.6

    async def never() -> list[bytes]:
        source = studio._seen[-1].subscribe_coding_events("owner", UUID(task), active=lambda: False)
        return [chunk async for chunk in source]

    assert studio.call(never) == []


def test_other_owner_and_unknown_task_are_not_found(studio):
    task = studio.task()

    async def run() -> None:
        for owner, identifier in (("other", UUID(task)), ("owner", uuid4())):
            with pytest.raises(PublicError) as error:
                studio._seen[-1].subscribe_coding_events(owner, identifier, active=lambda: True)
            assert error.value.status == 404

    studio.call(run)


def test_stream_ends_with_the_run(studio):
    task = studio.task()
    future = studio.open(task)
    studio.owner.decide(studio.tasks[0], "approve")
    text = ends_within(future, 15)
    done = studio.owner.finished(studio.tasks[0])
    assert done["status"] == "ready_for_review"
    assert numbers(text) == list(range(1, len(done["events"]) + 1))
    assert messages(text) == [event["message"] for event in done["events"]]
    assert '"stage": "ready_for_review"' in text
    # A finished task replays its events and ends at once.
    assert studio.read(task).text == text


def test_emergency_stop_ends_the_stream(studio):
    task = studio.task()
    future = studio.open(task)
    studio.owner.post("/system/emergency-stop", action="activate")
    text = ends_within(future, CLOSE)
    assert '"stage": "cancelled"' in text


def test_stream_ends_when_the_last_event_could_not_be_saved(studio, monkeypatch):
    task = studio.task()
    future = studio.open(task)
    state = studio.coding._state[UUID(task)]

    def broken(*_args, **_kwargs):
        raise sqlite3.OperationalError("disk I/O error")

    with monkeypatch.context() as patch:
        patch.setattr(history, "save", broken)
        state.status = "failed"
        with pytest.raises(sqlite3.OperationalError):
            studio.coding._emit(state, "failed", "Synthetic failure.", terminal=True)
    assert numbers(ends_within(future, CLOSE)) == [1]
    assert numbers(ends_within(studio.pool.submit(studio.read, task), CLOSE)) == [1]
