"""Turns one sentence of the owner into one task with one use, and carries it out once.

A tool of the computer catalog runs only with a grant from ``ComputerControl.command``. The grant
is kept in memory, is bound to one exact action, and is taken away when it is used. After a restart
there is none, so nothing is ever repeated by itself.
"""

import asyncio
import re
import sqlite3
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path
from threading import Event, Lock, Thread
from time import monotonic
from typing import Literal
from uuid import UUID, uuid4

from ai_assistant.computer import changes as files_changed
from ai_assistant.computer.addresses import chat_link
from ai_assistant.computer.changes import Changes, Outcome, Prepared, unfinished
from ai_assistant.computer.contracts import CHANGES, PHONE_NOTE, TOOLS, ComputerResult
from ai_assistant.computer.files import Files, too_wide
from ai_assistant.computer.settings import (
    ComputerSettings,
    Folder,
    Program,
    SettingsChange,
    SettingsStore,
)
from ai_assistant.computer.windows import ComputerAdapter, Errand, Job, JobKind
from ai_assistant.computer.words import (
    Answer,
    Change,
    Command,
    CopyItem,
    CreateFolder,
    Kind,
    LockLaptop,
    MoveItem,
    OpenAddress,
    OpenFile,
    OpenFolder,
    OpenProgram,
    OpenSite,
    RenameItem,
    SearchSite,
    SleepLaptop,
    UndoLast,
    WriteMessage,
    parse,
)
from ai_assistant.domain.lifecycle import (
    EffectEvidence,
    IdempotencyConflict,
    IntakeAdmission,
    LifecycleError,
    NotFound,
    TaskIntake,
    Verification,
)
from ai_assistant.domain.tasks import PHONE, TaskManager, intake, request_cancel
from ai_assistant.runtime.executor import Fixture, NoLaunch, RunningTool
from ai_assistant.storage.database import Database
from ai_assistant.storage.records import Attempt, AuditEntry, Document, Step, Task
from ai_assistant.storage.repositories import TaskRecords, TaskRepository
from ai_assistant.tools.policy import Permission, Scope, digest
from ai_assistant.tools.registry import Denied

DIRECT_SECONDS = 60  # A permission without approval. It ends before a minute has passed.
APPROVAL_SECONDS = 300
_COPY_EXTRA = 160  # The task of a copy lives longer, because the copy may begin at the very end.
_ENDED = "computer_permission_ended"
_HELPER_SECONDS = 12.0
_GRACE_SECONDS = 5.0
_CODE = re.compile(r"[A-Z_]{0,40}", re.ASCII)
_TOOLS = {tool.name: tool for tool in TOOLS}
_ACTIVE = "'QUEUED','PLANNING','READY','RUNNING','VERIFYING','CANCEL_REQUESTED'"
_WAITING = "'AWAITING_APPROVAL','NEEDS_USER_INPUT','WAITING_BUDGET','INTERRUPTED'"
_STATES: dict[str, frozenset[str]] = {
    "computer_open_site": frozenset({"accepted", "refused"}),
    "computer_search": frozenset({"accepted", "refused"}),
    "computer_open_address": frozenset({"accepted", "refused"}),
    "computer_open_file": frozenset({"accepted", "refused"}),
    "computer_open_folder": frozenset({"accepted", "refused"}),
    "computer_open_program": frozenset({"started", "accepted", "refused"}),
    "computer_lock": frozenset({"locked", "accepted", "refused"}),
    "computer_sleep": frozenset({"slept", "accepted", "refused"}),
    "computer_create_folder": frozenset({"created", "refused"}),
    "computer_move": frozenset({"moved", "refused"}),
    "computer_rename": frozenset({"renamed", "refused"}),
    "computer_copy": frozenset({"copied", "refused"}),
    "computer_undo": frozenset({"undone", "refused"}),
    "computer_whatsapp": frozenset({"accepted", "refused"}),
}


def _program_folder() -> Path:
    """The folder of the whole project, or of the installed package."""
    package = Path(__file__).resolve().parents[1]
    project = package.parents[1]
    return project if (project / "pyproject.toml").is_file() else package


ViewState = Literal["not_a_command", "answer", "working", "approval", "done", "failed", "unclear"]


@dataclass(frozen=True, slots=True)
class CommandView:
    state: ViewState
    text: str = ""
    code: str = ""
    task_id: UUID | None = None
    approval_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class Busy:
    """What else Studio does now, in plain words for the owner."""

    running: tuple[str, ...] = ()
    waiting: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class _Grant:
    owner: str
    task: UUID
    step: UUID
    tool: str
    arguments_digest: str
    target: str  # Identity of the exact site line, program or file.
    settings: ComputerSettings = field(repr=False)
    command: Command = field(repr=False)
    expires_at: datetime


@dataclass(slots=True)
class _Run:
    grant: _Grant
    attempt: UUID
    stop: Event = field(default_factory=Event)
    done: Event = field(default_factory=Event)
    stuck: bool = False  # Its helper could not be ended.
    errand: Errand | None = None
    sent: bool = False
    result: Document | None = None
    part: bool = False  # Its unfinished copy may exist.
    # Only for ``sent``. No other lock is taken while it is held, so it can be used anywhere.
    handover: Lock = field(default_factory=Lock)

    def claim(self) -> bool:
        """The one moment after which the action may happen. False if it was stopped before."""
        with self.handover:
            self.sent = not self.stop.is_set()
            return self.sent

    def never_sent(self) -> bool:
        """Certain, also while the check of a file goes on: after a stop nothing is claimed."""
        with self.handover:
            return not self.sent and (self.stop.is_set() or self.done.is_set())


@dataclass(frozen=True, slots=True)
class _Last:
    """The last change, for undo. Only in memory, so nothing is known after a restart."""

    tool: str
    shown: Document = field(repr=False)
    settings: ComputerSettings = field(repr=False)
    back: MoveItem | RenameItem | None = None  # A new folder or a copy is only named.
    after: Document | None = field(default=None, repr=False)


class ComputerControl:
    def __init__(
        self,
        database: Database,
        clock: Callable[[], datetime],
        adapter: ComputerAdapter,
        store: SettingsStore,
        busy: Callable[[], Busy] = Busy,
        files: Callable[[], Files] = Files,
        protected: Sequence[Path] = (),
    ) -> None:
        """``protected``: more folders of Studio, in which nothing is ever changed."""
        self._db = database
        self._gate = database.execution_gate
        self._clock = clock
        self._adapter = adapter
        self._busy = busy
        self._files = files
        self.store = store
        self.protected = (store.path.parent, _program_folder(), *protected)
        self._checking = Lock()  # Always taken before the lock of the gate, never after it.
        self._last: _Last | str = "UNDO_NOTHING"  # Or the reason why nothing can be undone.
        self._grants: dict[UUID, _Grant] = {}
        self._runs: dict[UUID, _Run] = {}  # By attempt. Only for this start of Studio.

    # Settings

    def save_settings(self, owner: str, change: SettingsChange) -> ComputerSettings:
        """A saved change also takes away every permission that was given before it."""
        saved = self.store.prepare(change)
        with self._gate.lock:
            self.store.commit(saved)
            self._grants.clear()
            self._end_without_permission()
            self._audit(owner, "computer_settings_changed", f"revision:{saved.revision}")
            return saved

    # The owner's words

    def command(self, owner: str, key: str, text: str) -> CommandView:
        """Only the route for a signed-in Studio page on the laptop calls this."""
        if (known := self._replayed(owner, key, text)) is not None:
            return self.view(owner, known)
        settings, _ = self.store.load()
        if not settings.any_on():
            return CommandView("not_a_command")
        stops = self._db.read(lambda c: TaskRecords(c).controls().generation)
        found = parse(text, settings, self._find, self._look, self._find_folder)
        if found is None:
            return CommandView("not_a_command")
        if isinstance(found, Answer):
            return self._answer(owner, _wide_folder(found, settings))
        self.settle()
        # Reading a large program takes seconds. Emergency Stop needs the lock, so read before it.
        # The same check runs again directly before the start.
        shown: Document | None = None
        target, why = None, ""
        if isinstance(found, Change):
            # A copy can take two minutes. Say at once that it is still open.
            early = self._refusal(found, stops)
            if early is not None:
                known = self._replayed(owner, key, text)
                return self._answer(owner, early) if known is None else self.view(owner, known)
        if isinstance(found, UndoLast):
            undo = self._undo(settings)
            if isinstance(undo, Answer):
                return self._answer(owner, undo)
            found = undo
        try:
            if isinstance(found, Change):
                with self._prepared(found, settings) as ready:
                    shown = ready.shown
                if isinstance(found, UndoLast):
                    self._same_as_after(shown)
                target = digest(shown)
            else:
                target = self._target(found)
        except (Denied, OSError) as error:
            why = str(error) if isinstance(error, Denied) else ""
        with self._gate.lock:
            self._gate.check()
            task = self._replayed(owner, key, text)  # The same request at the same moment.
            if task is None:
                refusal = self._refusal(found, stops)
                if refusal is not None:
                    return self._answer(owner, refusal)
                if target is None:
                    return self._answer(owner, _changed(found, why))
                task = self._admit(owner, key, text, settings, found, target, shown)
        return self.view(owner, task)

    def _answer(self, owner: str, answer: Answer) -> CommandView:
        self._audit(owner, "computer_command_not_done", answer.code)
        return CommandView("answer", answer.text, answer.code)

    def _find(self, name: str, folders: Sequence[Folder]) -> list[Folder]:
        files, found = self._files(), []
        for folder in folders:
            try:
                with files.file(Path(folder.path), folder.identity(), name):
                    found.append(folder)
            except (Denied, OSError):
                continue
        return found

    def _find_folder(self, inside: str, folders: Sequence[Folder]) -> list[Folder]:
        files, found = self._files(), []
        for folder in folders:
            try:
                with files.directory(Path(folder.path), folder.identity(), inside):
                    found.append(folder)
            except (Denied, OSError):
                continue
        return found

    def _changes(self) -> Changes:
        return Changes(self.protected)

    @contextmanager
    def _prepared(self, change: Change, settings: ComputerSettings) -> Iterator[Prepared]:
        """One at a time. Two checks of the same file would each find it in use by the other."""
        if not self._checking.acquire(timeout=_GRACE_SECONDS):
            raise Denied("STILL_CHECKING")
        try:
            with self._changes().prepared(change, settings) as ready:
                yield ready
        finally:
            self._checking.release()

    # Undo

    def _undo(self, settings: ComputerSettings) -> UndoLast | Answer:
        last = self._last
        if isinstance(last, str):
            return Answer(last, f"Nothing was done. {_WHY[last]}")
        if last.settings != settings:
            return Answer("UNDO_SETTINGS", f"Nothing was done. {_WHY['UNDO_SETTINGS']}")
        if last.back is not None:
            return UndoLast(last.back)
        name = str(last.shown["becomes"])
        there = {
            True: " Something with this name is there.",
            False: " It is not there any more.",
            None: "",
        }
        what = "copy" if last.tool == "computer_copy" else "new folder"
        return Answer(
            "UNDO_BY_HAND",
            f"The last change made the {what} {name}: {last.shown['target']}."
            f"{there[self._there(name)]} I delete nothing. Look at it before you delete it "
            "yourself.",
        )

    def _same_as_after(self, shown: Document) -> None:
        """Compares with the item directly after the change. One difference, and nothing is done."""
        last = self._last
        if isinstance(last, str) or last.after is None:
            raise Denied("UNDO_UNKNOWN")
        if shown["item_identity"] != last.after["item_identity"] or any(
            shown[now] != last.shown[then]
            for now, then in (
                ("source", "target"),
                ("target", "source"),
                ("source_folder_identity", "target_folder_identity"),
                ("target_folder_identity", "source_folder_identity"),
            )
        ):
            raise Denied("UNDO_EXCHANGED")
        if any(shown[name] != last.after[name] for name in ("bytes", "entries", "state")):
            raise Denied("UNDO_CHANGED")

    def _remember(self, grant: _Grant, shown: Document, outcome: Outcome) -> _Last | str:
        """The note for the next undo, after a change that was seen."""
        if isinstance(grant.command, UndoLast):
            return "UNDO_USED"
        back: MoveItem | RenameItem | None = None
        if isinstance(grant.command, MoveItem | RenameItem):
            if outcome.after is None:
                return "UNDO_UNKNOWN"
            change = grant.command
            old, new = (str(shown[name]).partition("/")[2] for name in ("item", "becomes"))
            back = (
                MoveItem(change.target, new, change.folder, old.rpartition("/")[0])
                if isinstance(change, MoveItem)
                else RenameItem(change.folder, new, old.rpartition("/")[2])
            )
        return _Last(grant.tool, shown, grant.settings, back, outcome.after)

    def _there(self, name: str) -> bool | None:
        """Is there something with this name, such as "Work/report.pdf"? This only looks."""
        place, _, inside = name.partition("/")
        for folder in self.store.load()[0].folders:
            if folder.name == place:
                try:
                    return self._changes().kind(folder, inside) is not None
                except (Denied, OSError):
                    return None
        return None

    def _look(self, name: str, folders: Sequence[Folder]) -> list[tuple[Folder, Kind]]:
        changes, found = self._changes(), []
        for folder in folders:
            try:
                if (kind := changes.kind(folder, name)) is not None:
                    found.append((folder, kind))
            except (Denied, OSError):
                continue
        return found

    def _replayed(self, owner: str, key: str, text: str) -> UUID | None:
        """The same request again, for example after a lost answer. It never runs twice."""

        def read(connection: sqlite3.Connection) -> Task | None:
            return TaskRecords(connection).task_by_key(owner, f"computer.{key}")

        task = self._db.read(read)
        if task is None:
            return None
        if task.request_hash != _request(key, text).canonical()[1]:
            raise IdempotencyConflict("Intake key is bound to a different request.")
        return task.id

    def _refusal(self, command: Command, stops: int) -> Answer | None:
        def read(connection: sqlite3.Connection) -> tuple[bool, bool]:
            control = TaskRecords(connection).controls()
            open_action = connection.execute(
                "SELECT 1 FROM tasks t JOIN task_steps s ON s.task_id=t.id "
                f"WHERE t.status IN ({_ACTIVE},'AWAITING_APPROVAL') "
                "AND s.tool_id LIKE 'computer\\_%' ESCAPE '\\' LIMIT 1"
            ).fetchone()
            # A Stop after the words counts, also if it was already reset.
            stopped = control.stop_latched or control.restore_pending or control.generation != stops
            return stopped, open_action is not None

        stopped, open_action = self._db.read(read)
        if stopped:
            return Answer("STOP_ACTIVE", "Emergency Stop was pressed, so nothing was done.")
        if open_action:
            return Answer(
                "ONE_AT_A_TIME",
                "Another computer action is still open. Finish or reject it first.",
            )
        if isinstance(command, SleepLaptop) and (running := self._others().running):
            return Answer(
                "LAPTOP_BUSY",
                f"The laptop stays awake because this is still running: {', '.join(running)}.",
            )
        return None

    def _others(self, own: UUID | None = None) -> Busy:
        """Everything that sleep would interrupt, without the sleep task itself."""

        def read(connection: sqlite3.Connection) -> tuple[int, int, int, int, int]:
            def count(sql: str, *values: object) -> int:
                return int(connection.execute(sql, values).fetchone()[0])

            other = "" if own is None else str(own)
            return (
                count(f"SELECT COUNT(*) FROM tasks WHERE status IN ({_ACTIVE}) AND id<>?", other),
                count(f"SELECT COUNT(*) FROM tasks WHERE status IN ({_WAITING}) AND id<>?", other),
                count(
                    "SELECT COUNT(*) FROM conversation_turns "
                    "WHERE state IN ('QUEUED','GENERATING','STOP_REQUESTED')"
                ),
                count("SELECT COUNT(*) FROM workflows WHERE status='running'"),
                count("SELECT COUNT(*) FROM workflows WHERE status IN ('preview','waiting')"),
            )

        tasks, waiting, turns, plans, open_plans = self._db.read(read)
        more = self._busy()
        running = [
            *more.running,
            *_counted(tasks, "task"),
            *_counted(turns, "chat answer"),
            *_counted(plans, "plan"),
        ]
        return Busy(
            tuple(dict.fromkeys(running)),
            (
                *more.waiting,
                *_counted(waiting, "waiting task"),
                *_counted(open_plans, "waiting plan"),
            ),
        )

    def _target(self, command: Command) -> str:
        with self._held(command) as (_, identity):
            return identity

    @contextmanager
    def _held(self, command: Command) -> Iterator[tuple[Job, str]]:
        """The exact job and its identity. A program or file cannot be exchanged meanwhile."""
        assert not isinstance(command, Change)  # The core makes a change itself.
        if isinstance(command, OpenProgram):
            program: Program = command.program
            with self._files().program(program.path, program.sha256) as (path, found):
                yield Job("program", str(path)), found
        elif isinstance(command, OpenFile):
            folder = command.folder
            with self._files().file(Path(folder.path), folder.identity(), command.file) as (
                path,
                identity,
            ):
                yield Job("file", str(path)), identity.fingerprint()
        elif isinstance(command, OpenFolder):
            folder = command.folder
            with self._files().directory(Path(folder.path), folder.identity(), command.inside) as (
                path,
                identity,
            ):
                yield Job("folder", str(path)), identity.fingerprint()
        elif isinstance(command, WriteMessage):
            person = command.person
            link = chat_link(person.number, command.text)
            bound = {"name": person.name, "number": person.number, "text": command.text}
            yield Job("chat", link), digest({"kind": "chat", "url": link, **bound})
        else:
            kind: JobKind
            url = ""
            if isinstance(command, LockLaptop):
                kind = "lock"
            elif isinstance(command, SleepLaptop):
                kind = "sleep"
            else:
                kind = "url"
                url = command.site.url if isinstance(command, OpenSite) else command.url
            yield Job(kind, url), digest({"kind": kind, "url": url})

    def _admit(
        self,
        owner: str,
        key: str,
        text: str,
        settings: ComputerSettings,
        command: Command,
        target: str,
        shown: Document | None,
    ) -> UUID:
        name, raw = self._arguments(command) if shown is None else (_CHANGE[type(command)], shown)
        tool = _TOOLS[name]
        arguments = tool.parse(raw)
        at = self._clock()
        asks = tool.risk == "R3"
        life = APPROVAL_SECONDS if asks else DIRECT_SECONDS
        more = _COPY_EXTRA if isinstance(command, CopyItem) else 60 if asks else -5

        def write(connection: sqlite3.Connection) -> tuple[Task, Step]:
            records = TaskRecords(connection)
            task, _ = intake(
                records,
                owner,
                _request(key, text),
                IntakeAdmission(deadline=at + timedelta(seconds=life + more)),
                at,
            )
            step = Step(
                id=uuid4(),
                task_id=task.id,
                ordinal=0,
                tool_id=tool.name,
                tool_version=tool.version,
                arguments=arguments,
                risk=tool.risk,
                status="READY",
            )
            records.create_step(step)
            return task, step

        task, step = self._gate.write(self._db, write)
        # No other computer action is open, so older permissions are from rejected or stopped ones.
        self._grants.clear()
        self._grants[step.id] = _Grant(
            owner=owner,
            task=task.id,
            step=step.id,
            tool=tool.name,
            arguments_digest=digest(arguments),
            target=target,
            settings=settings,
            command=command,
            expires_at=at + timedelta(seconds=life - (0 if asks else 1)),
        )
        self._gate.wake()
        return task.id

    def _arguments(self, command: Command) -> tuple[str, Document]:
        if isinstance(command, OpenSite):
            return "computer_open_site", {"site": command.site.name, "url": command.site.url}
        if isinstance(command, SearchSite):
            args: Document = {
                "site": command.site,
                "query": command.query,
                "url": command.url,
            }
            if command.play:
                args["play"] = True
            return "computer_search", args
        if isinstance(command, OpenAddress):
            return "computer_open_address", {"url": command.url}
        if isinstance(command, OpenProgram):
            return "computer_open_program", {
                "program": command.program.name,
                "path": command.program.path,
            }
        if isinstance(command, OpenFile):
            return "computer_open_file", {
                "folder": command.folder.name,
                "path": command.folder.path,
                "file": command.file,
            }
        if isinstance(command, OpenFolder):
            return "computer_open_folder", {
                "folder": command.folder.name,
                "path": command.folder.path,
                "inside": command.inside,
            }
        if isinstance(command, WriteMessage):
            return "computer_whatsapp", {
                "operation": "open the chat with this text, never send",
                "person": command.person.name,
                "number": command.person.number,
                "text": command.text,
            }
        if isinstance(command, LockLaptop):
            return "computer_lock", {"action": "lock this laptop"}
        return "computer_sleep", {
            "action": "put this laptop to sleep",
            "still_running": list(self._others().waiting[:20]) or ["nothing"],
            "phone": PHONE_NOTE,
        }

    # Policy

    def evidence(self, task: Task, step: Step) -> tuple[Scope | None, Permission | None]:
        """What the policy compares with the action. Without a grant there is none: denied."""
        grant = self._grants.get(step.id)
        if (
            grant is None
            or grant.task != task.id
            or grant.owner != task.owner_id
            or grant.tool != step.tool_id
            or PHONE in task.evidence
        ):
            return None, None
        scope = Scope(
            boundary="computer",
            root_identity=digest({"settings": grant.settings.revision, "tool": grant.tool}),
            target_identity=digest({"target": grant.target}),
        )
        return scope, Permission(
            owner=grant.owner,
            task=grant.task,
            step=grant.step,
            step_version=step.version,
            tool_id=grant.tool,
            tool_version=_TOOLS[grant.tool].version,
            arguments_digest=grant.arguments_digest,
            scope=scope,
            expires_at=grant.expires_at,
        )

    # Execution

    def fixtures(self) -> dict[str, Fixture]:
        return {
            name: Fixture(
                partial(self._start, name), self._verify, in_process=True, effect=self._effect
            )
            for name in _TOOLS
        }

    def _start(self, tool: str, attempt: UUID, arguments: Document) -> RunningTool:
        """The executor holds the gate and has just checked the grant. Here it is used up."""
        now, wanted = self._clock(), digest(arguments)
        matching = [
            grant
            for grant in self._grants.values()
            if grant.tool == tool and grant.arguments_digest == wanted and now < grant.expires_at
        ]
        if len(matching) != 1:
            raise NoLaunch
        run = _Run(self._grants.pop(matching[0].step), attempt)
        self._runs = {attempt: run}
        try:
            Thread(target=self._work, args=(run,), name="computer-action", daemon=True).start()
        except RuntimeError:
            raise NoLaunch from None
        return RunningTool(partial(self._wait, run), partial(self._cleanup, run))

    def _work(self, run: _Run) -> None:
        grant = run.grant
        try:
            if isinstance(grant.command, Change):
                self._change(run, grant.command)
                return
            with self._held(grant.command) as (job, identity):
                if identity != grant.target:
                    raise Denied("TARGET_CHANGED")
                if run.stop.is_set():
                    raise Denied("STOPPED")
                run.errand = self._adapter.begin()
                with self._gate.lock:
                    # Emergency Stop, cancel and a changed setting also need this lock. After it,
                    # Windows has the job.
                    self._still_allowed(grant)
                    if job.kind == "sleep" and self._others(grant.task).running:
                        raise Denied("LAPTOP_BUSY")
                    # The check can take long, for example if the laptop slept meanwhile.
                    if self._clock() >= grant.expires_at:
                        raise Denied("APPROVAL_ENDED")
                    if not run.claim():
                        raise Denied("STOPPED")
                    run.errand.send(job)
                run.result = _checked(grant.tool, run.errand.result(_HELPER_SECONDS))
        except Exception as error:
            if not run.sent:
                code = str(error) if isinstance(error, Denied) else "NOT_STARTED"
                run.result = {
                    "state": "refused",
                    "code": code if _CODE.fullmatch(code) else "NOT_STARTED",
                }
        finally:
            ended = True
            if run.errand is not None:
                try:
                    ended = run.errand.end()
                except Exception:
                    ended = False
            if ended:
                run.done.set()
            else:
                run.stuck = True

    def _still_allowed(self, grant: _Grant) -> None:
        """The caller holds the lock that Emergency Stop and the settings need too."""
        self._gate.check_subject(grant.task)
        if self.store.load() != (grant.settings, False):
            raise Denied("SETTINGS_CHANGED")

    def _change(self, run: _Run, change: Change) -> None:
        """The core does this itself: the held folders cannot be given to a helper."""
        grant = run.grant
        with self._prepared(change, grant.settings) as ready:
            if digest(ready.shown) != grant.target:
                raise Denied("CHANGED_SINCE")
            ends, late = grant.expires_at, "APPROVAL_ENDED"
            if ready.work is not None:
                # The approval must be valid when the copy begins. Then it has its own time.
                with self._gate.lock:
                    self._still_allowed(grant)
                    if self._clock() >= ends:
                        raise Denied(late)
                    ends = self._clock() + timedelta(seconds=files_changed.COPY_SECONDS)
                    late = "TOO_SLOW"
                ready.work(partial(self._begin_part, run), partial(self._go_on, run))
            with self._gate.lock:
                self._still_allowed(grant)
                before = self._last
                # The check can take long, for example if the laptop slept meanwhile.
                if self._clock() >= ends:
                    raise Denied(late)
                if not run.claim():
                    raise Denied("STOPPED")
                self._last = "UNDO_UNCLEAR"
            # One short call without the lock, so that Emergency Stop never waits for a disk.
            outcome = ready.commit()
            result = _checked(grant.tool, {"state": outcome.state, "code": outcome.code})
            if outcome.state != "refused":
                self._last = self._remember(grant, ready.shown, outcome)
            else:
                self._last = "UNDO_USED" if isinstance(change, UndoLast) else before
            run.result = result

    @staticmethod
    def _begin_part(run: _Run) -> str:
        run.part = True
        return unfinished(run.attempt)

    def _go_on(self, run: _Run) -> None:
        """Between two parts of a copy."""
        if run.stop.is_set() or self._gate.is_stopping(run.grant.task):
            raise Denied("STOPPED")
        self._gate.check_subject(run.grant.task)

    async def _wait(self, run: _Run) -> Document:
        try:
            while not (run.done.is_set() or run.stuck):
                await asyncio.sleep(0.02)
        except asyncio.CancelledError:
            if self._gate.is_stopping(run.grant.task):
                raise
            # The time limit. After sleep the clock has jumped, so the answer may be on its way.
            limit = monotonic() + _GRACE_SECONDS
            while not run.done.is_set():
                if monotonic() >= limit:
                    raise
                await asyncio.sleep(0.02)
        if run.result is None:
            raise RuntimeError("Windows gave no clear answer.")
        return run.result

    async def _cleanup(self, run: _Run) -> bool:
        """Nothing may still be running afterwards. A helper that has the job is ended at once.

        A long check of a file may go on. It has no helper and can never get one the job.
        """
        run.stop.set()
        limit = monotonic() + _GRACE_SECONDS
        ending = False
        while not run.done.is_set():
            if run.stuck:
                return False
            if monotonic() >= limit:
                return run.errand is None and run.never_sent()
            if run.errand is not None and not ending:
                ending = True
                await asyncio.to_thread(run.errand.end)
            await asyncio.sleep(0.02)
        return True

    @staticmethod
    def _verify(attempt: Attempt, step: Step) -> Verification:
        state = attempt.result_evidence.get("state")
        if state == "refused":
            return Verification(verdict="postcondition_failed", reference="windows_refused")
        if isinstance(state, str) and state in _STATES.get(step.tool_id, ()):
            return Verification(verdict="verified", reference=f"windows_{state}")
        return Verification(verdict="inconclusive", reference="windows_unclear")

    def _effect(self, attempt: Attempt, step: Step) -> EffectEvidence:
        """For an ended helper only. If it may have had the job, count the action as done."""
        run = self._runs.get(attempt.id)
        absent = run is not None and (run.never_sent() or _refused_change(run))
        return EffectEvidence(
            attempt_id=attempt.id,
            outcome="effect_absent" if absent else "effect_present",
            reference=f"computer-{'not-sent' if absent else 'assumed-done'}-{attempt.id}",
        )

    def _end_without_permission(self) -> None:
        """End actions that wait but can never run: after a restart, a change or their time."""

        def end(connection: sqlite3.Connection) -> None:
            records, now = TaskRecords(connection), self._clock()
            rows = connection.execute(
                "SELECT t.id,s.id FROM tasks t JOIN task_steps s ON s.task_id=t.id "
                "WHERE t.status IN ('QUEUED','READY','AWAITING_APPROVAL') "
                "AND s.tool_id LIKE 'computer\\_%' ESCAPE '\\'"
            ).fetchall()
            for task_id, step_id in rows:
                grant = self._grants.get(UUID(step_id))
                task = records.task(UUID(task_id))
                assert task is not None
                if (grant is None or now >= grant.expires_at) and not records.open_attempts(
                    task.id
                ):
                    request_cancel(records, task, now, reason=_ENDED)

        with self._gate.lock:
            self._gate.write(self._db, end)

    def settle(self) -> None:
        """Close unclear computer actions as "may have happened". They are never tried again."""

        def read(
            connection: sqlite3.Connection,
        ) -> list[tuple[Task, tuple[EffectEvidence, ...]]]:
            records = TaskRecords(connection)
            rows = connection.execute(
                "SELECT t.id FROM tasks t WHERE t.status='UNKNOWN_OUTCOME' "
                "AND t.execution_owner='planner' AND EXISTS (SELECT 1 FROM task_steps s "
                "WHERE s.task_id=t.id) AND NOT EXISTS (SELECT 1 FROM task_steps s "
                "WHERE s.task_id=t.id AND s.tool_id NOT LIKE 'computer\\_%' ESCAPE '\\') LIMIT 32"
            ).fetchall()
            found = []
            for row in rows:
                task = records.task(UUID(row[0]))
                assert task is not None
                attempts = records.open_attempts(task.id)
                runs = [self._runs[item.id] for item in attempts if item.id in self._runs]
                if any(
                    not run.done.is_set() and (run.stuck or not run.never_sent()) for run in runs
                ):
                    continue  # Its helper did not end. Only a new start of Studio clears this.
                steps = {step.id: step for step in records.steps(task.id)}
                found.append(
                    (task, tuple(self._effect(item, steps[item.step_id]) for item in attempts))
                )
            return found

        with self._gate.lock:
            self._end_without_permission()
            tasks = TaskManager(TaskRepository(self._db))
            for task, effects in self._db.read(read):
                if self._gate.count(task.id):
                    continue
                try:
                    at = max(self._clock(), task.updated_at)
                    tasks.reconcile_unknown(task.owner_id, task.id, task.version, effects, at)
                except LifecycleError:
                    continue

    # The answer for the chat

    def view(self, owner: str, task_id: UUID) -> CommandView:
        self.settle()

        def read(
            connection: sqlite3.Connection,
        ) -> tuple[Task, Step, Attempt | None, UUID | None]:
            records = TaskRecords(connection)
            task = records.task(task_id)
            steps = [] if task is None else records.steps(task_id)
            if task is None or task.owner_id != owner or len(steps) != 1:
                raise NotFound("Task was not found.")
            if steps[0].tool_id not in _TOOLS:
                raise NotFound("Task was not found.")
            row = connection.execute(
                "SELECT id FROM execution_attempts WHERE step_id=? "
                "ORDER BY attempt_no DESC LIMIT 1",
                (str(steps[0].id),),
            ).fetchone()
            attempt = None if row is None else records.attempt(UUID(row[0]))
            pending = [
                item.id for item in records.live_approvals(task_id) if item.status == "PENDING"
            ]
            return task, steps[0], attempt, pending[0] if pending else None

        task, step, attempt, approval = self._db.read(read)
        state, text, code = self._told(task, step, attempt)
        return CommandView(state, text, code, task.id, approval)

    def _told(self, task: Task, step: Step, attempt: Attempt | None) -> tuple[ViewState, str, str]:
        what = _described(step)
        if attempt is not None and attempt.phase in {"RESULT", "CLOSED"}:
            # What was seen counts, also if the task ended later than planned, as after sleep.
            if attempt.result_evidence:
                result = ComputerResult.model_validate(attempt.result_evidence)
                if result.state == "refused":
                    return (
                        "failed",
                        _refused_text(what, result.code) + self._left(step, attempt.id),
                        result.code,
                    )
                return "done", _done_text(step, what, result), result.state.upper()
            if attempt.outcome == "NOT_EXECUTED":
                return "failed", f"Nothing was done: {what}. It could not start.", "NOT_STARTED"
            run = self._runs.get(attempt.id)
            if run is not None and run.never_sent():
                if step.tool_id != "computer_copy":
                    return "failed", f"Stopped before it began: {what}.", "STOPPED"
                left = f" There is no copy.{self._left(step, attempt.id)}"
                if run.part and not run.done.is_set():
                    left = f" I am still removing my unfinished file {_part(step, attempt.id)}."
                return "failed", f"Stopped before it was complete: {what}.{left}", "STOPPED"
            if run is not None and run.grant.tool in CHANGES and run.result is not None:
                # It ended after a stop or its time, but the core itself saw how.
                seen = ComputerResult.model_validate(run.result)
                if seen.state == "refused":
                    return (
                        "failed",
                        _refused_text(what, seen.code) + self._left(step, attempt.id),
                        seen.code,
                    )
                return "done", _done_text(step, what, seen), seen.state.upper()
            return (
                "unclear",
                f"It is not clear whether this happened: {what}. {self._seen_now(step, attempt.id)}"
                "I do not try it again by myself.",
                "UNCLEAR",
            )
        if task.status == "AWAITING_APPROVAL":
            return "approval", f"Waiting for your approval: {what}.", "APPROVAL"
        if task.status == "CANCELLED":
            if task.cancellation_cause == _ENDED:
                return "failed", f"Not done: {what}. The permission ended.", "NOT_ALLOWED"
            return "failed", f"Stopped before it began: {what}.", "STOPPED"
        if task.status in {"BLOCKED", "FAILED"}:
            reason = {
                "APPROVAL_REJECTED": "You rejected it",
                "APPROVAL_EXPIRED": "The approval ran out",
                "TASK_TIMED_OUT": "The time ran out",
            }.get(task.error_code or "", "The permission is no longer valid")
            return "failed", f"Not done: {what}. {reason}.", task.error_code or "NOT_ALLOWED"
        if task.status == "UNKNOWN_OUTCOME":
            return "unclear", f"It is not clear whether this happened: {what}.", "UNCLEAR"
        return "working", f"Working on it: {what}.", "WORKING"

    def _left(self, step: Step, attempt: UUID) -> str:
        """Studio's own unfinished file, if Windows did not remove it."""
        run = self._runs.get(attempt)  # Not known after a restart. Then Studio looks.
        if step.tool_id != "computer_copy" or (run is not None and not run.part):
            return ""
        name = _part(step, attempt)
        there = self._there(name)
        if there is None:
            place = Path(str(step.arguments["target"])).parent
            return (
                f" I could not look whether my unfinished file {unfinished(attempt)} is still in "
                f"{place}. I do not delete it."
            )
        if not there:
            return ""
        return f" My unfinished file {name} is still there. I do not delete it. You can."

    def _seen_now(self, step: Step, attempt: UUID) -> str:
        """For a change: which of the two names is there now. This only looks."""
        if step.tool_id not in CHANGES:
            return "Look at the laptop. "
        found = []
        for name in (step.arguments.get("item"), step.arguments.get("becomes")):
            if name is not None and (there := self._there(str(name))) is not None:
                found.append(f"{name} is {'there' if there else 'not there'}.")
        left = self._left(step, attempt).strip()
        if left:
            found.append(left)
        return f"I looked: {' '.join(found)} " if found else "Look at the laptop. "

    def _audit(self, owner: str, event: str, *refs: str) -> None:
        entry = AuditEntry(
            actor=owner, event_code=event, occurred_at=self._clock(), evidence_refs=refs
        )
        with self._gate.lock:
            self._gate.write(self._db, lambda c: TaskRecords(c).append_audit(entry))


def _request(key: str, text: str) -> TaskIntake:
    return TaskIntake(
        instruction=text.strip()[:4000],
        idempotency_key=f"computer.{key}",
        metadata={"source": "computer"},
    )


def _counted(number: int, name: str) -> list[str]:
    return [] if number == 0 else [f"{number} {name}{'' if number == 1 else 's'}"]


def _wide_folder(answer: Answer, settings: ComputerSettings) -> Answer:
    """Say why a file or folder is not found: an older folder is no longer allowed."""
    if answer.code not in {"FILE_NOT_FOUND", "FOLDER_NOT_FOUND"}:
        return answer
    try:
        names = [folder.name for folder in settings.folders if too_wide(Path(folder.path))]
    except (Denied, OSError):
        return answer
    if not names:
        return answer
    return Answer(
        "FOLDER_TOO_WIDE",
        f"{answer.text} I do not use {', '.join(names)}, because it is a whole user folder, "
        "Documents, Desktop or Downloads. Remove it in Settings and add single folders inside it.",
    )


_CHANGE: dict[type[Command], str] = {
    CreateFolder: "computer_create_folder",
    MoveItem: "computer_move",
    RenameItem: "computer_rename",
    CopyItem: "computer_copy",
    UndoLast: "computer_undo",
}


def _part(step: Step, attempt: UUID) -> str:
    """Studio's own unfinished file of a copy, such as "Archive/studio-unfinished-1.part"."""
    return f"{str(step.arguments['becomes']).rpartition('/')[0]}/{unfinished(attempt)}"


def _refused_change(run: _Run) -> bool:
    """Windows said no, and the item was seen in its old place."""
    return run.grant.tool in CHANGES and run.result is not None and run.result["state"] == "refused"


def _changed(command: Command, why: str = "") -> Answer:
    if isinstance(command, Change):
        code = why if why in _WHY else "NOT_POSSIBLE"
        return Answer(code, f"Nothing was done. {_WHY.get(code, 'Windows did not allow it.')}")
    if isinstance(command, OpenProgram):
        return Answer(
            "PROGRAM_CHANGED",
            f"{command.program.name} is missing or was changed since you added it, for example by "
            "an update. Remove it in Settings and add it again.",
        )
    if isinstance(command, OpenFolder):
        if why == "FOLDER_TOO_WIDE":
            return Answer(
                "FOLDER_TOO_WIDE",
                f"I do not use {command.folder.name}, because it is a whole user folder, "
                "Documents, Desktop or Downloads. Remove it in Settings and add single folders "
                "inside it.",
            )
        return Answer("FOLDER_NOT_FOUND", "The folder was moved or changed, or is not there.")
    return Answer("FILE_NOT_FOUND", "The file or its folder was moved or changed.")


def _checked(tool: str, answer: dict[str, str] | None) -> Document | None:
    """Only an answer that makes sense for this action. Anything else is unclear."""
    if (
        answer is None
        or not set(answer) <= {"state", "code"}
        or answer.get("state") not in _STATES[tool]
        or not _CODE.fullmatch(answer.get("code", ""))
    ):
        return None
    return {"state": answer["state"], "code": answer.get("code", "")}


def _described(step: Step) -> str:
    values = {name: str(value) for name, value in step.arguments.items()}
    match step.tool_id:
        case "computer_open_site":
            return f"open {values['site']}"
        case "computer_search":
            return f"search {values['site']} for {values['query']}"
        case "computer_open_address":
            return f"open {values['url']}"
        case "computer_open_program":
            return f"open {values['program']}"
        case "computer_open_file":
            return f"open {values['folder']}/{values['file']}"
        case "computer_open_folder":
            shown = (
                f"{values['folder']}/{values['inside']}"
                if values.get("inside")
                else values["folder"]
            )
            return f"open folder {shown}"
        case "computer_lock":
            return "lock the laptop"
        case "computer_whatsapp":
            return f"open the chat with {values['person']}"
        case "computer_create_folder":
            return f"create the folder {values['becomes']}"
        case "computer_move":
            return f"move {values['item']} to {values['becomes'].rpartition('/')[0]}"
        case "computer_rename":
            return f"rename {values['item']} to {values['becomes'].rpartition('/')[2]}"
        case "computer_copy":
            return f"copy {values['item']} to {values['becomes'].rpartition('/')[0]}"
        case "computer_undo":
            return f"undo the last change, so that {values['item']} is {values['becomes']} again"
    return "put the laptop to sleep"


def _done_text(step: Step, what: str, result: ComputerResult) -> str:
    state = result.state
    if state == "started":
        return f"Windows started {step.arguments['program']}."
    if state == "locked":
        return "The laptop was locked."
    if state == "slept":
        return "The laptop was asleep and is awake again."
    if state in {"created", "moved", "renamed", "copied", "undone"}:
        place, _, name = str(step.arguments["becomes"]).rpartition("/")
        more = {
            "NEW_INSIDE": " Something new came into the folder at the last moment. It was not in "
            "your approval, and it is in the folder now.",
            "INSIDE_UNCLEAR": " I could not look inside the folder afterwards.",
        }.get(result.code, "")
        text = {
            "created": f"The folder {place}/{name} was created.",
            "moved": f"{step.arguments.get('item')} is now in {place}.",
            "renamed": f"{step.arguments.get('item')} is now called {name}.",
            "copied": f"A copy of {step.arguments.get('item')} is now in {place}.",
            "undone": f"Undone: {step.arguments.get('item')} is {place}/{name} again.",
        }[state]
        return text + more
    if step.tool_id == "computer_search" and step.arguments.get("play"):
        return (
            f"Windows accepted it: {what}. Choose the video yourself; Studio does not click "
            "anything."
        )
    return f"Windows accepted it: {what}."


_WHY = {
    "TARGET_CHANGED": "The file was exchanged after you asked.",
    "PROGRAM_CHANGED": "The program was changed since you added it. Add it again in Settings.",
    "SETTINGS_CHANGED": "The computer settings were changed in the meantime.",
    "LAPTOP_BUSY": "Something else is running now.",
    "STOPPED": "It was stopped before it began.",
    "NAME_NOT_FOUND": "The file is not there any more.",
    "NOT_FOUND": "Windows did not find it.",
    "NO_PROGRAM": "Windows has no program for this kind of file.",
    "NOT_WHATSAPP": "Nothing was opened. I could not make sure that the WhatsApp app from the "
    "Microsoft Store is the program for this link.",
    "ACCESS_DENIED": "Windows did not allow it.",
    "NEEDS_ADMINISTRATOR": "It needs an administrator, and I never act as one.",
    "BLOCKED_BY_POLICY": "A rule of this laptop blocks it.",
    "STUDIO_IS_ADMINISTRATOR": "Studio runs as administrator. Start it normally.",
    "APPROVAL_ENDED": "The permission ran out before it could begin.",
    "CHANGED_SINCE": "Something about it changed after you asked. Ask again.",
    "NAME_TAKEN": "There is already something with this name. I never replace it.",
    "IN_USE": "Another program is using it.",
    "FOLDER_NOT_COPIED": "I copy only single files, not folders.",
    "TOO_LARGE": "I copy only files up to 2 GB.",
    "LITTLE_SPACE": "Less than 1 GB would stay free on the drive.",
    "ENCRYPTED": "Windows encrypted this file. The copy would not be encrypted, so I do not make "
    "one.",
    "MARK_UNCLEAR": "I could not keep its mark that it came from the internet.",
    "COPY_INCOMPLETE": "The copy was not complete, so I did not keep it.",
    "COPY_FAILED": "Windows could not read or write the file.",
    "TOO_SLOW": "It took longer than 120 seconds. There is no copy.",
    "UNDO_NOTHING": "There is no change that I can undo. I know only the last change since Studio "
    "was started.",
    "UNDO_SETTINGS": "The computer settings were changed after the last change, so I do not "
    "undo it.",
    "UNDO_USED": "The undo of the last change was already done or tried. There is no second try.",
    "UNDO_UNCLEAR": "It is not clear how the last change ended, so I do not undo it.",
    "UNDO_UNKNOWN": "I could not check it completely after the last change, so I do not undo it.",
    "UNDO_EXCHANGED": "It, or one of the two folders, is not the same one as after the change.",
    "UNDO_CHANGED": "It was changed after the last change, so I do not undo that.",
    "STILL_CHECKING": "I am still checking another change. Ask again. "
    "If this stays, start Studio again.",
    "DISK_FULL": "The disk is full.",
    "OTHER_DRIVE": "It is on another drive. I move only inside one drive.",
    "NOT_CHANGEABLE": 'This folder has no tick "May be changed" in Settings, Computer control.',
    "PLACE_PROTECTED": "This place belongs to Studio or to Windows.",
    "PLACE_UNCLEAR": "I could not check this place safely.",
    "CONTAINS_ALLOWED": "It is or contains a folder from your list in Settings.",
    "FOLDER_TOO_WIDE": "This is a whole user folder, Documents, Desktop or Downloads.",
    "FILE_TYPE_DENIED": "I change only documents, pictures, audio and video.",
    "ENDING_CHANGED": "The ending of a file, such as .pdf, must stay the same.",
    "SAME_NAME": "The new name differs only in capital letters, or not at all.",
    "SAME_PLACE": "It is already there.",
    "INTO_ITSELF": "A folder cannot go into itself.",
    "PRIVATE_INSIDE": "There is a private file or folder in it, such as .env, .git or a key.",
    "TOO_MANY_ENTRIES": "It has more than 500 files and folders inside.",
    "LINK_REFUSED": "It is or contains a link, or a file with more than one name.",
    "CLOUD_ONLY": "It is only in the cloud. Download it first.",
    "PATH_TOO_LONG": "A full path would be longer than 240 characters.",
    "DATE_NOT_USABLE": "Its date is damaged, so I cannot show you what you would approve.",
    "ROOT_IDENTITY_MISMATCH": "A folder from Settings was moved or exchanged. Remove it there and "
    "add it again.",
    "HANDLE_IDENTITY_MISMATCH": "Something about it changed while I looked. Ask again.",
    "UNSUPPORTED_FILESYSTEM": "I change files only on a drive with the file system NTFS.",
    "NONLOCAL_VOLUME": "I change files only on a drive inside this laptop.",
    "CASE_SENSITIVE_DIRECTORY": "This folder treats capital and small letters as different names.",
}


def _refused_text(what: str, code: str) -> str:
    return f"Not done: {what}. {_WHY.get(code, 'Windows did not do it.')}"
