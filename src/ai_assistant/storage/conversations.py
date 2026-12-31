"""Owner-scoped chat history and atomic turn intake."""

import hashlib
import json
import sqlite3
from datetime import datetime
from uuid import UUID, uuid4

from ai_assistant.storage.chat_deletion import ActiveWork, active_work, remove_workflow_text
from ai_assistant.storage.database import Database
from ai_assistant.storage.records import (
    AuditEntry,
    Conversation,
    Message,
    Turn,
    TurnIntake,
    TurnState,
    utc_text,
)
from ai_assistant.storage.repositories import (
    Conflict,
    TaskRecords,
    columns,
    decode,
    insert,
    update,
)

_ACTIVE = "('QUEUED','GENERATING','STOP_REQUESTED')"


def apply_tombstone(
    connection: sqlite3.Connection, identifier: str, owner: str, deleted_at: str
) -> None:
    connection.execute(
        "UPDATE conversations SET title = '', status = 'ARCHIVED', deleted_at = ?, "
        "updated_at = ?, revision = revision + 1 "
        "WHERE id = ? AND owner_id = ? AND deleted_at IS NULL",
        (deleted_at, deleted_at, identifier, owner),
    )
    matches = (
        "SELECT id FROM conversations WHERE id = ? AND owner_id = ? AND deleted_at IS NOT NULL"
    )
    connection.execute(
        "UPDATE conversation_turns SET user_message_id = NULL "
        f"WHERE conversation_id IN ({matches})",
        (identifier, owner),
    )
    connection.execute(
        f"DELETE FROM conversation_messages WHERE conversation_id IN ({matches})",
        (identifier, owner),
    )
    # Restore applies the same tombstones, so an old backup cannot bring this text back.
    remove_workflow_text(connection, identifier, owner)


def _conversation(connection: sqlite3.Connection, owner: str, identifier: UUID) -> Conversation:
    row = connection.execute(
        "SELECT * FROM conversations WHERE id = ? AND owner_id = ?", (str(identifier), owner)
    ).fetchone()
    if row is None:
        raise Conflict("Conversation does not exist for this owner.")
    return decode(Conversation, row)


def _open(conversation: Conversation, revision: int) -> None:
    if (
        conversation.status != "OPEN"
        or conversation.deleted_at is not None
        or conversation.revision != revision
    ):
        raise Conflict("Conversation is read-only or its revision has changed.")


def _ensure_idle(connection: sqlite3.Connection, identifier: UUID) -> None:
    if connection.execute(
        f"SELECT 1 FROM conversation_turns WHERE conversation_id = ? AND state IN {_ACTIVE}",
        (str(identifier),),
    ).fetchone():
        raise Conflict("Conversation has an active turn.")


def _bump(
    connection: sqlite3.Connection, conversation: Conversation, stamp: datetime, *, append: bool
) -> None:
    connection.execute(
        "UPDATE conversations SET revision = revision + 1, "
        "next_sequence = next_sequence + ?, updated_at = ? WHERE id = ?",
        (int(append), utc_text(stamp), str(conversation.id)),
    )


class ConversationRepository:
    def __init__(self, database: Database) -> None:
        self._database = database

    def create(self, conversation: Conversation) -> None:
        self._database.write(
            lambda connection: insert(connection, "conversations", columns(conversation)).rowcount
        )

    def create_once(self, conversation: Conversation, digest: str) -> tuple[Conversation, bool]:
        """Create a chat whose ID comes from its request, or read the one that request created.

        A deleted chat keeps its row, so its ID stays used. The audit log keeps the digest of the
        first request. The second value says whether this request has the same content.
        """

        def apply(connection: sqlite3.Connection) -> tuple[Conversation, bool]:
            identifier = str(conversation.id)
            row = connection.execute(
                "SELECT * FROM conversations WHERE id = ?", (identifier,)
            ).fetchone()
            if row is None:
                insert(connection, "conversations", columns(conversation))
                TaskRecords(connection).append_audit(
                    AuditEntry(
                        actor=conversation.owner_id,
                        event_code="conversation_created",
                        evidence_refs=(digest,),
                        request_id=identifier,
                        occurred_at=conversation.created_at,
                    )
                )
                return conversation, True
            first = connection.execute(
                "SELECT evidence_refs FROM audit_events WHERE request_id = ? "
                "AND event_code = 'conversation_created'",
                (identifier,),
            ).fetchone()
            same = first is not None and json.loads(first["evidence_refs"]) == [digest]
            return decode(Conversation, row), same

        return self._database.write(apply)

    def rename(
        self,
        owner: str,
        identifier: UUID,
        title: str,
        *,
        expected_revision: int,
        at: datetime,
    ) -> Conversation:
        def apply(connection: sqlite3.Connection) -> Conversation:
            conversation = _conversation(connection, owner, identifier)
            _open(conversation, expected_revision)
            connection.execute(
                "UPDATE conversations SET title = ?, revision = revision + 1, updated_at = ? "
                "WHERE id = ? AND owner_id = ? AND revision = ? AND deleted_at IS NULL",
                (title, utc_text(at), str(identifier), owner, expected_revision),
            )
            return _conversation(connection, owner, identifier)

        return self._database.write(apply)

    def get(self, owner: str, identifier: UUID) -> Conversation:
        return self._database.read(lambda connection: _conversation(connection, owner, identifier))

    @staticmethod
    def get_in(connection: sqlite3.Connection, owner: str, identifier: UUID) -> Conversation:
        return _conversation(connection, owner, identifier)

    @staticmethod
    def turn_in(
        connection: sqlite3.Connection, conversation_id: UUID, turn_id: UUID
    ) -> Turn | None:
        row = connection.execute(
            "SELECT * FROM conversation_turns WHERE conversation_id = ? AND id = ?",
            (str(conversation_id), str(turn_id)),
        ).fetchone()
        return None if row is None else decode(Turn, row)

    @staticmethod
    def turn_key_exists(
        connection: sqlite3.Connection, conversation_id: UUID, request_key: str
    ) -> bool:
        return (
            connection.execute(
                "SELECT 1 FROM conversation_turns WHERE conversation_id = ? AND request_key = ?",
                (str(conversation_id), request_key),
            ).fetchone()
            is not None
        )

    @staticmethod
    def user_text_in(connection: sqlite3.Connection, turn: Turn) -> str | None:
        row = connection.execute(
            "SELECT content FROM conversation_messages WHERE id = ? AND turn_id = ? "
            "AND conversation_id = ? AND role = 'user'",
            (str(turn.user_message_id), str(turn.id), str(turn.conversation_id)),
        ).fetchone()
        return None if row is None else str(row["content"])

    @staticmethod
    def active_turns_in(connection: sqlite3.Connection) -> list[tuple[Conversation, Turn]]:
        rows = connection.execute(
            f"SELECT t.* FROM conversation_turns t JOIN conversations c ON c.id=t.conversation_id "
            f"WHERE t.state IN {_ACTIVE} AND c.deleted_at IS NULL ORDER BY t.id"
        )
        turns = [decode(Turn, row) for row in rows]
        result = []
        for turn in turns:
            row = connection.execute(
                "SELECT * FROM conversations WHERE id = ?", (str(turn.conversation_id),)
            ).fetchone()
            result.append((decode(Conversation, row), turn))
        return result

    def list_conversations(
        self, owner: str, *, limit: int = 50, offset: int = 0
    ) -> list[Conversation]:
        if not 1 <= limit <= 100 or offset < 0:
            raise ValueError("Invalid conversation page.")

        def query(connection: sqlite3.Connection) -> list[Conversation]:
            rows = connection.execute(
                "SELECT * FROM conversations WHERE owner_id = ? AND deleted_at IS NULL "
                "ORDER BY updated_at DESC, id LIMIT ? OFFSET ?",
                (owner, limit, offset),
            )
            return [decode(Conversation, row) for row in rows]

        return self._database.read(query)

    def history(
        self, owner: str, identifier: UUID, *, after: int = 0, limit: int = 100
    ) -> list[Message]:
        if not 1 <= limit <= 100 or after < 0:
            raise ValueError("Invalid message page.")

        def query(connection: sqlite3.Connection) -> list[Message]:
            rows = connection.execute(
                "SELECT m.* FROM conversation_messages m JOIN conversations c "
                "ON c.id = m.conversation_id WHERE c.id = ? AND c.owner_id = ? "
                "AND c.deleted_at IS NULL AND m.sequence > ? ORDER BY m.sequence LIMIT ?",
                (str(identifier), owner, after, limit),
            )
            return [decode(Message, row) for row in rows]

        return self._database.read(query)

    def queue_turn(
        self, intake: TurnIntake, *, connection: sqlite3.Connection | None = None
    ) -> Turn:
        payload: list[object] = [intake.mode, intake.content, intake.expected_revision]
        if intake.provider_profile is not None:
            payload.append(intake.provider_profile)
        if not intake.include_history:
            payload.append({"include_history": False})
        document = json.dumps(payload, ensure_ascii=True)
        fingerprint = hashlib.sha256(document.encode("ascii")).hexdigest()

        def queue(connection: sqlite3.Connection) -> Turn:
            conversation = _conversation(connection, intake.owner_id, intake.conversation_id)
            known = connection.execute(
                "SELECT * FROM conversation_turns WHERE conversation_id = ? AND request_key = ?",
                (str(conversation.id), intake.request_key),
            ).fetchone()
            if known is not None:
                existing = decode(Turn, known)
                if existing.fingerprint != fingerprint:
                    raise Conflict("Turn idempotency key has a different request.")
                return existing
            _open(conversation, intake.expected_revision)
            _ensure_idle(connection, conversation.id)
            turn = Turn(
                id=uuid4(),
                conversation_id=conversation.id,
                user_message_id=uuid4(),
                request_key=intake.request_key,
                fingerprint=fingerprint,
                expected_revision=intake.expected_revision,
                mode=intake.mode,
            )
            assert turn.user_message_id is not None
            message = Message(
                id=turn.user_message_id,
                conversation_id=conversation.id,
                turn_id=turn.id,
                sequence=conversation.next_sequence,
                role="user",
                content=intake.content,
                created_at=intake.received_at,
            )
            insert(connection, "conversation_turns", columns(turn))
            insert(connection, "conversation_messages", columns(message))
            _bump(connection, conversation, intake.received_at, append=True)
            return turn

        if connection is not None:
            if not connection.in_transaction:
                raise RuntimeError("Turn intake requires a writer transaction.")
            return queue(connection)
        return self._database.write(queue)

    def save_turn(
        self,
        owner: str,
        turn: Turn,
        *,
        expected_state: TurnState,
        revision: int,
        at: datetime,
        message: Message | None = None,
        connection: sqlite3.Connection | None = None,
    ) -> None:
        """Persist a caller-decided turn change and optional response in one transaction."""

        def save(connection: sqlite3.Connection) -> None:
            conversation = _conversation(connection, owner, turn.conversation_id)
            _open(conversation, revision)
            data = columns(turn)
            if (
                turn.linked_task_id is not None
                and connection.execute(
                    "SELECT 1 FROM tasks WHERE id = ? AND owner_id = ?",
                    (str(turn.linked_task_id), owner),
                ).fetchone()
                is None
            ):
                raise Conflict("Task does not belong to the conversation owner.")
            update(
                connection,
                "conversation_turns",
                {
                    name: data[name]
                    for name in ("state", "started_at", "ended_at", "linked_task_id")
                },
                "id = ? AND conversation_id = ? AND state = ? "
                "AND (linked_task_id IS NULL OR linked_task_id = ?)",
                (str(turn.id), str(conversation.id), expected_state, data["linked_task_id"]),
            )
            if message is not None:
                if (
                    message.role == "user"
                    or message.turn_id != turn.id
                    or message.conversation_id != conversation.id
                    or message.sequence != conversation.next_sequence
                    or message.linked_task_id != turn.linked_task_id
                ):
                    raise Conflict("Response does not match the stored turn or sequence.")
                insert(connection, "conversation_messages", columns(message))
            _bump(connection, conversation, at, append=message is not None)

        if connection is not None:
            if not connection.in_transaction:
                raise RuntimeError("Turn update requires a writer transaction.")
            save(connection)
        else:
            self._database.write(save)

    def archive(self, owner: str, identifier: UUID, revision: int, at: datetime) -> None:
        def archive(connection: sqlite3.Connection) -> None:
            _open(_conversation(connection, owner, identifier), revision)
            _ensure_idle(connection, identifier)
            connection.execute(
                "UPDATE conversations SET status = 'ARCHIVED', revision = revision + 1, "
                "updated_at = ? WHERE id = ?",
                (utc_text(at), str(identifier)),
            )

        self._database.write(archive)

    def purge(
        self, owner: str, identifier: UUID, revision: int, at: datetime, *, approval_ref: str
    ) -> None:
        """Record an already-authorized deletion, retaining ledger and replay references."""
        if not approval_ref.strip():
            raise ValueError("A deletion approval reference is required.")

        def purge(connection: sqlite3.Connection) -> None:
            conversation = _conversation(connection, owner, identifier)
            if conversation.deleted_at is not None:
                return
            if conversation.revision != revision:
                raise Conflict("Conversation has a different revision.")
            stamp = utc_text(at)
            if blocker := active_work(connection, str(identifier), owner, stamp):
                raise ActiveWork(blocker)
            apply_tombstone(connection, str(identifier), owner, stamp)
            connection.execute(
                "INSERT INTO audit_events(actor, event_code, evidence_refs, occurred_at) "
                "VALUES (?, 'conversation_purged', ?, ?)",
                (owner, json.dumps([str(identifier), approval_ref]), stamp),
            )

        self._database.write(purge)
