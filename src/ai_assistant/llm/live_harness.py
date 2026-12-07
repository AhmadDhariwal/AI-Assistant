"""Dedicated LIVE-01–03 fixture selector and evidence contract for P1-08."""

from dataclasses import dataclass, replace
from typing import Literal
from uuid import UUID

from pydantic import Field

from ai_assistant.llm.adapters import MockHandler
from ai_assistant.llm.contracts import (
    Classification,
    Content,
    Contract,
    Destination,
    GatewayError,
    Grant,
    LiveCase,
    Message,
    Meter,
    ModelReply,
    ModelRequest,
    Shape,
    ToolResult,
)
from ai_assistant.llm.gateway import ModelGateway, RunAuthorization
from ai_assistant.llm.pricing import Pricing
from ai_assistant.llm.privacy import content_digest, continuation_arguments

type Cloud = Literal["openai", "gemini"]
CASES: tuple[LiveCase, ...] = ("LIVE-01", "LIVE-02", "LIVE-03")


class Plan(Contract):
    steps: list[str] = Field(min_length=1, max_length=4)


class FixtureLookup(Contract):
    key: Literal["sample"]


@dataclass(frozen=True)
class AttemptEvidence:
    attempt_id: UUID
    request_id: str | None
    usage: Meter
    charge_micro_usd: int
    settlement: Literal["SETTLED"] = "SETTLED"


@dataclass(frozen=True)
class CaseEvidence:
    provider: Cloud
    case: LiveCase
    status: Literal["PASS", "FAIL", "NOT RUN", "BLOCKED"]
    reason: str | None = None
    mocked_workflow_verified: bool = False
    mocked_attempts: tuple[AttemptEvidence, ...] = ()


def pending_matrix() -> tuple[CaseEvidence, ...]:
    providers: tuple[Cloud, ...] = ("openai", "gemini")
    return tuple(
        CaseEvidence(provider, case, "NOT RUN", "Requires P1-07 and separate P1-08 authorization.")
        for provider in providers
        for case in CASES
    )


class LiveHarness:
    """Supply a reviewed profile and explicit fixture permit to exercise the workflow offline."""

    def __init__(self, gateway: ModelGateway) -> None:
        self._gateway = gateway

    async def verify_mock(
        self,
        case: LiveCase,
        permit: RunAuthorization,
        pricing: Pricing,
        handler: MockHandler,
    ) -> CaseEvidence:
        profile = permit.profile
        destination = Destination(provider=profile.provider, model=profile.model)
        if case not in permit.cases or not permit.opt_in:
            raise GatewayError("RUN_NOT_AUTHORIZED")
        self._gateway.register_run(permit, pricing)
        fixture_text = {
            "LIVE-01": "Plan two steps to alphabetize sample colors. Call the plan output.",
            "LIVE-02": "Call fixture_lookup with key sample, then summarize the synthetic result.",
            "LIVE-03": "Give a brief reply about a synthetic blue square.",
        }[case]
        content = _fixture(fixture_text, case)
        request = ModelRequest(
            owner=permit.owner,
            subject=permit.subject,
            purpose=case,
            messages=(Message(role="user", content=content),),
            output=Shape("report_plan", Plan) if case == "LIVE-01" else None,
            tools=(Shape("fixture_lookup", FixtureLookup),) if case == "LIVE-02" else (),
        )

        async def send(candidate: ModelRequest, *items: Content) -> ModelReply:
            grants = tuple(
                Grant(
                    destination=destination,
                    owner=permit.owner,
                    subject=permit.subject,
                    purpose=case,
                    scope=item.scope,
                    classes=item.classes,
                    digest=content_digest(item),
                    expires_at=permit.deadline,
                    review_ref=permit.approval_ref,
                )
                for item in (content, *items)
            )
            return await self._gateway.paid_fixture(
                candidate, destination, grants, pricing, permit, handler
            )

        replies = [await send(request)]
        first = replies[0]
        if case == "LIVE-01" and first.structured is None:
            raise GatewayError("HARNESS_OUTPUT_INVALID")
        if case == "LIVE-02":
            if (
                len(first.proposals) != 1
                or first.proposals[0].name != "fixture_lookup"
                or first.proposals[0].arguments != {"key": "sample"}
            ):
                raise GatewayError("HARNESS_PROPOSAL_INVALID")
            result = ToolResult(
                proposal=first.proposals[0],
                content=_fixture("Synthetic result: blue square.", "fixture-lookup-result"),
            )
            continuation = await send(
                replace(request, continuation=result),
                result.content,
                continuation_arguments(result),
            )
            if not continuation.text.strip() or continuation.proposals:
                raise GatewayError("HARNESS_CONTINUATION_INVALID")
            replies.append(continuation)
        if case == "LIVE-03" and not first.text.strip():
            raise GatewayError("HARNESS_OUTPUT_INVALID")
        settlements = tuple(self._settlement(reply) for reply in replies)
        return CaseEvidence(
            profile.provider,
            case,
            "NOT RUN",
            "Mocked transport only.",
            mocked_workflow_verified=True,
            mocked_attempts=settlements,
        )

    def _settlement(self, reply: ModelReply) -> AttemptEvidence:
        attempt = reply.attempt_id
        if attempt is None:
            raise GatewayError("HARNESS_SETTLEMENT_MISSING")
        row = self._gateway.ledger.read(lambda records: records.reservation(attempt))
        usage = self._gateway.ledger.read(lambda records: records.usage(attempt))
        if row is None or row.status != "SETTLED" or usage is None:
            raise GatewayError("HARNESS_SETTLEMENT_MISSING")
        return AttemptEvidence(attempt, reply.request_id, reply.usage, usage.charge)


def _fixture(text: str, scope: str) -> Content:
    return Content(text=text, scope=scope, classes=frozenset({Classification.SYNTHETIC_TEST}))
