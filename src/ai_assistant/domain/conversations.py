"""Conversation lifecycle, separate from action task state."""

import sqlite3
from typing import Literal
from uuid import UUID, uuid4

from pydantic import Field, TypeAdapter

from ai_assistant.domain.lifecycle import (
    TURN_TRANSITIONS,
    IdempotencyConflict,
    IllegalTransition,
    IntakeAdmission,
    Key,
    NotFound,
    Ref,
    StaleVersion,
    TaskIntake,
    Text,
    require_transition,
)
from ai_assistant.domain.tasks import intake, load_task, require_unstopped
from ai_assistant.storage.conversations import ConversationRepository
from ai_assistant.storage.database import Database
from ai_assistant.storage.records import (
    AuditEntry,
    Conversation,
    Message,
    Positive,
    Record,
    Task,
    Timestamp,
    Turn,
    TurnIntake,
    TurnMode,
    TurnState,
)
from ai_assistant.storage.repositories import Conflict, TaskRecords


class TurnSubmission(Record):
    conversation_id: UUID
    request_key: Key = Field(repr=False)
    expected_revision: Positive
    text: Text = Field(repr=False)
    mode: TurnMode = "auto"
    provider_profile: str | None = None
    include_history: bool = True


class ExplicitAction(Record):
    """Trusted confirmation of explicit action intent in a stored user message."""

    user_message_id: UUID
    confirmation_ref: Ref
    request: TaskIntake


class ConversationManager:
    def __init__(self, database: Database) -> None:
        self._database = database
        self._repository = ConversationRepository(database)

    def submit(self, owner: str, submission: TurnSubmission, at: Timestamp) -> tuple[Turn, bool]:
        submission = TurnSubmission.model_validate(submission)

        def submit(connection: sqlite3.Connection) -> tuple[Turn, bool]:
            conversation = self._conversation(connection, owner, submission.conversation_id)
            replay = self._repository.turn_key_exists(
                connection, conversation.id, submission.request_key
            )
            if not replay:
                require_unstopped(TaskRecords(connection))
                self._revision(conversation, submission.expected_revision)
                if at < conversation.updated_at:
                    raise StaleVersion("Conversation timestamp would move backwards.")
            try:
                turn = self._repository.queue_turn(
                    TurnIntake(
                        conversation_id=conversation.id,
                        owner_id=owner,
                        request_key=submission.request_key,
                        expected_revision=submission.expected_revision,
                        content=submission.text,
                        mode=submission.mode,
                        provider_profile=submission.provider_profile,
                        include_history=submission.include_history,
                        received_at=at,
                    ),
                    connection=connection,
                )
            except Conflict as exc:
                if replay:
                    raise IdempotencyConflict("Turn key is bound to different input.") from exc
                raise IllegalTransition("Conversation cannot accept another turn.") from exc
            if not replay:
                self._audit(connection, turn, at, "turn_queued")
            return turn, replay

        return self._database.write(submit)

    def claim_generation(
        self, owner: str, conversation_id: UUID, turn_id: UUID, revision: int, at: Timestamp
    ) -> Turn:
        return self._database.write(
            lambda connection: self.claim_generation_in(
                connection, owner, conversation_id, turn_id, revision, at
            )
        )

    def claim_generation_in(
        self,
        connection: sqlite3.Connection,
        owner: str,
        conversation_id: UUID,
        turn_id: UUID,
        revision: int,
        at: Timestamp,
        *,
        offline: bool = False,
    ) -> Turn:
        conversation, turn = self._get(connection, owner, conversation_id, turn_id)
        self._revision(conversation, revision)
        require_unstopped(TaskRecords(connection))
        started = self._transition(connection, conversation, turn, "GENERATING", at)
        if offline:
            TaskRecords(connection).append_audit(
                AuditEntry(
                    actor="conversation",
                    request_id=str(turn_id),
                    event_code="offline_generation_intent",
                    occurred_at=at,
                )
            )
        return started

    def stop_active_in(self, connection: sqlite3.Connection, at: Timestamp) -> int:
        count = 0
        for conversation, turn in self._repository.active_turns_in(connection):
            if turn.state != "STOP_REQUESTED":
                stopped = self._transition(connection, conversation, turn, "STOP_REQUESTED", at)
                if turn.started_at is None:
                    current = self._conversation(connection, conversation.owner_id, conversation.id)
                    self._transition(
                        connection,
                        current,
                        stopped,
                        "INTERRUPTED",
                        at,
                        reference="stop_before_generation",
                    )
                count += 1
        return count

    def stop_generation(
        self, owner: str, conversation_id: UUID, turn_id: UUID, revision: int, at: Timestamp
    ) -> Turn:
        return self._database.write(
            lambda connection: self.stop_generation_in(
                connection, owner, conversation_id, turn_id, revision, at
            )
        )

    def stop_generation_in(
        self,
        connection: sqlite3.Connection,
        owner: str,
        conversation_id: UUID,
        turn_id: UUID,
        revision: int,
        at: Timestamp,
    ) -> Turn:
        conversation, turn = self._get(connection, owner, conversation_id, turn_id)
        if turn.state == "STOP_REQUESTED":
            return turn
        self._revision(conversation, revision)
        return self._transition(connection, conversation, turn, "STOP_REQUESTED", at)

    def finish_generation(
        self,
        owner: str,
        conversation_id: UUID,
        turn_id: UUID,
        revision: int,
        result: Literal["COMPLETED", "FAILED"],
        at: Timestamp,
        *,
        text: Text | None = None,
        provider: str | None = None,
        model: str | None = None,
    ) -> Turn:
        def finish(connection: sqlite3.Connection) -> Turn:
            conversation, turn = self._get(connection, owner, conversation_id, turn_id)
            self._revision(conversation, revision)
            require_unstopped(TaskRecords(connection))
            return self._transition(
                connection,
                conversation,
                turn,
                result,
                at,
                text=text,
                provider=provider,
                model=model,
            )

        return self._database.write(finish)

    def finish_stop(
        self,
        owner: str,
        conversation_id: UUID,
        turn_id: UUID,
        revision: int,
        observed_shutdown: Ref,
        at: Timestamp,
        *,
        partial_text: Text | None = None,
        provider: str | None = None,
        model: str | None = None,
    ) -> Turn:
        observed_shutdown = TypeAdapter(Ref).validate_python(observed_shutdown)

        def finish(connection: sqlite3.Connection) -> Turn:
            conversation, turn = self._get(connection, owner, conversation_id, turn_id)
            self._revision(conversation, revision)
            return self._transition(
                connection,
                conversation,
                turn,
                "INTERRUPTED",
                at,
                text=partial_text,
                reference=observed_shutdown,
                provider=provider,
                model=model,
            )

        return self._database.write(finish)

    def handoff(
        self,
        owner: str,
        conversation_id: UUID,
        turn_id: UUID,
        revision: int,
        action: ExplicitAction,
        admission: IntakeAdmission,
        at: Timestamp,
    ) -> tuple[Task, bool]:
        action = ExplicitAction.model_validate(action)

        def handoff(connection: sqlite3.Connection) -> tuple[Task, bool]:
            conversation, turn = self._get(connection, owner, conversation_id, turn_id)
            records = TaskRecords(connection)
            if (
                turn.mode == "conversation"
                or turn.user_message_id != action.user_message_id
                or action.request.idempotency_key is not None
            ):
                raise IllegalTransition("Explicit action does not match the source turn.")
            if turn.linked_task_id is not None:
                task = load_task(records, turn.linked_task_id, owner=owner)
                canonical, fingerprint = action.request.canonical()
                if task.normalized_intake != canonical or task.request_hash != fingerprint:
                    raise IdempotencyConflict("Turn is already linked to a different request.")
                return task, True
            self._revision(conversation, revision)
            require_unstopped(records)
            if turn.state != "GENERATING" or at < conversation.updated_at:
                raise IllegalTransition("Turn cannot hand off a new task.")
            if self._repository.user_text_in(connection, turn) != action.request.instruction:
                raise IllegalTransition("Action does not match the stored user instruction.")
            task, _ = intake(records, owner, action.request, admission, at)
            linked = turn.model_copy(update={"linked_task_id": task.id})
            self._repository.save_turn(
                owner,
                linked,
                expected_state=turn.state,
                revision=revision,
                at=at,
                connection=connection,
            )
            self._audit(connection, linked, at, "turn_task_linked", action.confirmation_ref)
            return task, False

        return self._database.write(handoff)

    def reconcile_startup(self, at: Timestamp) -> None:
        """Quarantine stranded generation. Interrupt only after no launch or observed cleanup."""

        def reconcile(connection: sqlite3.Connection) -> None:
            for conversation, turn in self._repository.active_turns_in(connection):
                stamp = max(at, conversation.updated_at)
                never_claimed = turn.started_at is None
                offline_only = (
                    connection.execute(
                        "SELECT 1 FROM audit_events WHERE event_code='offline_generation_intent' "
                        "AND request_id=? AND NOT EXISTS (SELECT 1 FROM budget_reservations "
                        "WHERE turn_id=? AND status IN ('SENDING','UNCERTAIN'))",
                        (str(turn.id), str(turn.id)),
                    ).fetchone()
                    is not None
                )
                if turn.state != "STOP_REQUESTED":
                    turn = self._transition(
                        connection,
                        conversation,
                        turn,
                        "STOP_REQUESTED",
                        stamp,
                    )
                    conversation = self._conversation(
                        connection, conversation.owner_id, conversation.id
                    )
                if never_claimed or offline_only:
                    self._transition(
                        connection,
                        conversation,
                        turn,
                        "INTERRUPTED",
                        stamp,
                        reference=(
                            "startup_no_generation_claim"
                            if never_claimed
                            else "startup_in_process_fixture_ended"
                        ),
                    )

        self._database.write(reconcile)

    def _conversation(
        self, connection: sqlite3.Connection, owner: str, conversation_id: UUID
    ) -> Conversation:
        try:
            return self._repository.get_in(connection, owner, conversation_id)
        except Conflict as exc:
            raise NotFound("Conversation was not found.") from exc

    def _get(
        self,
        connection: sqlite3.Connection,
        owner: str,
        conversation_id: UUID,
        turn_id: UUID,
    ) -> tuple[Conversation, Turn]:
        conversation = self._conversation(connection, owner, conversation_id)
        turn = self._repository.turn_in(connection, conversation_id, turn_id)
        if turn is None or conversation.deleted_at is not None:
            raise NotFound("Turn was not found.")
        return conversation, turn

    @staticmethod
    def _revision(conversation: Conversation, expected: int) -> None:
        if conversation.revision != expected:
            raise StaleVersion("Conversation revision has changed.")

    def _transition(
        self,
        connection: sqlite3.Connection,
        conversation: Conversation,
        turn: Turn,
        target: TurnState,
        at: Timestamp,
        *,
        text: Text | None = None,
        reference: Ref | None = None,
        provider: str | None = None,
        model: str | None = None,
    ) -> Turn:
        if target != "GENERATING":
            # Windows can set its clock back. A reply must end, and a stop must work, all the same.
            at = max(at, conversation.updated_at)
        if conversation.status != "OPEN" or at < conversation.updated_at:
            raise IllegalTransition("Conversation is unavailable for this change.")
        require_transition(TURN_TRANSITIONS, turn.state, target)
        if target == "INTERRUPTED" and not reference:
            raise IllegalTransition("Observed shutdown evidence is required.")
        terminal = target in {"COMPLETED", "FAILED", "INTERRUPTED"}
        updated = turn.model_copy(
            update={
                "state": target,
                "started_at": at if target == "GENERATING" else turn.started_at,
                "ended_at": at if terminal else None,
            }
        )
        message = None
        if text is not None:
            message = Message(
                id=uuid4(),
                conversation_id=conversation.id,
                turn_id=turn.id,
                sequence=conversation.next_sequence,
                role="assistant",
                content=text,
                created_at=at,
                provider=provider,
                model=model,
                linked_task_id=turn.linked_task_id,
                disposition="interrupted"
                if target == "INTERRUPTED"
                else ("failed" if target == "FAILED" else "complete"),
            )
        self._repository.save_turn(
            conversation.owner_id,
            updated,
            expected_state=turn.state,
            revision=conversation.revision,
            at=at,
            message=message,
            connection=connection,
        )
        self._audit(connection, updated, at, f"turn_{target.lower()}", reference)
        return updated

    @staticmethod
    def _audit(
        connection: sqlite3.Connection,
        turn: Turn,
        at: Timestamp,
        event: str,
        reference: str | None = None,
    ) -> None:
        refs = (str(turn.id),) if reference is None else (str(turn.id), reference)
        TaskRecords(connection).append_audit(
            AuditEntry(
                actor="conversation",
                task_id=turn.linked_task_id,
                event_code=event,
                occurred_at=at,
                evidence_refs=refs,
            )
        )
