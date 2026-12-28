"""Workflow API. Specialist creation and execution stay inside existing handlers."""

from collections.abc import Callable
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
from ai_assistant.api.linked_actions import LinkedActions
from ai_assistant.api.plan_contract import EditPlan
from ai_assistant.api.planning import RequestPlan, Workflow
from ai_assistant.api.recommendations import Recommendation
from ai_assistant.api.schemas import (
    Body,
    ChatConsentReview,
    CodingTaskCreateRequest,
    CodingTaskDetail,
    Empty,
    ResearchExecuteRequest,
    ResearchSynthesisExecuteRequest,
    ResearchSynthesisResponse,
    ResearchTurnResponse,
)


def principal(request: Request) -> Principal:
    return cast(Principal, request.state.principal)


Owner = Annotated[Principal, Depends(principal)]


class Start(Body):
    """Starting binds to the exact revision that the owner reviewed."""

    revision: int = Field(ge=0)


def install_workflows(
    app: FastAPI,
    coordinator: Coordinator,
    linked: LinkedActions,
    key: Callable[[Request], str | None],
) -> None:
    """`key` reads the optional idempotency key of a request."""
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
        session = coordinator.auth.session_key(owner)
        return await coordinator.run_planning(owner, identifier, body, session=session)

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
        owner: Owner,
        body: CodingTaskCreateRequest,
        request: Request,
        workflow_id: UUID | None = None,
    ) -> CodingTaskDetail:
        name = key(request)
        if not workflow_id:
            return services.create_coding_task(owner.owner_id, body, key=name)
        return linked.propose(owner, workflow_id, body, key=name)

    @app.post("/api/v1/conversations/{conversation_id}/research")
    async def execute_research(
        owner: Owner,
        conversation_id: UUID,
        body: ResearchExecuteRequest,
        workflow_id: UUID | None = None,
    ) -> ResearchTurnResponse:
        session = coordinator.auth.session_key(owner)
        if not workflow_id:
            return await services.execute_public_research(
                owner.owner_id, conversation_id, body, session=session
            )
        return await linked.research(owner, workflow_id, conversation_id, body, session=session)

    @app.post("/api/v1/conversations/{conversation_id}/research/synthesize")
    async def research_synthesize(
        owner: Owner,
        conversation_id: UUID,
        body: ResearchSynthesisExecuteRequest,
        workflow_id: UUID | None = None,
    ) -> ResearchSynthesisResponse:
        session = coordinator.auth.session_key(owner)
        if not workflow_id:
            return await services.execute_research_synthesis(
                owner.owner_id, conversation_id, body, session=session
            )
        return await linked.synthesize(owner, workflow_id, conversation_id, body, session=session)
