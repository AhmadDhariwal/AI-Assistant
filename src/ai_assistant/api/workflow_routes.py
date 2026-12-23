"""Workflow API. Specialist creation and execution stay inside existing handlers."""

import asyncio
from typing import Annotated, cast
from uuid import UUID

from fastapi import Depends, FastAPI, Request

from ai_assistant.api.auth import Principal
from ai_assistant.api.coordinator import Coordinator
from ai_assistant.api.planning import RequestPlan, Workflow
from ai_assistant.api.schemas import (
    Body,
    CodingTaskCreateRequest,
    CodingTaskDetail,
    Empty,
    LiveChatProfileView,
    LocalChatProfileView,
    ResearchExecuteRequest,
    ResearchSynthesisExecuteRequest,
    ResearchSynthesisResponse,
    ResearchTurnResponse,
    WireUUID,
)
from ai_assistant.api.workflow_store import conflict


def principal(request: Request) -> Principal:
    return cast(Principal, request.state.principal)


Owner = Annotated[Principal, Depends(principal)]


class Suggestion(Body):
    turn_id: WireUUID | None = None


def install_workflows(app: FastAPI, coordinator: Coordinator) -> None:
    store = coordinator.store
    services = coordinator.services
    root = "/api/v1/workflows"

    @app.post(root)
    def preview(owner: Owner, body: RequestPlan) -> Workflow:
        return coordinator.preview(owner.owner_id, body)

    @app.get(root)
    def history(owner: Owner, conversation_id: UUID | None = None) -> list[Workflow]:
        return [
            coordinator.project(owner.owner_id, p)
            for p in store.history(owner.owner_id, conversation_id)
        ]

    @app.get(root + "/{identifier}")
    def detail(owner: Owner, identifier: UUID) -> Workflow:
        return coordinator.project(owner.owner_id, store.get(owner.owner_id, identifier))

    @app.post(root + "/{identifier}/suggestion")
    def suggestion(owner: Owner, identifier: UUID, body: Suggestion) -> Workflow:
        return coordinator.suggestion(owner.owner_id, identifier, body.turn_id)

    @app.post(root + "/{identifier}/advance")
    async def advance(owner: Owner, identifier: UUID, body: Empty) -> Workflow:
        return await coordinator.advance(owner, identifier)

    @app.post(root + "/{identifier}/cancel")
    async def cancel(owner: Owner, identifier: UUID, body: Empty) -> Workflow:
        return await coordinator.cancel(owner, identifier)

    @app.post("/api/v1/coding/tasks", status_code=201)
    def coding_create_task(
        owner: Owner, body: CodingTaskCreateRequest, workflow_id: UUID | None = None
    ) -> CodingTaskDetail:
        if not workflow_id:
            return services.create_coding_task(owner.owner_id, body)
        plan, step = coordinator.claim(owner, workflow_id, "code")
        try:
            if plan.workspace_id and plan.workspace_id != body.workspace_id:
                raise conflict("Workspace changed. Preview again.")
            if body.verification_profile == "none":
                raise conflict("Select an independent test profile.")
            task = services.create_coding_task(owner.owner_id, body)
        except Exception:
            coordinator.finish(owner.owner_id, plan, step, False)
            raise
        plan.workspace_id = task.workspace_id
        step.reference = task.task_id
        step.status = plan.status = "waiting"
        plan.reason = "Review the coding proposal and separate execution approval."
        store.save(owner.owner_id, plan, "proposal")
        return task

    @app.post("/api/v1/conversations/{conversation_id}/research")
    async def execute_research(
        owner: Owner,
        conversation_id: UUID,
        body: ResearchExecuteRequest,
        workflow_id: UUID | None = None,
    ) -> ResearchTurnResponse:
        if not workflow_id:
            return await services.execute_public_research(owner.owner_id, conversation_id, body)
        plan, step = coordinator.claim(owner, workflow_id, "research", conversation_id)
        try:
            result = await services.execute_public_research(owner.owner_id, conversation_id, body)
        except (Exception, asyncio.CancelledError):
            coordinator.finish(owner.owner_id, plan, step, False)
            raise
        step.reference = str(result.evidence_id or result.turn_id)
        step.result = f"{len(result.citations)} citations. Credits: {result.credits_consumed}."
        coordinator.finish(
            owner.owner_id,
            plan,
            step,
            result.status == "answered"
            and bool(result.citations)
            and result.evidence_id is not None,
        )
        return result

    @app.post("/api/v1/conversations/{conversation_id}/research/synthesize")
    async def research_synthesize(
        owner: Owner,
        conversation_id: UUID,
        body: ResearchSynthesisExecuteRequest,
        workflow_id: UUID | None = None,
    ) -> ResearchSynthesisResponse:
        if not workflow_id:
            return await services.execute_research_synthesis(owner.owner_id, conversation_id, body)
        plan, step = coordinator.claim(owner, workflow_id, "synthesize", conversation_id)
        try:
            if not any(
                s.action == "research" and s.reference == str(body.evidence_id) for s in plan.steps
            ):
                raise conflict("Evidence changed. Preview again.")
            status = services.status()
            profiles: list[LocalChatProfileView | LiveChatProfileView] = [
                *status.local_chat_profiles,
                *status.live_chat_profiles,
            ]
            destination: tuple[str, str] | None = next(
                ((p.provider, p.model) for p in profiles if p.profile_key == body.provider_profile),
                None,
            )
            if body.provider_profile == "mock":
                destination = ("mock", "fixture")
            if (
                not destination
                or (plan.provider and plan.provider != destination[0])
                or (plan.model and plan.model != destination[1])
            ):
                raise conflict("Destination changed. Review the selected model again.")
            result = await services.execute_research_synthesis(
                owner.owner_id, conversation_id, body
            )
        except (Exception, asyncio.CancelledError):
            coordinator.finish(owner.owner_id, plan, step, False)
            raise
        step.reference = str(result.turn_id)
        step.result = f"{result.provider}: {len(result.citations)} verified citations."
        coordinator.finish(
            owner.owner_id, plan, step, result.status == "answered" and bool(result.citations)
        )
        return result
