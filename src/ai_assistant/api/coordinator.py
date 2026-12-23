"""User-driven sequential plans with explicit handoffs to independently gated services."""

import asyncio
from datetime import timedelta
from hashlib import sha256
from threading import Event
from uuid import UUID

from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from ai_assistant.api.auth import OwnerAuth, Principal
from ai_assistant.api.errors import PublicError, unauthorized
from ai_assistant.api.planning import (
    Action,
    Proposal,
    RequestPlan,
    Step,
    Workflow,
    build_steps,
    classify,
    route,
)
from ai_assistant.api.services import Services
from ai_assistant.api.workflow_store import WorkflowStore, conflict, terminate
from ai_assistant.llm.privacy import (
    contains_credential,
    contains_personal_data,
    contains_sensitive_data,
)
from ai_assistant.retrieval.contracts import RetrievalQuery


class Coordinator:
    def __init__(self, store: WorkflowStore, services: Services, auth: OwnerAuth) -> None:
        self.store = store
        self.services = services
        self.auth = auth
        self.cancels: dict[UUID, Event] = {}

    def preview(self, owner: str, body: RequestPlan) -> Workflow:
        self.store.check_chat(owner, body.conversation_id)
        text = body.objective.strip()
        for value in (text, body.model or "", body.provider or "", body.workspace_id or ""):
            self.services.guard_workflow_input(value)
            if contains_credential(value) or contains_sensitive_data(value) or "\x00" in value:
                raise PublicError(422, "PRIVATE_INPUT", "Remove sensitive input and retry.")
        fingerprint = sha256(body.model_dump_json().encode()).hexdigest()
        prior = self.store.find(owner, body.request_id, fingerprint)
        if prior:
            return self.project(owner, prior)
        intent, actions = classify(text)
        previous = None
        if body.previous_id:
            previous = self.store.get(owner, body.previous_id)
            if previous.conversation_id != body.conversation_id:
                raise conflict("Select a task in this conversation.")
        if intent == "follow_up":
            history = self.store.history(owner, body.conversation_id)
            if not previous and len(history) == 1:
                previous = history[0]
            if previous:
                # Never infer a mutation, consent, or a new model call from a reference.
                return self.project(owner, previous)
        now = self.store.clock()
        status = self.services.status()
        plan = Workflow(
            id=body.request_id,
            conversation_id=body.conversation_id,
            objective=text,
            intent=intent,
            steps=build_steps(actions),
            provider=body.provider,
            model=body.model,
            workspace_id=body.workspace_id or (previous.workspace_id if previous else None),
            previous_id=body.previous_id,
            created_at=now,
            updated_at=now,
            deadline=now + timedelta(minutes=20),
            generation=status.stop_generation,
        )
        if actions == ["restricted"]:
            terminate(plan, "blocked", "Restricted operation. No tools were started.")
        elif actions == ["clarify"]:
            plan.status = "clarify"
            plan.reason = "Choose a specific workflow from history or provide the missing scope."
        else:
            route(plan, status)
            if plan.status == "blocked":
                terminate(plan, "blocked", plan.reason)
        if len(actions) > 1 and plan.status == "preview" and not contains_personal_data(text):
            plan.planning_prompt = (
                "Return only JSON with steps, each having action and depends_on (zero-based "
                "earlier indices). Use each of these actions once: "
                + ", ".join(actions)
                + ". Keep specialist order. Each step after the first must depend "
                "on its predecessor. "
                "Do not execute tools. Objective: " + text
            )
        if actions == ["chat"]:
            return plan
        return self.store.save(owner, plan, "preview", fingerprint)

    def suggestion(self, owner: str, identifier: UUID, turn: UUID | None) -> Workflow:
        plan = self.store.get(owner, identifier)
        if plan.status != "preview" or not plan.planning_prompt:
            raise conflict("No open model planning request.")
        # Only an actual completed ModelGateway chat turn can supply a proposal.
        row = self.store.db.read(
            lambda c: c.execute(
                """
            SELECT t.id,a.content,a.provider,a.model FROM conversation_turns t
            JOIN conversation_messages u ON t.user_message_id=u.id
            JOIN conversation_messages a ON t.id=a.turn_id AND a.role='assistant'
            JOIN conversations v ON v.id=t.conversation_id
            WHERE v.owner_id=? AND v.id=? AND u.content=? AND t.state='COMPLETED'
            AND a.disposition='complete' AND (? IS NULL OR t.id=?)
            ORDER BY a.sequence DESC LIMIT 1""",
                (
                    owner,
                    str(plan.conversation_id),
                    plan.planning_prompt,
                    str(turn) if turn else None,
                    str(turn),
                ),
            ).fetchone()
        )
        if (
            not row
            or not row[2]
            or (plan.provider and row[2] != plan.provider)
            or (plan.model and row[3] != plan.model)
        ):
            raise conflict("No matching completed planning turn from the selected model.")
        try:
            order = Proposal.model_validate_json(row[1]).approved_order(
                [s.action for s in plan.steps]
            )
        except (ValueError, ValidationError):
            raise conflict(
                "Rejected unsafe or invalid model proposal. Original plan retained."
            ) from None
        plan.steps = build_steps(order)
        plan.planning_turn_id = UUID(row[0])
        plan.planning_prompt = None
        plan.reason = "Model suggestion validated. Review the plan before starting."
        return self.store.save(owner, plan, "suggestion", claim=True)

    def project(self, owner: str, plan: Workflow) -> Workflow:
        before = plan.model_dump_json()
        # Coding remains authoritative even after a restart, decision or rollback.
        step = plan.steps[-1]
        if step.action == "code" and step.reference:
            task = self.services.get_coding_task(owner, UUID(step.reference))
            verification = task.verification
            passed = verification is not None and verification.passed
            spent = task.telemetry.settled_micro_usd if task.telemetry else 0
            step.result = f"{task.agent_id}: {task.status}. Settled {spent} micro-USD."
            if task.patch_digest:
                step.result += f" Patch {task.patch_digest}."
            if task.status in ("applied", "rolled_back") and passed:
                step.status = plan.status = "completed"
            elif task.status in ("rejected", "cancelled"):
                step.status = plan.status = "cancelled"
            elif task.status == "interrupted":
                step.status = plan.status = "interrupted"
            elif task.status == "running":
                step.status = plan.status = "running"
            elif task.status in ("awaiting_execution_approval", "ready_for_review"):
                step.status = plan.status = "waiting"
            else:
                step.status = plan.status = "failed"
            plan.reason = step.result
        elif (
            plan.status in ("preview", "running", "waiting") and self.store.clock() >= plan.deadline
        ):
            terminate(plan, "interrupted", "Deadline expired. Prepare a new plan.")
        if before != plan.model_dump_json():
            try:
                return self.store.save(owner, plan, "projection")
            except PublicError as error:
                if error.code != "WORKFLOW_CONFLICT":
                    raise
                return self.store.get(owner, plan.id)
        return plan

    def check(self, principal: Principal, plan: Workflow) -> None:
        if not self.auth.active(principal):
            raise unauthorized()
        if self.store.clock() >= plan.deadline:
            raise conflict("Workflow deadline expired.")

    def diagnostic(self, owner: str, action: Action) -> str:
        if action == "health":
            status = self.services.status()
            return (
                "Runtime responding. Emergency Stop: "
                f"{'active' if status.stop_active else 'clear'}. "
                f"Queued: {status.queued_tasks}. "
                f"Available: ${status.available_micro_usd / 1_000_000:.6f}."
            )
        rows = self.store.db.read(
            lambda c: c.execute(
                "SELECT id,status FROM tasks WHERE owner_id=? AND status NOT IN "
                "('SUCCEEDED','FAILED','CANCELLED') ORDER BY updated_at DESC LIMIT 20",
                (owner,),
            ).fetchall()
        )
        return "; ".join(f"{key}: {state}" for key, state in rows) or "No pending tasks."

    def retrieve(self, plan: Workflow, owner: str, cancel: Event) -> str:
        subpath = None
        if plan.workspace_id:
            spaces = self.services.list_coding_agents().workspaces
            subpath = next((s.name for s in spaces if s.workspace_id == plan.workspace_id), None)
            if subpath is None:
                raise conflict("Workspace unavailable. Re-select an authorized project.")
        query = RetrievalQuery(
            text=" ".join(plan.objective.split()),
            subject=plan.id,
            owner=owner,
            source_kinds=("workspace_text",),
            subpath=subpath,
        )
        bundle = self.services.inspect_workspace(query, cancel)
        if bundle.status != "matched" or not bundle.excerpts:
            raise conflict("No verified workspace matches. Narrow the request.")
        return "\n".join(
            f"{e.source.origin} lines {e.location.start_line}–{e.location.end_line} "
            f"[{e.source.content_sha256[:12]}]"
            for e in bundle.excerpts
        )

    async def advance(self, principal: Principal, identifier: UUID) -> Workflow:
        owner = principal.owner_id
        plan = self.store.get(owner, identifier)
        if plan.status != "preview":
            return self.project(owner, plan)
        self.check(principal, plan)
        plan.status = "running"
        self.store.save(owner, plan, "start", claim=True)
        cancel = self.cancels[identifier] = Event()
        try:
            for step in plan.steps:
                self.check(principal, plan)
                if cancel.is_set():
                    return self.store.get(owner, identifier)
                if step.action not in ("health", "tasks", "retrieve"):
                    step.status = plan.status = "waiting"
                    plan.reason = step.permission
                    return self.store.save(owner, plan, "waiting", claim=True)
                step.status = "running"
                self.store.save(owner, plan, "attempt", claim=True)
                async with asyncio.timeout(
                    min(15, (plan.deadline - self.store.clock()).total_seconds())
                ):
                    if step.action == "retrieve":
                        step.result = await run_in_threadpool(self.retrieve, plan, owner, cancel)
                    else:
                        step.result = await run_in_threadpool(self.diagnostic, owner, step.action)
                if cancel.is_set():
                    return self.store.get(owner, identifier)
                step.status = "completed"
                self.store.save(owner, plan, "step")
            plan.status = "completed"
            return self.store.save(owner, plan, "complete")
        except (Exception, asyncio.CancelledError) as exc:
            cancel.set()
            current = self.store.get(owner, identifier)
            if current.status == "running":
                reason = (
                    exc.message
                    if isinstance(exc, PublicError)
                    else "Inspection failed or timed out."
                )
                terminate(current, "failed", reason)
                self.store.save(owner, current, "failed")
            if isinstance(exc, asyncio.CancelledError):
                raise
            return current
        finally:
            self.cancels.pop(identifier, None)

    async def cancel(self, principal: Principal, identifier: UUID) -> Workflow:
        owner = principal.owner_id
        plan = self.store.get(owner, identifier)
        if plan.status not in ("preview", "waiting", "running", "clarify"):
            return self.project(owner, plan)
        step = plan.pending()
        if step and step.action == "code" and step.reference:
            await self.services.cancel_coding_task(owner, UUID(step.reference))
            return self.project(owner, plan)
        if step and step.status == "running" and step.action in ("research", "synthesize"):
            raise conflict("Use research stop for an active turn.")
        terminate(plan, "cancelled", "Cancelled by owner.")
        self.store.save(owner, plan, "cancelled")
        if event := self.cancels.get(identifier):
            event.set()
        return plan

    def claim(
        self, principal: Principal, identifier: UUID, action: Action, chat: UUID | None = None
    ) -> tuple[Workflow, Step]:
        owner = principal.owner_id
        plan = self.store.get(owner, identifier)
        self.check(principal, plan)
        step = plan.pending()
        if (
            not step
            or plan.status != "waiting"
            or step.status != "waiting"
            or step.action != action
            or (chat and chat != plan.conversation_id)
        ):
            raise conflict("Complete prerequisites in this conversation first.")
        plan.status = step.status = "running"
        self.store.save(owner, plan, "handoff", claim=True)
        return plan, step

    def finish(self, owner: str, plan: Workflow, step: Step, ok: bool) -> None:
        if not ok:
            terminate(plan, "failed", "Specialist did not return verified evidence.")
        else:
            step.status = "completed"
            following = plan.pending()
            if following:
                plan.status = following.status = "waiting"
                plan.reason = following.permission
            else:
                plan.status = "completed"
                plan.reason = "All requested evidence verified."
        self.store.save(owner, plan, "result")
