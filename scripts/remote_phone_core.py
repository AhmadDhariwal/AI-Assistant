"""What the disposable test core of remote_phone_qual.py does differently. Never part of Studio.

The phone test needs replies that are slow enough to watch, an answer that is held back while the
owner turns flight mode on, one invented coding task, and a cloud provider that is not real. It is
loaded only in the core process that the phone test starts, with a disposable database.

For Stage 5 it also simulates the coding agent, the search, the web pages and the action of a task,
and it opens the lock of ``controller.production`` for this one process (ADR-0017).
"""

from __future__ import annotations

import asyncio
import functools
import json
import os
import sys
import tempfile
import threading
import time
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import httpx

if TYPE_CHECKING:
    from uuid import UUID

    from ai_assistant.coding.codex_sandbox import CodexRuntimeAttestation
    from ai_assistant.coding.workflow import CodexEligibility, CodingWorkflowManager
    from ai_assistant.remote.controller import RemoteController
    from ai_assistant.storage.records import Step, Task

CLOUD_PROFILE = "openai-gpt-6-luna-standard-2026-12"
CLOUD_TEXT = "Simulated cloud reply. Nothing was sent to a provider."
CODING_GOAL = "Invented coding task"
LIVE_NAMES = {"127.0.0.1", "localhost", "::1", None}

# Stage 5. Everything here is invented.
FOLDER_PREFIX = "studio-phone-test-"
CLOUD_KEY, SEARCH_KEY = "sk-simulated-", "tvly-simulated-"
REAL_KEYS = {"OPENAI_API_KEY", "GEMINI_API_KEY", "DEEPSEEK_API_KEY", "TAVILY_API_KEY"}
PROJECT, CODE_FILE = "demo-pricing", "pricing_calc.py"
SUMMARY_TEXT = "Simulated summary. Nothing was sent to a provider [src-1]."
PAGE_ADDRESS = "https://peps.python.org/pep-0695/"
CODE = '''"""Invented prices. Only for the phone test."""


def apply_discount_cents(price_cents: int, discount_pct: int) -> int:
    if price_cents < 0:
        raise ValueError("A negative price is not allowed.")
    discount = (price_cents * discount_pct) // 10
    return max(0, price_cents - discount)
'''


def _number(file: Path) -> float:
    try:
        return float(file.read_text(encoding="ascii"))
    except (OSError, ValueError):
        return 0.0


def _slow_replies(folder: Path) -> None:
    from ai_assistant.llm import adapters, gateway

    async def words(messages: Any, info: Any) -> AsyncIterator[str]:
        """One word each half second, for as long as the file ``reply`` says."""
        for number in range(1, max(2, int(_number(folder / "reply") * 2)) + 1):
            yield f"word {number} "
            await asyncio.sleep(0.5)

    adapters._mock_stream = words  # type: ignore[assignment]
    # Studio ends a mock reply after 5 seconds. Here it must still run when the owner presses
    # Emergency Stop, or the test would prove nothing. How fast a stop must work is not changed.
    gateway.OFFLINE_SECONDS = 150


def _held_answer(folder: Path) -> None:
    from ai_assistant.api.services import Services

    real = Services.submit_message

    @functools.wraps(real)
    def submit(*args: Any, **kwargs: Any) -> Any:
        """The message is stored first. Only the answer to the phone comes later."""
        result = real(*args, **kwargs)
        file = folder / "hold"
        seconds = _number(file)
        if seconds:
            file.write_text("0", encoding="ascii")
            time.sleep(seconds)
        return result

    Services.submit_message = submit  # type: ignore[method-assign]


def _coding_task() -> None:
    """A real one needs Codex, and the disposable folder has none."""
    from ai_assistant.api.schemas import CodingTaskDetail, CodingTaskSummary
    from ai_assistant.api.services import Services

    now = datetime.now(UTC).isoformat()
    shared = {
        "task_id": "00000000-0000-4000-8000-00000000c0de",
        "agent_id": "codex",
        "workspace_id": "invented-workspace",
        "workspace_name": "invented",
        "goal": CODING_GOAL,
        "status": "applied",
        "created_at": now,
        "updated_at": now,
    }
    summary = CodingTaskSummary.model_validate(
        {**shared, "changed_file_count": 1, "verification_passed": True, "settled_micro_usd": 0}
    )
    approval = {
        "approval_id": "00000000-0000-4000-8000-00000000c0df",
        "stage": "isolated_execution",
        "status": "APPROVED",
        "fingerprint": "a" * 64,
        "expires_at": now,
    }
    detail = CodingTaskDetail.model_validate(
        {
            **shared,
            "display_name": "Codex",
            "execution_approval": approval,
            "verification": {"passed": True},
            "summary": "Invented result.",
        }
    )
    Services.list_coding_tasks = lambda self, owner: [summary]  # type: ignore[method-assign]
    Services.get_coding_task = lambda self, owner, task_id: detail  # type: ignore[method-assign]


def _stream(text: str, name: str = "simulated") -> bytes:
    shared = {"id": name, "object": "chat.completion.chunk", "created": 1}

    def frame(choices: list[object], **more: object) -> bytes:
        content = {**shared, "model": "gpt-6-luna", "choices": choices, **more}
        return f"data: {json.dumps(content)}\n\n".encode()

    usage = {
        "prompt_tokens": 18,
        "completion_tokens": 9,
        "total_tokens": 27,
        "completion_tokens_details": {"reasoning_tokens": 0},
    }
    delta = {"role": "assistant", "content": text}
    return (
        frame([{"index": 0, "delta": delta, "finish_reason": "stop"}])
        + frame([], usage=usage)
        + b"data: [DONE]\n\n"
    )


def price_clock() -> Callable[[], datetime]:
    """The provider is simulated, so a price review that has ended must not stop the test."""
    from ai_assistant.llm.profiles import get_reviewed_profile

    now = datetime.now(UTC)
    revision = get_reviewed_profile(CLOUD_PROFILE, now).pricing.revision
    back = timedelta()
    if not revision.effective_from <= now < revision.effective_until - timedelta(hours=3):
        back = now - (revision.effective_until - timedelta(hours=12))
    return lambda: datetime.now(UTC) - back


def _simulated_cloud(folder: Path) -> None:
    import ai_assistant.api.app as app

    real = app.create_app

    async def answer(request: httpx.Request) -> httpx.Response:
        with (folder / "cloud-requests.txt").open("a", encoding="ascii") as log:
            log.write("1\n")
        return httpx.Response(
            200, headers={"content-type": "text/event-stream"}, content=_stream(CLOUD_TEXT)
        )

    app.create_app = functools.partial(
        real, clock=price_clock(), live_transports={"openai": httpx.MockTransport(answer)}
    )


def only_this_laptop(event: str, args: tuple[Any, ...]) -> None:
    """A second lock: this process cannot look up any other computer's name."""
    if event in ("socket.getaddrinfo", "socket.gethostbyname"):
        name = args[0].decode("ascii", "replace") if isinstance(args[0], bytes) else args[0]
        if name not in LIVE_NAMES:
            raise OSError("The test core talks only to this laptop.")


# Stage 5.


def changed_code(before: str, number: str) -> str:
    """What the simulated agent makes of the demo file. The number is new in each run."""
    return before.replace("// 10\n", "// 100\n") + f"\n\n# Control number {number}\n"


def invent_project(folder: Path) -> Path:
    """The disposable demo project. Returns the one file that the simulated agent changes."""
    project = folder / "workspace" / PROJECT
    (project / ".git").mkdir(parents=True)
    (project / ".git/config").write_text("[core]\nbare = false\n", encoding="ascii")
    file = project / CODE_FILE
    file.write_text(CODE, encoding="utf-8", newline="\n")
    return file


def price_problem(now: datetime | None = None) -> str:
    """The phone uses its own clock, so the test cannot go back to a time with a valid price."""
    from ai_assistant.coding.workflow import CODEX_PROFILE_KEY
    from ai_assistant.llm.profiles import get_reviewed_profile

    now = now or datetime.now(UTC)
    for key in (CLOUD_PROFILE, CODEX_PROFILE_KEY):
        try:
            for moment in (now, now + timedelta(hours=3)):
                profile = get_reviewed_profile(key, moment)
                profile.pricing.effective(profile.destination, moment)
        except Exception:
            return (
                f"The reviewed price of {key} is not valid today. Stage 5 cannot be tested with an "
                "older time, because the phone refuses expired approvals. Renew the price first."
            )
    return ""


def must_be_disposable(folder: Path) -> None:
    """Refuses to simulate anything outside the folder of the phone test."""
    invented = (folder / "simulated.env").read_text(encoding="ascii").split("\n")
    if (
        not folder.name.startswith(FOLDER_PREFIX)
        or folder.parent != Path(tempfile.gettempdir()).resolve()
        or Path.cwd().resolve() != folder
        or REAL_KEYS & {name.upper() for name in os.environ}
        or [line.partition("-simulated-")[0] for line in invented]
        != ["ENABLE_LIVE_CHAT=true", "OPENAI_API_KEY=sk", "TAVILY_API_KEY=tvly", ""]
    ):
        raise SystemExit("Stage 5 is simulated only in the disposable folder of the phone test.")


def _log(file: Path, line: str) -> None:
    with file.open("a", encoding="utf-8") as log:
        log.write(line.replace("\n", " ") + "\n")


def _open_the_lock(folder: Path, seen: dict[str, Any]) -> None:
    """Only for this one start, and only with a database inside the disposable folder."""
    from ai_assistant.remote import controller

    real = controller.production

    def production(database: Any) -> RemoteController | None:
        if database.path is None or folder not in database.path.resolve().parents:
            raise RuntimeError("Not the disposable database.")
        controller.STAGE_5_LOCKED = False
        try:
            seen["remote"] = real(database)
        finally:
            controller.STAGE_5_LOCKED = True
        return seen["remote"]

    controller.production = production


def _simulated_search(folder: Path) -> dict[str, Any]:
    from ai_assistant.retrieval import TAVILY_SEARCH_ENDPOINT, TAVILY_USAGE_ENDPOINT

    log = folder / "search-requests.txt"
    usage = {
        "key": {"usage": 3, "limit": 1000},
        "account": {
            "current_plan": "Researcher",
            "plan_usage": 3,
            "plan_limit": 1000,
            "paygo_usage": 0,
            "paygo_limit": 0,
        },
    }
    found = {
        "results": [
            {
                "title": "Simulated page",
                "url": PAGE_ADDRESS,
                "content": "Simulated: PEP 695 adds a short syntax for type parameters.",
                "score": 0.9,
            }
        ],
        "request_id": "simulated-1",
        "usage": {"credits": 1},
    }
    text = (
        b"<html><head><title>Simulated page</title></head><body><main><h1>Simulated page</h1>"
        b"<p>This page is invented. PEP 695 adds a short syntax for generic functions, classes "
        b"and type aliases.</p></main></body></html>"
    )

    def reply(kind: str, content: bytes) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": kind}, stream=httpx.ByteStream(content))

    def search(request: httpx.Request) -> httpx.Response:
        for name, address, answer in (
            ("account", TAVILY_USAGE_ENDPOINT, usage),
            ("search", TAVILY_SEARCH_ENDPOINT, found),
        ):
            if str(request.url) == address:
                _log(log, name)
                return reply("application/json", json.dumps(answer).encode())
        return httpx.Response(404)

    def page(request: httpx.Request) -> httpx.Response:
        _log(log, "page")
        return reply("text/html; charset=utf-8", text)

    return {
        "tavily_transport_factory": lambda target: httpx.MockTransport(search),
        "public_http_transport_factory": lambda target: httpx.MockTransport(page),
        # An address is only looked up here. ``page`` answers instead of it.
        "public_resolver": lambda host, port: ["93.184.216.34"],
    }


class _Words(httpx.AsyncByteStream):
    """One word each half second, for as long as the file ``reply`` says."""

    def __init__(self, folder: Path) -> None:
        self._folder = folder

    async def __aiter__(self) -> AsyncIterator[bytes]:
        name = f"simulated-{uuid4()}"  # Studio settles each request only once.
        shared = {"id": name, "object": "chat.completion.chunk", "created": 1}
        for number in range(1, max(2, int(_number(self._folder / "reply") * 2)) + 1):
            choice = {"index": 0, "delta": {"content": f"word {number} "}, "finish_reason": None}
            content = {**shared, "model": "gpt-6-luna", "choices": [choice]}
            yield f"data: {json.dumps(content)}\n\n".encode()
            await asyncio.sleep(0.5)
        yield _stream("The end.", name)


def _simulated_provider(folder: Path) -> httpx.AsyncBaseTransport:
    async def answer(request: httpx.Request) -> httpx.Response:
        _log(folder / "cloud-requests.txt", "1")
        if json.loads(request.content).get("stream"):
            headers = {"content-type": "text/event-stream"}
            return httpx.Response(200, headers=headers, stream=_Words(folder))
        message = {"role": "assistant", "content": SUMMARY_TEXT}
        return httpx.Response(
            200,
            json={
                "id": f"simulated-{uuid4()}",
                "object": "chat.completion",
                "created": 1,
                "model": "gpt-6-luna",
                "choices": [{"index": 0, "finish_reason": "stop", "message": message}],
                "usage": {"prompt_tokens": 90, "completion_tokens": 12, "total_tokens": 102},
            },
        )

    return httpx.MockTransport(answer)


def _simulated_agent(folder: Path) -> None:
    """Works on a real copy of the demo project and changes one file in it. Studio's own code then
    finds the change, asks the laptop and applies it. No agent, broker or test is started."""
    from ai_assistant.api.schemas import CodingFileChangeView, CodingVerificationView
    from ai_assistant.coding import workflow
    from ai_assistant.coding.verification import compute_proposed_changes, snapshot_workspace
    from ai_assistant.storage.repositories import TaskRecords

    manager_type = workflow.CodingWorkflowManager

    def eligible(self: CodingWorkflowManager, now: datetime | None = None) -> CodexEligibility:
        stopped = self._db.read(lambda c: TaskRecords(c).controls().stop_latched)
        return workflow.CodexEligibility(
            execution_permitted=not stopped,
            os_isolation_verified=True,
            blocked_code="STOP_ACTIVE" if stopped else None,
            blocked_reason="Emergency Stop is active." if stopped else None,
            simulated_provider=True,
            attestation=_invented_attestation(),
            stop_active=stopped,
            available_micro_usd=27_000_000,
        )

    async def cancelled(state: Any, seconds: float) -> bool:
        try:
            await asyncio.wait_for(state.cancel_event.wait(), seconds)
        except TimeoutError:
            return False
        return True

    async def work(self: CodingWorkflowManager, state: Any, copy: Path) -> None:
        workflow._copy_to_disposable(state.workspace_path, copy)
        if not self._context_is_current(state, copy):
            raise RuntimeError("The demo project changed after the approval.")
        before, old = snapshot_workspace(copy)
        self._emit(state, "disposable_copy_created", "A copy of the demo project is ready.")
        self._emit(state, "codex_started", "SIMULATED: no agent runs.")
        if await cancelled(state, max(4.0, _number(folder / "coding"))):
            self._finish_cancelled(state, "The simulated run was stopped.")
            return
        file = copy / CODE_FILE
        number = (folder / "control-number").read_text(encoding="ascii")
        text = changed_code(file.read_text(encoding="utf-8"), number)
        file.write_text(text, encoding="utf-8", newline="\n")
        self._emit(state, "codex_exited", "SIMULATED: the change is made.")
        self._emit(state, "verifying_diff", "Studio reads the change.")
        after, new = snapshot_workspace(copy)
        changes, unexpected, escaped = compute_proposed_changes(
            before, after, before_contents=old, after_contents=new, allowed_paths=state.target_paths
        )
        if await cancelled(state, 1.0):
            self._finish_cancelled(state, "The simulated run was stopped.")
            return
        if unexpected or escaped or [change.path for change in changes] != [CODE_FILE]:
            raise RuntimeError("Not exactly the one change.")
        change = changes[0]
        state.staged_changes = (
            CodingFileChangeView(
                path=change.path,
                kind=change.kind,
                before_sha256=change.before_sha256,
                after_sha256=change.after_sha256,
                unified_diff=change.unified_diff,
                added_lines=change.added_lines,
                removed_lines=change.removed_lines,
            ),
        )
        state.staged_after_bytes = {CODE_FILE: file.read_bytes()}
        state.verification = CodingVerificationView(
            passed=True, test_profile="none", test_output_excerpt="SIMULATED: no test was run."
        )
        self._prepare_review(state)

    async def run(
        self: CodingWorkflowManager, state: Any, attestation: CodexRuntimeAttestation
    ) -> None:
        async with self._exec_lock:
            try:
                if state.workspace_path.resolve() != folder / "workspace" / PROJECT:
                    raise RuntimeError("Not the demo project.")
                with tempfile.TemporaryDirectory(prefix="copy-", dir=folder) as place:
                    await work(self, state, Path(place) / "workspace")
            except asyncio.CancelledError:
                self._finish_cancelled(state, "The simulated run was stopped.")
            except Exception as error:
                state.status, state.error_code = "failed", "CODING_EXECUTION_ERROR"
                state.error_message = f"The simulated run failed ({type(error).__name__})."
                self._emit(state, "failed", state.error_message, terminal=True)
            finally:
                self._active_exec_task_id = None

    manager_type.evaluate_codex_eligibility = eligible  # type: ignore[method-assign]
    manager_type._run_isolated_execution = run  # type: ignore[method-assign]


def _invented_attestation() -> CodexRuntimeAttestation:
    from ai_assistant.coding.codex_sandbox import CodexRuntimeAttestation

    return CodexRuntimeAttestation(
        executable_path="SIMULATED",
        executable_sha256="1" * 64,
        appcontainer_profile="SIMULATED",
        appcontainer_sid="S-1-15-2-1",
        broker_endpoint="SIMULATED",
        wfp_verified=True,
        wfp_policy_digest="2" * 64,
        wfp_policy_digest_expected="2" * 64,
        wfp_enforcer_sha256="3" * 64,
        wfp_sublayer_weight=1,
        expected_sublayer_weight=1,
        attested_at=datetime.now(UTC).isoformat(),
        eligible=True,
    )


def _task_action(folder: Path) -> None:
    """A lamp that exists only in memory. Switching it on needs an approval, and looking at it
    takes as long as the file ``step`` exists. Each action is written down."""
    from ai_assistant.api import services
    from ai_assistant.desktop import target as desktop
    from ai_assistant.runtime.executor import RunningTool
    from ai_assistant.runtime.worker import _DirectSkill
    from ai_assistant.tools import desktop_fixture as lamp
    from ai_assistant.tools.policy import Policy, Scope, digest
    from ai_assistant.tools.registry import PHASE_ONE

    actions = folder / "task-actions.txt"

    class Lamp(lamp.SyntheticIndicator):
        def off(self) -> None:
            with self._lock:
                self._reading = lamp.Reading(indicator="off")

        def set_on(self, attempt: UUID, interlock: Any, expires: datetime) -> Any:
            reading = super().set_on(attempt, interlock, expires)
            _log(actions, f"on {attempt}")
            return reading

    class LampTools(lamp.IndicatorTools):
        """Its parent accepts only a database in memory. This one is disposable as well."""

        def __init__(self, database: Any, clock: Callable[[], datetime]) -> None:
            self._db, self._clock = database, clock
            self._fixture = Lamp(_invented_window(desktop))
            target = self._fixture.enrolled
            self._scope = Scope(
                boundary="indicator_fixture",
                root_identity=digest(target.window.model_dump(mode="json")),
                target_identity=digest(target.model_dump(mode="json")),
            )

        def _observe(self, attempt: UUID, arguments: Any) -> RunningTool:
            running = super()._observe(attempt, arguments)
            _log(actions, f"look {attempt}")

            async def wait() -> Any:
                while (folder / "step").exists():
                    await asyncio.sleep(0.05)
                return await running.wait()

            return RunningTool(wait, launch_evidence=running.launch_evidence)

    tools = tuple(
        # The owner needs time to sign out while the first step runs.
        lamp.Tool(
            item.name, item.arguments, item.output, item.risk, item.boundary, 128, 900, enabled=True
        )
        for item in lamp.TOOLS
    )
    made: list[LampTools] = []
    executor, approvals, worker = services.Executor, services.ApprovalManager, services.Worker

    def evidence(task: Task, step: Step) -> Any:
        return made[-1].evidence(task, step)

    def with_lamp(
        database: Any, tasks: Any, policy: Any, manager: Any, clock: Any, fixtures: Any
    ) -> Any:
        made.append(LampTools(database, clock))
        everything = {**fixtures, **made[-1].fixtures()}
        return executor(database, tasks, policy, manager, clock, everything)

    async def propose(task: Task) -> tuple[Any, ...]:
        made[-1]._fixture.off()  # type: ignore[attr-defined]
        both = "two steps" in task.instruction.casefold()
        names = (lamp.OBSERVE, lamp.SET_ON) if both else (lamp.SET_ON,)
        return tuple(_DirectSkill(name, f"simulated-{name}") for name in names)

    patched: Any = services
    patched.Policy = functools.partial(Policy, PHASE_ONE.extended(tools))
    patched.ApprovalManager = functools.partial(approvals, evidence=evidence)
    patched.Executor = with_lamp
    patched.Worker = functools.partial(worker, proposer=propose)


def _invented_window(desktop: Any) -> Any:
    who = desktop.Identity(
        pid=12,
        created=800,
        image=r"C:\Simulated\lamp.exe",
        user="S-1-5-21-1",
        logon="S-1-5-5-1-2",
        session=4,
        integrity="S-1-16-8192",
        elevated=False,
        ui_access=False,
    )
    window = desktop.Window(
        process=who, hwnd=201, window_class=desktop.WINDOW_CLASS, instance="a" * 32
    )
    controls = tuple(
        desktop.Control(
            hwnd=number,
            parent=201,
            pid=12,
            identifier=name,
            control_type=kind,
            invoke=invoke,
            enabled=True,
            runtime_id=(0, number),
        )
        for number, name, kind, invoke in (
            (202, desktop.INDICATOR_ID, desktop.TEXT, False),
            (203, desktop.SET_ON_ID, desktop.BUTTON, True),
        )
    )
    return desktop.Snapshot(window=window, controls=controls, interactive=True)


def _watched_services(folder: Path, seen: dict[str, Any]) -> None:
    """Holds back one answer, and writes down each fingerprint and what a plan looks for."""
    from ai_assistant.api.services import Services
    from ai_assistant.remote.confirmations import PhoneConfirmations

    start, create, inspect = (
        Services.__init__,
        Services.create_coding_task,
        Services.inspect_workspace,
    )

    @functools.wraps(start)
    def started(self: Any, *args: Any, **kwargs: Any) -> None:
        start(self, *args, **kwargs)
        seen["services"] = self

    @functools.wraps(create)
    def created(*args: Any, **kwargs: Any) -> Any:
        """The proposal is stored first. Only the answer to the phone comes later."""
        result = create(*args, **kwargs)
        seconds = _number(folder / "hold")
        if seconds:
            (folder / "hold").write_text("0", encoding="ascii")
            time.sleep(seconds)
        return result

    @functools.wraps(inspect)
    def inspected(self: Any, query: Any, *args: Any, **kwargs: Any) -> Any:
        _log(folder / "plan-queries.txt", query.text)
        return inspect(self, query, *args, **kwargs)

    confirm = PhoneConfirmations._finish

    @functools.wraps(confirm)
    def confirmed(self: Any, admitted: Any) -> dict[str, object]:
        """Writes down for which operation a fingerprint was accepted."""
        result = confirm(self, admitted)
        token = self._tokens[result["confirmation"]]
        _log(folder / "fingerprints.txt", token.operation)
        if token.operation == "approvals.decide":
            _log(folder / "confirmed-approvals.txt", str(token.params["approval_id"]))
        return result

    PhoneConfirmations._finish = confirmed  # type: ignore[method-assign]
    Services.__init__ = started  # type: ignore[method-assign]
    Services.create_coding_task = created  # type: ignore[method-assign]
    Services.inspect_workspace = inspected  # type: ignore[method-assign]


def _facts(folder: Path, seen: dict[str, Any]) -> None:
    """What only this process knows. The test asks with the file ``ask``. Nothing is changed."""
    from ai_assistant.remote.identity import Call
    from ai_assistant.remote.permissions import TABLE, Refused

    def refusals() -> dict[str, str]:
        """Asks the core itself, past the gateway, for all 66 operations without a phone."""
        authority = seen["remote"]._authority
        login = authority._login()
        who = {} if login is None else {"login": login}
        found = {}
        for item in TABLE:
            values = {
                "uuid": "00000000-0000-4000-8000-000000000000",
                "count": 0,
                "word": "X",
            }
            params = {n: values[k] for n, k in item.params.items() if "{" + n + "}" in item.path}
            body = {"system.stop": {"action": "activate"}, "tasks.resume": {"action": "retry"}}
            content = None if item.read else {**body.get(item.name, {}), "text": "Invented"}
            try:
                authority.admit(Call(item.name, params, content, who, "simulated"))
                found[item.name] = "OPEN"
            except Refused as refusal:
                found[item.name] = refusal.code
        return found

    def unused() -> int:
        """Approvals of the phone that were given and not used."""
        services = seen["services"]
        held = [
            *services._research_auths.values(),
            *services._synthesis_consents.values(),
            *services._consents.values(),
        ]
        return sum(item.session.startswith("phone:") for item in held)

    def answer() -> None:
        while True:
            time.sleep(0.05)
            try:
                asked = (folder / "ask").read_text(encoding="ascii")
                (folder / "ask").unlink()
            except OSError:
                continue
            try:
                found: object = {"refusals": refusals, "unused": unused}[asked]()
            except Exception as error:
                found = {"error": type(error).__name__}
            (folder / "answer.part").write_text(json.dumps(found), encoding="ascii")
            (folder / "answer.part").replace(folder / "answer")

    threading.Thread(target=answer, daemon=True).start()


def no_other_address(event: str, args: tuple[Any, ...]) -> None:
    """A third lock, for Stage 5: no connection to a number that nobody had to look up."""
    if event in ("socket.connect", "socket.sendto", "socket.sendmsg") and isinstance(
        args[-1], tuple
    ):
        if args[-1][0] not in LIVE_NAMES:
            raise OSError("The test core talks only to this laptop.")


def _no_other_address_in_asyncio() -> None:
    """On Windows, asyncio connects without the event that ``no_other_address`` hears."""
    from asyncio.windows_events import IocpProactor

    patched: Any = IocpProactor
    connect, sendto = patched.connect, patched.sendto

    def checked(self: Any, conn: Any, address: Any) -> Any:
        no_other_address("socket.connect", (conn, address))
        return connect(self, conn, address)

    def checked_sendto(self: Any, conn: Any, buf: Any, flags: int = 0, addr: Any = None) -> Any:
        no_other_address("socket.sendto", (conn, addr))
        return sendto(self, conn, buf, flags, addr)

    patched.connect, patched.sendto = checked, checked_sendto


def _install_stage_5(folder: Path) -> None:
    import ai_assistant.api.app as app

    must_be_disposable(folder)
    sys.addaudithook(no_other_address)
    _no_other_address_in_asyncio()
    seen: dict[str, Any] = {}
    _simulated_agent(folder)
    _task_action(folder)
    _watched_services(folder, seen)
    # The real time: the phone refuses an approval that has expired by its own clock.
    app.create_app = functools.partial(
        app.create_app,
        live_transports={"openai": _simulated_provider(folder)},
        **_simulated_search(folder),
    )
    _facts(folder, seen)
    _open_the_lock(folder, seen)


def install(folder: str, *, cloud: bool, stage: int = 4) -> None:
    sys.addaudithook(only_this_laptop)
    place = Path(folder)
    if stage == 5:
        _install_stage_5(place)
        return
    _slow_replies(place)
    _held_answer(place)
    _coding_task()
    if cloud:
        _simulated_cloud(place)
