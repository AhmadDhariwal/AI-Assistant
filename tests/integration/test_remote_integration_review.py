"""What the independent review of the joined tracks found (P4_INTEGRATION.md, "Review").

REAL and SIMULATED parts are the same as in test_remote_integration.py. No request leaves the
computer.
"""

import asyncio
import functools
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
from orchestration_fixture import Runtime
from test_http_chat import NATIVE
from test_live_browser_chat import _live_settings, _prepare_live_root
from test_remote_integration import NOW, Joined, joined
from test_remote_stage3_4 import code, make_settings, open_phone_stream
from test_research_synthesis import block_real_network  # noqa: F401

from ai_assistant.api import app as app_module
from ai_assistant.api.auth import Principal
from ai_assistant.api.coordinator import Coordinator
from ai_assistant.api.errors import PublicError
from ai_assistant.api.events import MAX_TOPIC_STREAMS, EventData, EventHub
from ai_assistant.api.planning import EvidenceRef, Step, Workflow, topic
from ai_assistant.api.schemas import MessageRequest
from ai_assistant.remote.authority import MAX_STREAMS, Admitted
from ai_assistant.remote.chatting import chatting_handlers
from ai_assistant.remote.permissions import find
from ai_assistant.remote.reading import (
    _project_coding_detail,
    _project_coding_item,
    reading_handlers,
)
from ai_assistant.storage.database import Database


def hello(request: httpx.Request) -> httpx.Response:
    model = json.loads(request.content)["model"]
    head = {"id": "c-1", "object": "chat.completion.chunk", "created": 1, "model": model}
    usage = {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}
    events: list[dict[str, object]] = [
        {**head, "choices": [{"index": 0, "delta": {"role": "assistant", "content": "Hello"}}]},
        {**head, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
        {**head, "choices": [], "usage": usage},
    ]
    lines = [f"data: {json.dumps(event)}\n\n" for event in events] + ["data: [DONE]\n\n"]
    return httpx.Response(
        200, headers={"content-type": "text/event-stream"}, content="".join(lines).encode()
    )


async def end_session(run: Joined, end: str) -> None:
    if end == "sign_out":
        assert (await run.phone.act("remote.sign_out", {}))[0] == 200
    elif end == "new_sign_in":
        assert (await run.phone.sign_in())[0] == 200
    elif end == "revoke":
        await run.item.controller.revoke_phone()
    elif end == "remote_off":
        await run.item.controller.turn_off()


ENDS = ["sign_out", "new_sign_in", "revoke", "remote_off"]


# H1: a request that was allowed, but still waits, is not carried out after the session ended.


@pytest.mark.parametrize("end", [*ENDS, "nothing"])
async def test_real_paid_message_that_still_waits_is_not_sent_after_the_session_ended(
    monkeypatch, tmp_path: Path, end: str
) -> None:
    calls: list[httpx.Request] = []

    def cloud(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return hello(request)

    hub = EventHub()
    root, path = _prepare_live_root(tmp_path)
    with Database.open(path, trusted_root=root) as database:
        async with joined(
            monkeypatch,
            database,
            _live_settings(enable_live_chat=True),
            clock=lambda: NOW,
            live_transports={"openai": httpx.MockTransport(cloud)},
            events=hub,
        ) as run:
            phone, chat = run.phone, run.services.create_chat("owner", "Cloud")
            where = {"conversation_id": str(chat.id)}
            profile = next(
                item.profile_key
                for item in run.services.live_chat_profiles()
                if item.provider == "openai"
            )
            wanted = {
                "profile_key": profile,
                "text": "Costs money",
                "expected_revision": 1,
                "include_history": True,
            }
            _, review = await phone.act("chats.consent_review", wanted, params=where)
            asked = {**wanted, "confirmed": True, "review_digest": review["context_digest"]}
            _, reply = await phone.confirm("chats.consent", where, asked)
            token = str(reply["confirmation"])
            status, consent = await phone.act(
                "chats.consent", asked, params=where, confirmation=token
            )
            assert status == 200, consent
            run.fresh_minute()
            send = {
                "text": "Costs money",
                "expected_revision": 1,
                "provider_profile": profile,
                "consent_id": consent["consent_id"],
                "consent_digest": consent["context_digest"],
                "include_history": True,
            }
            link = run.item.controller._link
            async with hub.gate:  # The laptop is saving something at the same moment.
                sending = asyncio.create_task(
                    phone.act(
                        "chats.send",
                        send,
                        params=where,
                        idempotency_key="waits",
                        confirmation=token,
                    )
                )
                await asyncio.sleep(0.5)
                assert not sending.done()
                await end_session(run, end)
            await asyncio.gather(sending, return_exceptions=True)
            async with asyncio.timeout(10):
                while link._work:  # An accepted write goes on without the phone.
                    await asyncio.sleep(0.02)
            await run.quiet(str(chat.id))
            messages = run.services.conversation("owner", chat.id, 0, 10).messages
            if end == "nothing":
                assert len(calls) == 1 and [m.role for m in messages] == ["user", "assistant"]
            else:
                assert (calls, messages) == ([], [])


@pytest.mark.parametrize("operation", ["chats.create", "chats.rename", "chats.send"])
async def test_real_other_writes_that_still_wait_are_refused_too(
    monkeypatch, operation: str
) -> None:
    hub = EventHub()
    with Database.open() as database:
        async with joined(monkeypatch, database, make_settings(), events=hub) as run:
            chat = run.services.create_chat("owner", "Old name")
            where = {"conversation_id": str(chat.id)}
            body, params = {
                "chats.create": ({"title": "New"}, {}),
                "chats.rename": ({"title": "New", "expected_revision": 1}, where),
                "chats.send": ({"text": "New", "expected_revision": 1}, where),
            }[operation]
            loop, release = asyncio.get_running_loop(), threading.Event()
            loop.set_default_executor(ThreadPoolExecutor(1, "full-pool"))
            blocked = loop.run_in_executor(None, release.wait)
            async with hub.gate:
                writing = asyncio.create_task(
                    run.phone.act(operation, body, params=params, idempotency_key="waits")
                )
                await asyncio.sleep(0.5)
                assert not writing.done()
                run.item.phones.end_sessions()
                release.set()
                await blocked
            assert code(await writing) == (401, "SESSION_ENDED")
            assert [c.title for c in run.services.chats("owner", 10, 0).items] == ["Old name"]
            assert run.services.conversation("owner", chat.id, 0, 10).messages == []


async def test_real_turning_off_counts_at_once(monkeypatch) -> None:
    """Ending the sessions takes a thread, and all of them can be busy."""
    with Database.open() as database:
        async with joined(monkeypatch, database, make_settings()) as run:
            controller = run.item.controller
            admitted = []
            real = controller._authority._admit

            def admit(call: object) -> Admitted:
                admitted.append(real(call))  # type: ignore[arg-type]
                return admitted[-1]

            monkeypatch.setattr(controller._authority, "_admit", admit)
            assert (await run.phone.act("chats.list", None))[0] == 200
            authority, release = controller._authority, threading.Event()
            assert authority.still(admitted[-1])
            ending = controller._devices.end_sessions
            monkeypatch.setattr(
                controller._devices, "end_sessions", lambda: (release.wait(5), ending())[1]
            )
            turning_off = asyncio.create_task(controller.turn_off())
            async with asyncio.timeout(5):
                while controller._state != "stopping":
                    await asyncio.sleep(0.01)
            try:
                assert not authority.still(admitted[-1])
            finally:
                release.set()
                await turning_off


async def test_real_stop_reply_that_still_waits_is_refused_too(monkeypatch) -> None:
    hub = EventHub()
    with Database.open() as database:
        async with joined(monkeypatch, database, make_settings(), events=hub) as run:
            [where] = await open_turns(run, 1)
            body = {"turn_id": where["turn_id"]}
            params = {"conversation_id": where["conversation_id"]}
            async with hub.gate:
                stopping = asyncio.create_task(run.phone.act("chats.stop", body, params=params))
                await asyncio.sleep(0.5)
                assert not stopping.done()
                run.item.phones.end_sessions()
            assert code(await stopping) == (401, "SESSION_ENDED")
            chat, turn = UUID(str(where["conversation_id"])), UUID(str(where["turn_id"]))
            assert run.services.turn("owner", chat, turn).state != "INTERRUPTED"


# H2: the phone never keeps the laptop's own Emergency Stop waiting.


def direct(hub: EventHub, services: object, operation: str, params: dict[str, object]) -> object:
    admitted = Admitted(
        find(operation, stage=4, fixes=frozenset({"C2", "C3", "C4"})), None, params, None
    )
    return chatting_handlers(services, hub)[operation](Principal("remote", 1), admitted)  # type: ignore[arg-type]


async def test_real_slow_phone_does_not_hold_the_laptops_gate(monkeypatch) -> None:
    hub = EventHub()
    with Database.open() as database:
        async with joined(monkeypatch, database, make_settings(), events=hub, sign_in=False) as run:
            chat = run.services.create_chat("owner", "Slow")
            turn, _ = run.services.submit_message(
                "owner",
                chat.id,
                "k-1",
                MessageRequest(text="Hi", expected_revision=1),
                session="native",
            )
            hub.publish(turn.turn_id, "progress", EventData(status="accepted"))
            stream = await direct(
                hub,
                run.services,
                "chats.events",
                {
                    "conversation_id": str(chat.id),
                    "turn_id": str(turn.turn_id),
                    "cursor": 0,
                },
            )
            for number in range(70):  # More than the hub keeps: the phone was too slow.
                hub.publish(turn.turn_id, "text_delta", EventData(text=f"w{number} "))
            piece = await anext(stream)
            # Until the phone takes this piece, the stream stands still here.
            assert b"unavailable" in piece
            assert not hub.gate.locked()
            assert [rest async for rest in stream] == []
            assert hub._active == 0


@pytest.mark.parametrize("operation", ["chats.send", "chats.stop", "chats.events"])
async def test_real_laptop_stop_does_not_wait_for_a_phone_request_in_a_full_pool(
    monkeypatch, operation: str
) -> None:
    hub = EventHub()
    with Database.open() as database:
        async with joined(monkeypatch, database, make_settings(), events=hub) as run:
            chat = run.services.create_chat("owner", "Busy")
            where = {"conversation_id": str(chat.id)}
            turn, _ = run.services.submit_message(
                "owner",
                chat.id,
                "k-1",
                MessageRequest(text="Hi", expected_revision=1),
                session="native",
            )
            named = {"turn_id": str(turn.turn_id)}
            loop, release = asyncio.get_running_loop(), threading.Event()
            loop.set_default_executor(ThreadPoolExecutor(2, "full-pool"))
            blocked = [loop.run_in_executor(None, release.wait) for _ in range(4)]
            if operation == "chats.events":
                asking = asyncio.create_task(run.phone.act(operation, None, params=where | named))
            elif operation == "chats.stop":
                asking = asyncio.create_task(run.phone.act(operation, named, params=where))
            else:
                other = run.services.create_chat("owner", "Other")
                asking = asyncio.create_task(
                    run.phone.act(
                        operation,
                        {"text": "x", "expected_revision": 1},
                        params={"conversation_id": str(other.id)},
                        idempotency_key="k-2",
                    )
                )
            await asyncio.sleep(0.5)
            try:
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=run.app), base_url="http://127.0.0.1:8000"
                ) as laptop:
                    started = time.monotonic()
                    async with asyncio.timeout(3):
                        reply = await laptop.post(
                            "/api/v1/system/emergency-stop",
                            json={"action": "activate"},
                            headers=NATIVE,
                        )
                assert reply.status_code == 200 and time.monotonic() - started < 3
            finally:
                release.set()
                await asyncio.gather(*blocked)
                await asyncio.wait({asking}, timeout=10)
                asking.cancel()


# M1: a place for a live reply always comes back.


async def open_turns(run: Joined, count: int) -> list[dict[str, object]]:
    turns: list[dict[str, object]] = []
    for number in range(count):
        chat = run.services.create_chat("owner", f"Chat {number}")
        turn, _ = run.services.submit_message(
            "owner",
            chat.id,
            f"key-{number}",
            MessageRequest(text="Hi", expected_revision=1),
            session="native",
        )
        turns.append({"conversation_id": str(chat.id), "turn_id": str(turn.turn_id)})
    return turns


async def test_real_refused_streams_give_their_places_back(monkeypatch) -> None:
    hub = EventHub()
    with Database.open() as database:
        async with joined(monkeypatch, database, make_settings(), events=hub) as run:
            turns = await open_turns(run, 9)
            open_now = []
            for where in turns[:2]:
                hub.publish(UUID(str(where["turn_id"])), "progress", EventData(status="accepted"))
                reader, writer = await open_phone_stream(
                    run.phone, run.item.port, "chats.events", where
                )
                assert b"200" in await asyncio.wait_for(reader.readline(), 5)
                open_now.append(writer)
            before = hub._active
            assert before == 2
            for where in turns[2:]:
                run.fresh_minute()
                assert (await run.phone.act("chats.events", None, params=where))[0] == 429
            assert hub._active == before
            for writer in open_now:
                writer.close()
            async with asyncio.timeout(10):
                while hub._active or run.item.controller._authority.streams:
                    # The reply goes on, so the gateway notices at once that the phone has gone.
                    for where in turns[:2]:
                        hub.publish(
                            UUID(str(where["turn_id"])), "text_delta", EventData(text="more ")
                        )
                    await asyncio.sleep(0.05)


async def test_real_streams_above_the_phones_own_limit_give_their_places_back(monkeypatch) -> None:
    """Here the hub still has a place, and the link itself refuses."""
    hub = EventHub()
    with Database.open() as database:
        async with joined(monkeypatch, database, make_settings(), events=hub) as run:
            authority = run.item.controller._authority
            monkeypatch.setattr(authority, "_streams", {1: MAX_STREAMS})
            for where in await open_turns(run, 3):
                refused = code(await run.phone.act("chats.events", None, params=where))
                assert refused == (429, "TOO_MANY_STREAMS")
            assert (hub._active, authority.streams) == (0, MAX_STREAMS)


class Closing:
    """A live reply that needs a moment to close."""

    def __init__(self) -> None:
        self.asked, self.closed = asyncio.Event(), asyncio.Event()

    def __aiter__(self) -> "Closing":
        return self

    async def __anext__(self) -> bytes:
        self.asked.set()
        await asyncio.Event().wait()
        raise StopAsyncIteration

    async def aclose(self) -> None:
        await asyncio.sleep(0.05)
        self.closed.set()


async def test_real_second_cancel_does_not_stop_the_closing_half_way(monkeypatch) -> None:
    """Turning off ends every request twice: first ``refuse``, then ``close``."""
    with Database.open() as database:
        async with joined(monkeypatch, database, make_settings()) as run:
            link, source = run.item.controller._link, Closing()

            async def handler(principal: Principal, admitted: Admitted) -> object:
                return source

            link._handlers = {**link._handlers, "chats.events": handler}
            where = {"conversation_id": str(uuid4()), "turn_id": str(uuid4())}
            asking = asyncio.create_task(run.phone.act("chats.events", None, params=where))
            await asyncio.wait_for(source.asked.wait(), 5)
            task = next(iter(link._open.values())).task
            task.cancel()
            await asyncio.sleep(0.01)
            task.cancel()
            await asyncio.wait_for(source.closed.wait(), 5)
            await asyncio.gather(asking, return_exceptions=True)


@pytest.mark.parametrize("cancels", [1, 2])
async def test_real_stream_cancelled_at_the_moment_it_is_ready_gives_its_place_back(
    monkeypatch, cancels: int
) -> None:
    hub = EventHub()
    with Database.open() as database:
        async with joined(monkeypatch, database, make_settings(), events=hub) as run:
            [where] = await open_turns(run, 1)
            link = run.item.controller._link
            real = link._handlers["chats.events"]

            async def handler(principal: Principal, admitted: Admitted) -> object:
                stream = await real(principal, admitted)
                task = next(iter(link._open.values())).task
                for _ in range(cancels):  # A cancel from the phone, then remote access ends.
                    asyncio.get_running_loop().call_soon(task.cancel)
                return stream

            link._handlers = {**link._handlers, "chats.events": handler}
            assert (await run.phone.act("chats.events", None, params=where))[0] == 503
            async with asyncio.timeout(5):
                while hub._active or run.item.controller._authority.streams:
                    await asyncio.sleep(0.02)
            assert hub._turns[UUID(str(where["turn_id"]))].subscribers == 0


async def test_real_open_stream_cancelled_twice_gives_its_place_back(monkeypatch) -> None:
    """Turning off ends every request twice: first ``refuse``, then ``close``."""
    hub = EventHub()
    with Database.open() as database:
        async with joined(monkeypatch, database, make_settings(), events=hub) as run:
            [where] = await open_turns(run, 1)
            hub.publish(UUID(str(where["turn_id"])), "progress", EventData(status="accepted"))
            reader, writer = await open_phone_stream(
                run.phone, run.item.port, "chats.events", where
            )
            assert b"200" in await asyncio.wait_for(reader.readline(), 5)
            task = next(iter(run.item.controller._link._open.values())).task
            task.cancel()
            await asyncio.sleep(0)
            task.cancel()
            async with asyncio.timeout(5):
                while hub._active or run.item.controller._authority.streams:
                    await asyncio.sleep(0.02)
            writer.close()


# M2: no file paths and no fingerprints of files on the phone.


def test_real_workflows_show_no_paths_on_the_phone(tmp_path: Path, monkeypatch) -> None:
    found: dict[str, object] = {}
    real = app_module.install_workflows

    def install(app: object, coordinator: object, *others: object) -> object:
        found["coordinator"] = coordinator
        return real(app, coordinator, *others)  # type: ignore[arg-type]

    monkeypatch.setattr(app_module, "install_workflows", install)
    runtime = Runtime(tmp_path, monkeypatch)
    with runtime.boot() as owner:
        owner.open_chat()
        plan = owner.start(owner.ask("Inspect the workspace for authentication documentation"))
        evidence = [item for step in plan["steps"] for item in step["evidence"]]
        assert evidence  # Otherwise this test would prove nothing.
        coordinator = found["coordinator"]
        handlers = reading_handlers(coordinator.services, coordinator)  # type: ignore[attr-defined]
        for name, params in (
            ("workflows.list", {}),
            ("workflows.read", {"identifier": plan["id"]}),
        ):
            admitted = Admitted(find(name, stage=3), None, params, None)

            async def read(name: str = name, admitted: Admitted = admitted) -> bytes:
                reply = await handlers[name](Principal("remote", 1), admitted)
                assert isinstance(reply, bytes)
                return reply

            reply = owner.http.portal.call(read).decode()
            assert plan["id"] in reply
            for item in evidence:
                assert item["origin"] not in reply, name
                assert item["content_sha256"][:12] not in reply, name
            assert '"result"' not in reply and '"reason"' not in reply, name


async def test_real_coding_shows_no_words_of_the_coding_agent(monkeypatch) -> None:
    """Its last message is free text and usually names the changed files."""
    words = "Changed src/secret_plan.py and D:\\Work\\notes.txt."
    detail = {
        "task_id": str(uuid4()),
        "goal": "Fix the test",
        "status": "COMPLETED",
        "summary": words,
        "proposed_changes": [{"path": "src/secret_plan.py"}],
        "error_code": None,
    }
    view = _project_coding_detail(detail)
    assert "secret_plan" not in json.dumps(view) and "notes.txt" not in json.dumps(view)
    assert "summary" not in view and view["changed_file_count"] == 1


def test_real_coding_goal_of_a_workflow_shows_only_the_owners_words() -> None:
    """A workflow adds what it collected to the goal: a model's summary, sources and hashes."""
    step = functools.partial(Step, permission="p", verification="v")
    digest, now = "ab" * 32, datetime(2026, 12, 27, tzinfo=UTC)
    source = EvidenceRef(
        citation_id="E1",
        kind="workspace",
        origin="workspace/demo/secret_plan.md",
        start_line=1,
        end_line=9,
        content_sha256=digest,
        excerpt_sha256=digest,
    )
    words = "It is checked in demo/secret_plan.md [1]."
    steps = [
        step(action="retrieve", depends_on=[], status="completed", evidence=[source]),
        step(action="synthesize", depends_on=[0], status="completed", output=words),
        step(action="code", depends_on=[1]),
    ]
    plan = Workflow(
        id=uuid4(),
        conversation_id=uuid4(),
        objective="Fix the login",
        intent="code",
        provider=None,
        model=None,
        workspace_id="demo",
        steps=steps,
        created_at=now,
        updated_at=now,
        deadline=now + timedelta(hours=1),
        generation=1,
    )
    goal = Coordinator._goal(object.__new__(Coordinator), plan, steps[2], "demo")
    assert "secret_plan" in goal  # Otherwise this test would prove nothing.
    view = _project_coding_detail({"goal": goal})
    assert view["goal"] == topic(plan.objective, "code").strip()
    assert _project_coding_item({"goal": goal[:160]})["goal"] == view["goal"]


# L2: the phone has its own places, so it cannot use up those of the laptop's page.


async def test_real_two_phone_streams_leave_the_laptop_its_places(monkeypatch) -> None:
    hub = EventHub()
    with Database.open() as database:
        async with joined(monkeypatch, database, make_settings(), events=hub) as run:
            [where] = await open_turns(run, 1)
            turn = UUID(str(where["turn_id"]))
            hub.publish(turn, "progress", EventData(status="accepted"))
            writers = []
            for _ in range(2):
                reader, writer = await open_phone_stream(
                    run.phone, run.item.port, "chats.events", where
                )
                assert b"200" in await asyncio.wait_for(reader.readline(), 5)
                writers.append(writer)
            for _ in range(MAX_TOPIC_STREAMS):
                hub.subscribe(turn, None)
            with pytest.raises(PublicError) as refused:  # The laptop's own limit is unchanged.
                hub.subscribe(turn, None)
            assert refused.value.code == "STREAM_LIMIT"
            for writer in writers:
                writer.close()


async def test_real_old_session_name_is_worth_nothing_without_the_session(
    monkeypatch, tmp_path: Path
) -> None:
    """The consent belongs to ``phone:1:1``. Its name alone must not be enough after sign-out."""
    root, path = _prepare_live_root(tmp_path)
    with Database.open(path, trusted_root=root) as database:
        async with joined(
            monkeypatch,
            database,
            _live_settings(enable_live_chat=True),
            clock=lambda: NOW,
            live_transports={"openai": httpx.MockTransport(hello)},
        ) as run:
            chat = run.services.create_chat("owner", "Cloud")
            where = {"conversation_id": str(chat.id)}
            seen: list[Admitted] = []
            real = run.services.request_live_consent

            @functools.wraps(real)
            def consent(*args: object, **kwargs: object) -> object:
                return real(*args, **kwargs)  # type: ignore[arg-type]

            monkeypatch.setattr(run.services, "request_live_consent", consent)
            admit = run.item.controller._authority._admit

            def admitted(call: object) -> Admitted:
                seen.append(admit(call))  # type: ignore[arg-type]
                return seen[-1]

            monkeypatch.setattr(run.item.controller._authority, "_admit", admitted)
            wanted = {
                "profile_key": run.services.live_chat_profiles()[0].profile_key,
                "text": "Hello",
                "expected_revision": 1,
                "include_history": True,
            }
            _, review = await run.phone.act("chats.consent_review", wanted, params=where)
            asked = {**wanted, "confirmed": True, "review_digest": review["context_digest"]}
            _, token = await run.phone.confirm("chats.consent", where, asked)
            _, granted = await run.phone.act(
                "chats.consent", asked, params=where, confirmation=str(token["confirmation"])
            )
            last = seen[-1]
            assert last.operation.name == "chats.consent" and last.device is not None
            # The end of a session also deletes its consents. Here, the check alone must be enough.
            monkeypatch.setattr(run.services, "drop_phone_approvals", lambda live: None)
            session = f"phone:{last.device.id}:{last.device.session}"
            assert (await run.phone.act("remote.sign_out", {}))[0] == 200
            body = MessageRequest(
                text="Hello",
                expected_revision=1,
                provider_profile=wanted["profile_key"],
                consent_id=granted["consent_id"],
                consent_digest=granted["context_digest"],
                include_history=True,
            )
            authority = run.item.controller._authority
            with pytest.raises(PublicError) as refused:
                run.services.submit_message(
                    "owner",
                    chat.id,
                    str(uuid4()),
                    body,
                    session=session,
                    still=lambda: authority.still(last),
                )
            assert (refused.value.status, refused.value.code) == (401, "SESSION_ENDED")
