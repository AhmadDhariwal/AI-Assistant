"""Workflow API. Specialist creation and execution stay inside existing handlers."""

import asyncio
from typing import Annotated, cast
from uuid import UUID

from fastapi import Depends, FastAPI, Request
from pydantic import Field

from ai_assistant.api.auth import Principal
from ai_assistant.api.coordinator import (
    Coordinator,
    Handoff,
    PlanningConfirm,
    PlanningRequest,
)
from ai_assistant.api.plan_contract import EditPlan
from ai_assistant.api.planning import RequestPlan, Workflow
from ai_assistant.api.recommendations import Recommendation
from ai_assistant.api.schemas import (
    Body,
    ChatConsentReview,
    CodingTaskCreateRequest,
    CodingTaskDetail,
    Empty,
    LiveChatProfileView,
    LocalChatProfileView,
    ResearchExecuteRequest,
    ResearchSynthesisExecuteRequest,
    ResearchSynthesisResponse,
    ResearchTurnResponse,
)
from ai_assistant.api.workflow_store import conflict


def principal(request: Request) -> Principal:
    return cast(Principal, request.state.principal)


Owner = Annotated[Principal, Depends(principal)]


class Start(Body):
    """Starting binds to the exact revision that the owner reviewed."""

    revision: int = Field(ge=0)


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

    @app.post(root + "/{identifier}/planning/review")
    def review_planning(owner: Owner, identifier: UUID, body: PlanningRequest) -> ChatConsentReview:
        return coordinator.review_planning(owner.owner_id, identifier, body)

    @app.post(root + "/{identifier}/planning")
    async def run_planning(owner: Owner, identifier: UUID, body: PlanningConfirm) -> Workflow:
        return await coordinator.run_planning(owner, identifier, body)

    @app.post(root + "/{identifier}/edit")
    def edit(owner: Owner, identifier: UUID, body: EditPlan) -> Workflow:
        return coordinator.edit(owner.owner_id, identifier, body)

    @app.get(root + "/{identifier}/recommendations")
    def recommendations(owner: Owner, identifier: UUID) -> list[Recommendation]:
        return coordinator.recommendations(owner.owner_id, identifier)

    @app.get(root + "/{identifier}/handoff")
    def handoff(owner: Owner, identifier: UUID) -> Handoff:
        return coordinator.handoff(owner.owner_id, identifier)

    @app.post(root + "/{identifier}/evidence/refresh")
    async def refresh_evidence(owner: Owner, identifier: UUID, body: Empty) -> Workflow:
        return await coordinator.refresh_evidence(owner, identifier)

    @app.post(root + "/{identifier}/advance")
    async def advance(owner: Owner, identifier: UUID, body: Start) -> Workflow:
        return await coordinator.advance(owner, identifier, body.revision)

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
            if body.requested_spend_cap_micro_usd > step.limits.max_cost_micro_usd > 0:
                raise conflict("The spending cap exceeds the reviewed plan.")
            coordinator.require_current(owner.owner_id, plan, step)
            task = services.create_coding_task(owner.owner_id, body)
        except Exception as error:
            coordinator.abandon(owner.owner_id, plan, step, error)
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
        except (Exception, asyncio.CancelledError) as error:
            coordinator.abandon(owner.owner_id, plan, step, error)
            raise
        if result.evidence_id:
            step.evidence, step.evidence_expires_at = coordinator.evidence_refs(
                owner.owner_id, plan, result.evidence_id
            )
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
            # Only evidence collected by this step's own prerequisites is accepted.
            if step.reference != str(body.evidence_id) and [str(body.evidence_id)] != [
                s.reference for s in coordinator.sources(plan, step)
            ]:
                raise conflict("Evidence changed. Preview again.")
            coordinator.require_current(owner.owner_id, plan, step)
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
        except (Exception, asyncio.CancelledError) as error:
            coordinator.abandon(owner.owner_id, plan, step, error)
            raise
        step.reference = str(result.turn_id)
        step.result = f"{result.provider}: {len(result.citations)} verified citations."
        # Text derived from flagged sources stays in chat and is not passed to a specialist.
        step.output = "" if result.injection_signals_observed else result.text[:800]
        step.settled_micro_usd, _ = services.turn_cost(result.turn_id)
        coordinator.finish(
            owner.owner_id, plan, step, result.status == "answered" and bool(result.citations)
        )
        return result
