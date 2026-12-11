"""Offline CHAT-01 and CHAT-02 domain behavior."""

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from ai_assistant.domain.conversations import ConversationManager, ExplicitAction, TurnSubmission
from ai_assistant.domain.lifecycle import (
    IdempotencyConflict,
    IllegalTransition,
    IntakeAdmission,
    NotFound,
    StaleVersion,
    TaskIntake,
)
from ai_assistant.domain.tasks import TaskManager
from ai_assistant.storage.conversations import ConversationRepository
from ai_assistant.storage.database import Database
from ai_assistant.storage.records import Conversation
from ai_assistant.storage.repositories import TaskRepository

OWNER = "fixture"
NOW = datetime(2026, 12, 7, 9, tzinfo=UTC)
ADMISSION = IntakeAdmission(deadline=NOW + timedelta(minutes=10))


@pytest.fixture
def chat() -> Iterator[tuple[Database, ConversationManager, Conversation]]:
    with Database.open() as database:
        conversation = Conversation(
            id=uuid4(), owner_id=OWNER, title="example", created_at=NOW, updated_at=NOW
        )
        ConversationRepository(database).create(conversation)
        yield database, ConversationManager(database), conversation


def _input(identifier: UUID) -> TurnSubmission:
    return TurnSubmission(
        conversation_id=identifier,
        request_key="request",
        expected_revision=1,
        text="Review the synthetic file",
        mode="action",
    )


def test_chat01_concurrent_replay_revision_and_closed_intake(
    chat: tuple[Database, ConversationManager, Conversation],
) -> None:
    database, manager, conversation = chat
    request = _input(conversation.id)
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(lambda _: manager.submit(OWNER, request, NOW), range(3)))
    assert len({turn.id for turn, _ in results}) == 1
    assert sum(not replay for _, replay in results) == 1
    assert len(ConversationRepository(database).history(OWNER, conversation.id)) == 1
    with pytest.raises(IdempotencyConflict):
        manager.submit(OWNER, request.model_copy(update={"text": "Other"}), NOW)
    with pytest.raises(StaleVersion):
        manager.submit(OWNER, request.model_copy(update={"request_key": "Next"}), NOW)
    with pytest.raises(IllegalTransition):
        manager.submit(
            OWNER, request.model_copy(update={"request_key": "Next", "expected_revision": 2}), NOW
        )
    with pytest.raises(NotFound):
        manager.submit("other-owner", request, NOW)
    with pytest.raises(ValidationError):
        TurnSubmission.model_validate({**request.model_dump(), "role": "assistant"})


def test_chat02_explicit_handoff_once_and_generation_stop_leaves_task_queued(
    chat: tuple[Database, ConversationManager, Conversation],
) -> None:
    database, manager, conversation = chat
    request = _input(conversation.id)
    turn, _ = manager.submit(OWNER, request, NOW)
    running = manager.claim_generation(OWNER, conversation.id, turn.id, 2, NOW)
    assert running.user_message_id is not None
    action = ExplicitAction(
        user_message_id=running.user_message_id,
        confirmation_ref="explicit",
        request=TaskIntake(instruction=request.text),
    )
    with pytest.raises(IllegalTransition):
        wrong = action.model_copy(update={"request": TaskIntake(instruction="Invented action")})
        manager.handoff(OWNER, conversation.id, turn.id, 3, wrong, ADMISSION, NOW)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                lambda _: manager.handoff(
                    OWNER, conversation.id, turn.id, 3, action, ADMISSION, NOW
                ),
                range(2),
            )
        )
    assert sum(not replay for _, replay in results) == 1
    task = results[0][0]
    assert results[1][0] == task
    stopped = manager.stop_generation(OWNER, conversation.id, turn.id, 4, NOW)
    assert stopped.state == "STOP_REQUESTED" and stopped.linked_task_id == task.id
    assert manager.stop_generation(OWNER, conversation.id, turn.id, 4, NOW) == stopped
    with pytest.raises(StaleVersion):
        manager.finish_generation(
            OWNER, conversation.id, turn.id, 4, "COMPLETED", NOW, text="late response"
        )
    with pytest.raises(IllegalTransition):
        manager.finish_generation(
            OWNER, conversation.id, turn.id, 5, "COMPLETED", NOW, text="late response"
        )
    interrupted = manager.finish_stop(
        OWNER,
        conversation.id,
        turn.id,
        5,
        "synthetic_cleanup",
        NOW,
        partial_text="Authorized partial text",
    )
    assert interrupted.state == "INTERRUPTED"
    tasks = TaskManager(TaskRepository(database))
    assert tasks.detail(OWNER, task.id)[0].status == "QUEUED"
    assert tasks.request_cancel(OWNER, task.id, NOW).status == "CANCEL_REQUESTED"
    assert ConversationRepository(database).history(OWNER, conversation.id)[-1].disposition == (
        "interrupted"
    )
    assert manager.handoff(OWNER, conversation.id, turn.id, 3, action, ADMISSION, NOW)[1] is True


def test_chat02_stop_wins_before_handoff_and_restart_quarantines_running_turn(
    chat: tuple[Database, ConversationManager, Conversation],
) -> None:
    database, manager, conversation = chat
    request = _input(conversation.id)
    turn, _ = manager.submit(OWNER, request, NOW)
    running = manager.claim_generation(OWNER, conversation.id, turn.id, 2, NOW)
    assert running.user_message_id is not None
    manager.reconcile_startup(NOW)
    manager.reconcile_startup(NOW)
    stopped = manager.stop_generation(OWNER, conversation.id, turn.id, 3, NOW)
    assert stopped.state == "STOP_REQUESTED"
    action = ExplicitAction(
        user_message_id=running.user_message_id,
        confirmation_ref="explicit",
        request=TaskIntake(instruction=request.text),
    )
    with pytest.raises(IllegalTransition):
        manager.handoff(OWNER, conversation.id, turn.id, 4, action, ADMISSION, NOW)
    assert TaskManager(TaskRepository(database)).list_tasks(OWNER) == []
    assert len(ConversationRepository(database).history(OWNER, conversation.id)) == 1


def test_chat02_queued_turn_is_interrupted_after_restart_without_launch(
    chat: tuple[Database, ConversationManager, Conversation],
) -> None:
    _, manager, conversation = chat
    request = _input(conversation.id)
    turn, _ = manager.submit(OWNER, request, NOW)
    manager.reconcile_startup(NOW)
    recovered, replay = manager.submit(OWNER, request, NOW)
    assert replay and recovered.id == turn.id and recovered.state == "INTERRUPTED"
