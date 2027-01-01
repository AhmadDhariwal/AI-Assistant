"""The three workflow steps with a specialist. The laptop's routes and the phone both use them.

The laptop gives no ``active``: its sign-in is checked by the HTTP layer and the coordinator.
"""

import asyncio
from collections.abc import Callable
from uuid import UUID

from ai_assistant.api.auth import Principal
from ai_assistant.api.coordinator import Coordinator
from ai_assistant.api.schemas import (
    CodingTaskCreateRequest,
    CodingTaskDetail,
    LiveChatProfileView,
    LocalChatProfileView,
    ResearchExecuteRequest,
    ResearchSynthesisExecuteRequest,
    ResearchSynthesisResponse,
    ResearchTurnResponse,
)
from ai_assistant.api.services import Services, always
from ai_assistant.api.workflow_store import conflict

type Active = Callable[[], bool]


class LinkedActions:
    def __init__(self, services: Services, coordinator: Coordinator) -> None:
        self._services, self._coordinator = services, coordinator

    def propose(
        self,
        principal: Principal,
        workflow: UUID,
        body: CodingTaskCreateRequest,
        *,
        key: str | None,
        active: Active | None = None,
    ) -> CodingTaskDetail:
        owner, services, coordinator = principal.owner_id, self._services, self._coordinator
        # A repeat must return before it claims the workflow step a second time.
        with services.coding_request(owner, body, key, workflow) as earlier:
            if earlier is not None:
                coordinator.relink_proposal(owner, workflow, earlier)
                return earlier
            plan, step = coordinator.claim(principal, workflow, "code", active=active)
            try:
                if plan.workspace_id and plan.workspace_id != body.workspace_id:
                    raise conflict("Workspace changed. Preview again.")
                if body.verification_profile == "none":
                    raise conflict("Select an independent test profile.")
                if body.requested_spend_cap_micro_usd > step.limits.max_cost_micro_usd > 0:
                    raise conflict("The spending cap exceeds the reviewed plan.")
                coordinator.require_current(owner, plan, step)
                task = services.create_coding_task(
                    owner, body, key=key, workflow_id=workflow, still=active or always
                )
            except Exception as error:
                coordinator.abandon(owner, plan, step, error)
                raise
            coordinator.link_proposal(owner, plan, step, task)
            return task

    async def research(
        self,
        principal: Principal,
        workflow: UUID,
        chat: UUID,
        body: ResearchExecuteRequest,
        *,
        session: str,
        active: Active | None = None,
    ) -> ResearchTurnResponse:
        owner, services, coordinator = principal.owner_id, self._services, self._coordinator
        plan, step = coordinator.claim(principal, workflow, "research", chat, active=active)
        try:
            result = await services.execute_public_research(
                owner, chat, body, session=session, still=active
            )
        except (Exception, asyncio.CancelledError) as error:
            coordinator.abandon(owner, plan, step, error)
            raise
        if result.evidence_id:
            step.evidence, step.evidence_expires_at = coordinator.evidence_refs(
                owner, plan, result.evidence_id
            )
        step.reference = str(result.evidence_id or result.turn_id)
        step.result = f"{len(result.citations)} citations. Credits: {result.credits_consumed}."
        coordinator.finish(
            owner,
            plan,
            step,
            result.status == "answered"
            and bool(result.citations)
            and result.evidence_id is not None,
        )
        return result

    async def synthesize(
        self,
        principal: Principal,
        workflow: UUID,
        chat: UUID,
        body: ResearchSynthesisExecuteRequest,
        *,
        session: str,
        active: Active | None = None,
    ) -> ResearchSynthesisResponse:
        owner, services, coordinator = principal.owner_id, self._services, self._coordinator
        plan, step = coordinator.claim(principal, workflow, "synthesize", chat, active=active)
        try:
            # Only evidence collected by this step's own prerequisites is accepted.
            if step.reference != str(body.evidence_id) and [str(body.evidence_id)] != [
                s.reference for s in coordinator.sources(plan, step)
            ]:
                raise conflict("Evidence changed. Preview again.")
            coordinator.require_current(owner, plan, step)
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
                owner, chat, body, session=session, still=active or always
            )
        except (Exception, asyncio.CancelledError) as error:
            coordinator.abandon(owner, plan, step, error)
            raise
        step.reference = str(result.turn_id)
        step.result = f"{result.provider}: {len(result.citations)} verified citations."
        # Text derived from flagged sources stays in chat and is not passed to a specialist.
        step.output = "" if result.injection_signals_observed else result.text[:800]
        step.settled_micro_usd, _ = services.turn_cost(result.turn_id)
        coordinator.finish(
            owner, plan, step, result.status == "answered" and bool(result.citations)
        )
        return result
