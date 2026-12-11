"""Dedicated LIVE-01–03 fixture selector and evidence contract for P1-08."""

from dataclasses import dataclass, field, replace
from re import fullmatch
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
from ai_assistant.llm.privacy import contains_credential, content_digest, continuation_arguments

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
    usage: Meter | None
    charge_micro_usd: int
    settlement: Literal["SETTLED", "UNCERTAIN", "RELEASED"] = "SETTLED"
    held_micro_usd: int = 0

    def __post_init__(self) -> None:
        if (
            type(self.charge_micro_usd) is not int
            or self.charge_micro_usd < 0
            or type(self.held_micro_usd) is not int
            or self.held_micro_usd < 0
            or self.settlement not in {"SETTLED", "UNCERTAIN", "RELEASED"}
            or (self.settlement == "SETTLED" and (self.usage is None or self.held_micro_usd != 0))
            or (self.settlement == "UNCERTAIN" and self.held_micro_usd <= 0)
            or (
                self.settlement == "RELEASED"
                and (self.charge_micro_usd != 0 or self.held_micro_usd != 0)
            )
            or (
                self.request_id is not None
                and (
                    not fullmatch(r"[A-Za-z0-9_.:-]{1,128}", self.request_id)
                    or contains_credential(self.request_id)
                )
            )
        ):
            raise GatewayError("HARNESS_EVIDENCE_INVALID")


@dataclass(frozen=True)
class CaseEvidence:
    provider: Cloud
    case: LiveCase
    status: Literal["PASS", "FAIL", "NOT RUN", "BLOCKED"]
    reason: str | None = field(default=None, repr=False)
    mocked_workflow_verified: bool = False
    mocked_attempts: tuple[AttemptEvidence, ...] = ()
    live_attempts: tuple[AttemptEvidence, ...] = ()
    destination: Destination | None = None
    run_id: UUID | None = None
    authorization_ref: UUID | None = None

    def __post_init__(self) -> None:
        if (
            self.provider not in {"openai", "gemini"}
            or self.case not in CASES
            or self.status not in {"PASS", "FAIL", "NOT RUN", "BLOCKED"}
            or (
                self.reason is not None
                and (
                    len(self.reason) > 512
                    or contains_credential(self.reason)
                    or any(ord(char) < 32 for char in self.reason)
                )
            )
        ):
            raise GatewayError("HARNESS_REPORT_INVALID")
        if self.status in {"NOT RUN", "BLOCKED", "FAIL"} and (
            self.reason is None or not self.reason.strip()
        ):
            raise GatewayError("HARNESS_REPORT_REASON_REQUIRED")
        if self.status in {"NOT RUN", "BLOCKED"} and self.live_attempts:
            raise GatewayError("HARNESS_REPORT_INVALID")
        if self.status == "PASS" and (
            not self.live_attempts
            or self.mocked_workflow_verified
            or self.mocked_attempts
            or any(attempt.settlement != "SETTLED" for attempt in self.live_attempts)
        ):
            raise GatewayError("HARNESS_LIVE_EVIDENCE_REQUIRED")
        if self.live_attempts and (
            self.destination is None
            or self.destination.provider != self.provider
            or self.run_id is None
            or self.authorization_ref is None
        ):
            raise GatewayError("HARNESS_LIVE_SCOPE_REQUIRED")


def result_matrix(results: tuple[CaseEvidence, ...]) -> tuple[CaseEvidence, ...]:
    """Require exactly one explicit outcome for every provider/test combination."""
    expected = {(provider, case) for provider in ("openai", "gemini") for case in CASES}
    if (
        len(results) != len(expected)
        or {(item.provider, item.case) for item in results} != expected
    ):
        raise GatewayError("HARNESS_MATRIX_INCOMPLETE")
    return tuple(sorted(results, key=lambda item: (item.provider, item.case)))


def pending_matrix() -> tuple[CaseEvidence, ...]:
    providers: tuple[Cloud, ...] = ("openai", "gemini")
    return tuple(
        CaseEvidence(
            provider,
            case,
            "NOT RUN",
            "Separate owner-authorized live run and qualified destination profile not supplied.",
        )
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
        *,
        expected_version: int | None = None,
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
                candidate,
                destination,
                grants,
                pricing,
                permit,
                handler,
                expected_version=expected_version,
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
