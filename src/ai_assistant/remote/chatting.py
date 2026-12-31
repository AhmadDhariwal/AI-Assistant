"""Stage 4 remote handlers: chat creation, rename, consent review, cloud send, stop, and events.

Uses Track B's exact C3/C4 signatures from docs/phase-4/P4_TRACK_B.md. Production code fails
closed with 503 NOT_AVAILABLE whenever the underlying Services instance does not provide them.
"""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import AsyncGenerator, AsyncIterator, Callable
from time import monotonic
from typing import TYPE_CHECKING, Any, Literal
from uuid import UUID

from ai_assistant.api.auth import Principal
from ai_assistant.api.errors import PublicError
from ai_assistant.api.events import EventData, EventHub, EventStatus
from ai_assistant.api.schemas import (
    ChatConsentRequest,
    ChatReviewRequest,
    ConversationRenameRequest,
    ConversationRequest,
    MessageRequest,
    StopTurnRequest,
    TurnView,
)
from ai_assistant.remote.authority import Admitted
from ai_assistant.remote.link import Handler, Reply
from ai_assistant.remote.permissions import Refused
from ai_assistant.remote.reading import (
    encode_json,
    pick,
    project_chat_summary,
    project_turn,
    refuse_error,
)

if TYPE_CHECKING:
    from ai_assistant.api.services import Services

_CONSENT_REVIEW_FIELDS = (
    "provider",
    "model",
    "conversation_revision",
    "context_digest",
    "max_reservation_micro_usd",
)
_CONSENT_MESSAGE_FIELDS = ("role", "text")
_CONSENT_RESPONSE_FIELDS = (
    "consent_id",
    "profile_key",
    "provider",
    "model",
    "conversation_revision",
    "included_message_count",
    "context_digest",
    "expires_at",
)
_STREAM_DEADLINE_SECONDS = 120.0
_STREAM_MAX_BYTES = 256 * 1024


def _session_key(admitted: Admitted) -> str:
    """Build the phone session key matching Track B's C3 contract."""
    device = admitted.device
    if device is None or device.id <= 0 or device.session <= 0:
        raise Refused(401, "UNAUTHORIZED")
    return f"phone:{device.id}:{device.session}"


def _has_param(fn: object, name: str) -> bool:
    try:
        return name in inspect.signature(fn).parameters  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False


def _uuid_param(admitted: Admitted, name: str) -> UUID:
    raw = admitted.params.get(name)
    if not isinstance(raw, str):
        raise Refused(422, "INVALID_INPUT")
    try:
        return UUID(raw)
    except ValueError:
        raise Refused(422, "INVALID_INPUT") from None


def _require_key(admitted: Admitted) -> str:
    if not admitted.key:
        raise Refused(422, "IDEMPOTENCY_KEY_REQUIRED")
    return admitted.key


def _require_body(admitted: Admitted) -> dict[str, object]:
    if not isinstance(admitted.body, dict):
        raise Refused(422, "INVALID_INPUT")
    return admitted.body


def _project_consent_review(raw: dict[str, object]) -> dict[str, object]:
    result = pick(raw, _CONSENT_REVIEW_FIELDS)
    messages = raw.get("messages")
    result["messages"] = [
        pick(item, _CONSENT_MESSAGE_FIELDS)
        for item in (messages if isinstance(messages, list) else ())
        if isinstance(item, dict)
    ]
    return result


def _project_models(services: Services) -> dict[str, object]:
    status = services.status()
    warnings = {item.profile_key: item for item in status.price_warnings}
    models: list[dict[str, object]] = []
    for local in status.local_chat_profiles:
        models.append(
            {
                "profile_key": local.profile_key,
                "provider": local.provider,
                "model": local.model,
                "label": local.label,
                "kind": "local",
                "max_reservation_micro_usd": 0,
                "price_expired": False,
                "price_expires_at": None,
            }
        )
    for live in status.live_chat_profiles:
        warning = warnings.get(live.profile_key)
        models.append(
            {
                "profile_key": live.profile_key,
                "provider": live.provider,
                "model": live.model,
                "label": live.label,
                "kind": "cloud",
                "max_reservation_micro_usd": live.max_reservation_micro_usd,
                "price_expired": bool(warning.expired) if warning is not None else False,
                "price_expires_at": (
                    warning.expires_at.isoformat() if warning is not None else None
                ),
            }
        )
    expired = [
        {
            "profile_key": warning.profile_key,
            "provider": warning.provider,
            "model": warning.model,
            "expires_at": warning.expires_at.isoformat(),
        }
        for warning in status.price_warnings
        if warning.expired
    ]
    return {
        "mock": bool(status.configured_providers.get("mock", False)),
        "explicit_selection": bool(status.explicit_model_selection),
        "models": models,
        "expired_models": expired,
    }


def _wrap(action: Callable[[Principal, Admitted], object]) -> Handler:
    async def handle(principal: Principal, admitted: Admitted) -> Reply:
        try:
            payload = await asyncio.to_thread(action, principal, admitted)
            return encode_json(payload)
        except Exception as exc:
            raise refuse_error(exc) from None

    return handle


def _allowed_after_stop(kind: str, data: EventData) -> bool:
    return kind in {"done", "error"} or (kind == "progress" and data.status == "stop_requested")


def chatting_handlers(services: Services, hub: EventHub) -> dict[str, Handler]:
    """Return the 7 Stage 4 TABLE handlers plus ``remote.models``."""

    def remote_models(_: Principal, __: Admitted) -> object:
        return _project_models(services)

    def chats_create(principal: Principal, admitted: Admitted) -> object:
        key = _require_key(admitted)
        if not _has_param(services.create_chat, "key"):
            raise Refused(503, "NOT_AVAILABLE")
        req = ConversationRequest.model_validate(_require_body(admitted))
        create_fn = services.create_chat
        created = cast_call(create_fn, principal.owner_id, req.title, key=key)
        if isinstance(created, tuple):
            created = created[0]
        return project_chat_summary(created.model_dump(mode="json"))

    def chats_rename(principal: Principal, admitted: Admitted) -> object:
        chat_id = _uuid_param(admitted, "conversation_id")
        req = ConversationRenameRequest.model_validate(_require_body(admitted))
        updated = services.rename_chat(principal.owner_id, chat_id, req)
        return project_chat_summary(updated.model_dump(mode="json"))

    def chats_consent_review(principal: Principal, admitted: Admitted) -> object:
        chat_id = _uuid_param(admitted, "conversation_id")
        req = ChatReviewRequest.model_validate(_require_body(admitted))
        review = services.review_live_consent(principal.owner_id, chat_id, req)
        return _project_consent_review(review.model_dump(mode="json"))

    def chats_consent(principal: Principal, admitted: Admitted) -> object:
        chat_id = _uuid_param(admitted, "conversation_id")
        session = _session_key(admitted)
        if not _has_param(services.request_live_consent, "session"):
            raise Refused(503, "NOT_AVAILABLE")
        req = ChatConsentRequest.model_validate(_require_body(admitted))
        consent = cast_call(
            services.request_live_consent,
            principal.owner_id,
            chat_id,
            req,
            session=session,
        )
        return pick(consent.model_dump(mode="json"), _CONSENT_RESPONSE_FIELDS)

    async def chats_send(principal: Principal, admitted: Admitted) -> Reply:
        try:
            chat_id = _uuid_param(admitted, "conversation_id")
            key = _require_key(admitted)
            session = _session_key(admitted)
            req = MessageRequest.model_validate(_require_body(admitted))
            if req.mode != "conversation":
                raise Refused(403, "LAPTOP_ONLY")
            has_session_param = _has_param(services.submit_message, "session")
            if not has_session_param:
                raise Refused(503, "NOT_AVAILABLE")

            def submit() -> tuple[TurnView, bool]:
                result = cast_call(
                    services.submit_message,
                    principal.owner_id,
                    chat_id,
                    key,
                    req,
                    session=session,
                )
                return result  # type: ignore[no-any-return]

            async with hub.gate:
                turn, replay = await asyncio.to_thread(submit)
                if replay:
                    return encode_json(project_turn(turn.model_dump(mode="json")))
                hub.publish(turn.turn_id, "progress", EventData(status="accepted"))
                async_turn = (
                    services.has_live_turn(turn.turn_id)
                    or services.has_local_turn(turn.turn_id)
                    or services.has_direct_turn(turn.turn_id)
                )
                if not async_turn and not services.mock:
                    hub.publish(turn.turn_id, "progress", EventData(status="unavailable"))
                    return encode_json(project_turn(turn.model_dump(mode="json")))

            identifier = turn.turn_id

            async def delta(fragment: str) -> None:
                async with hub.gate:
                    hub.publish(identifier, "text_delta", EventData(text=fragment))

            if async_turn:

                async def on_started() -> None:
                    async with hub.gate:
                        hub.publish(identifier, "progress", EventData(status="started"))

                async def on_complete(result: TurnView, error_status: EventStatus | None) -> None:
                    async with hub.gate:
                        if result.state == "FAILED":
                            hub.publish(
                                identifier, "error", EventData(status=error_status or "failed")
                            )
                        elif result.state == "INTERRUPTED":
                            hub.stop(identifier, terminal=True)
                        else:
                            hub.publish(identifier, "done", EventData(status="completed"))

                services.schedule_turn(
                    principal.owner_id,
                    chat_id,
                    turn,
                    req,
                    delta,
                    on_started=on_started,
                    on_complete=on_complete,
                )
                return encode_json(project_turn(turn.model_dump(mode="json")))

            result = await asyncio.shield(
                services.schedule_turn(principal.owner_id, chat_id, turn, req, delta)
            )
            async with hub.gate:
                if result.linked_task_id is not None:
                    hub.publish(
                        identifier,
                        "progress",
                        EventData(status="started", task_id=result.linked_task_id),
                    )
                elif result.state == "FAILED":
                    hub.publish(identifier, "error", EventData(status="failed"))
                elif result.state == "INTERRUPTED":
                    hub.stop(identifier, terminal=True)
                else:
                    hub.publish(identifier, "done", EventData(status="completed"))
            return encode_json(project_turn(result.model_dump(mode="json")))
        except Exception as exc:
            raise refuse_error(exc) from None

    async def chats_stop(principal: Principal, admitted: Admitted) -> Reply:
        try:
            chat_id = _uuid_param(admitted, "conversation_id")
            req = StopTurnRequest.model_validate(_require_body(admitted))
            async with hub.gate:
                turn, requested, terminal = await asyncio.to_thread(
                    services.stop_turn, principal.owner_id, chat_id, req.turn_id
                )
                if requested:
                    hub.stop(req.turn_id, terminal=terminal)
                    services.cancel_turn(req.turn_id)
                return encode_json(project_turn(turn.model_dump(mode="json")))
        except Exception as exc:
            raise refuse_error(exc) from None

    async def chats_events(principal: Principal, admitted: Admitted) -> Reply:
        try:
            chat_id = _uuid_param(admitted, "conversation_id")
            turn_id = _uuid_param(admitted, "turn_id")
            raw_cursor = admitted.params.get("cursor")
            cursor: int | None = None
            if raw_cursor is not None:
                if type(raw_cursor) is not int or not 0 <= raw_cursor <= 2**53 - 1:
                    raise Refused(422, "INVALID_INPUT")
                cursor = raw_cursor

            async with hub.gate:
                turn = await asyncio.to_thread(services.turn, principal.owner_id, chat_id, turn_id)
                topic, position = hub.subscribe(turn_id, cursor)
                try:
                    if (
                        turn.linked_task_id is None
                        and turn.state in {"COMPLETED", "FAILED", "INTERRUPTED"}
                        and not topic.terminal
                    ):
                        if turn.state == "FAILED":
                            hub.publish(
                                turn_id,
                                "error",
                                EventData(status=services.turn_error_status(turn_id)),
                            )
                        else:
                            terminal_status: Literal["completed", "interrupted"] = (
                                "completed" if turn.state == "COMPLETED" else "interrupted"
                            )
                            hub.publish(turn_id, "done", EventData(status=terminal_status))
                except BaseException:
                    topic.subscribers -= 1
                    hub._active -= 1
                    raise
        except PublicError as exc:
            if exc.code == "STREAM_LIMIT":
                raise Refused(429, "TOO_MANY_STREAMS") from None
            raise refuse_error(exc) from None
        except Exception as exc:
            raise refuse_error(exc) from None

        def project() -> tuple[str, UUID, list[UUID]] | None:
            current = services.turn(principal.owner_id, chat_id, turn_id)
            if current.linked_task_id is None:
                if current.state == "FAILED":
                    return (f"FAILED:{services.turn_error_status(turn_id)}", turn_id, [])
                return (current.state, turn_id, [])
            task = services.task(principal.owner_id, current.linked_task_id)
            return (task.status, task.task_id, task.pending_approval_ids)

        return _EventStream(hub, topic, turn_id, position, project)

    return {
        "remote.models": _wrap(remote_models),
        "chats.create": _wrap(chats_create),
        "chats.rename": _wrap(chats_rename),
        "chats.consent_review": _wrap(chats_consent_review),
        "chats.consent": _wrap(chats_consent),
        "chats.send": chats_send,
        "chats.stop": chats_stop,
        "chats.events": chats_events,
    }


def cast_call(fn: Callable[..., Any], *args: object, **kwargs: object) -> Any:
    return fn(*args, **kwargs)


class _EventStream(AsyncIterator[bytes]):
    """Async iterator that always releases EventHub counters, even if never iterated."""

    def __init__(
        self,
        hub: EventHub,
        topic: Any,
        turn_id: UUID,
        position: int,
        project: Callable[[], tuple[str, UUID, list[UUID]] | None],
    ) -> None:
        self._hub = hub
        self._topic = topic
        self._turn_id = turn_id
        self._position = position
        self._project = project
        self._released = False
        self._gen: AsyncGenerator[bytes, None] = self._run()

    def _release(self) -> None:
        if not self._released:
            self._released = True
            self._topic.subscribers -= 1
            self._hub._active -= 1

    async def _run(self) -> AsyncGenerator[bytes, None]:
        deadline = monotonic() + _STREAM_DEADLINE_SECONDS
        remaining = _STREAM_MAX_BYTES
        next_projection = 0.0
        current_pos = self._position
        try:
            while monotonic() < deadline and remaining > 0:
                if not self._topic.terminal and monotonic() >= next_projection:
                    try:
                        snapshot = await asyncio.to_thread(self._project)
                    except Exception:
                        yield b'event: error\ndata: {"status":"unavailable"}\n\n'
                        break
                    next_projection = monotonic() + 0.25
                    if snapshot is not None:
                        async with self._hub.gate:
                            self._hub.project(self._turn_id, snapshot)
                entry = None
                async with self._hub.gate:
                    if self._topic.entries and current_pos < self._topic.entries[0].number - 1:
                        yield b'event: error\ndata: {"status":"unavailable"}\n\n'
                        break
                    entry = next(
                        (item for item in self._topic.entries if item.number > current_pos),
                        None,
                    )
                    if entry is not None:
                        current_pos = entry.number
                        if not self._topic.stopped or _allowed_after_stop(entry.kind, entry.data):
                            chunk = entry.encode()
                            if len(chunk) > remaining:
                                break
                            remaining -= len(chunk)
                        else:
                            chunk = None
                    elif self._topic.terminal:
                        break
                    else:
                        chunk = None
                if chunk is not None:
                    yield chunk
                await asyncio.sleep(0.1 if entry is None else 0)
        finally:
            self._release()

    def __aiter__(self) -> _EventStream:
        return self

    async def __anext__(self) -> bytes:
        try:
            return await self._gen.__anext__()
        except StopAsyncIteration:
            self._release()
            raise

    async def aclose(self) -> None:
        try:
            await self._gen.aclose()
        finally:
            self._release()
