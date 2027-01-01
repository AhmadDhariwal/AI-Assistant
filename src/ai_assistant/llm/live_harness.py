"""Dedicated LIVE-01–03 fixture selector, live runner, and evidence contract for P1-08."""

import argparse
import asyncio
import json
import sys
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from re import fullmatch
from typing import Literal
from uuid import UUID, uuid4

import httpx
from pydantic import Field

from ai_assistant.config import (
    CloudTestProfile,
    Settings,
    is_ci_environment,
    load_live_qualification_settings,
)
from ai_assistant.domain.conversations import ConversationManager
from ai_assistant.domain.lifecycle import LifecycleError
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
from ai_assistant.llm.profiles import (
    PROFILE_REVISIONS,
    ReviewedLiveProfile,
    get_reviewed_profile,
)
from ai_assistant.storage.conversations import ConversationRepository
from ai_assistant.storage.database import Database, open_durable_live_ledger
from ai_assistant.storage.records import Conversation, TurnIntake

type Cloud = Literal["openai", "gemini", "deepseek"]
CASES: tuple[LiveCase, ...] = ("LIVE-01", "LIVE-02", "LIVE-03")


def _valid_sanitized_text(text: str | None) -> bool:
    if text is None:
        return True
    return (
        len(text) <= 512
        and not contains_credential(text)
        and not any(ord(char) < 32 for char in text)
    )


def _sanitize_summary(text: str) -> str:
    cleaned = " ".join(text.split())[:240]
    if not cleaned or contains_credential(cleaned):
        return "<redacted-or-empty>"
    return cleaned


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
    response_summary: str | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if (
            self.provider not in {"openai", "gemini", "deepseek"}
            or self.case not in CASES
            or self.status not in {"PASS", "FAIL", "NOT RUN", "BLOCKED"}
            or not _valid_sanitized_text(self.reason)
            or not _valid_sanitized_text(self.response_summary)
        ):
            raise GatewayError("HARNESS_REPORT_INVALID")
        if self.status in {"NOT RUN", "BLOCKED", "FAIL"} and (
            self.reason is None or not self.reason.strip()
        ):
            raise GatewayError("HARNESS_REPORT_REASON_REQUIRED")
        if self.status in {"NOT RUN", "BLOCKED"} and (
            self.live_attempts or self.response_summary is not None
        ):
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
    """Supply a reviewed profile and explicit authorization to run mocked or live cases."""

    def __init__(self, gateway: ModelGateway) -> None:
        self._gateway = gateway

    @staticmethod
    def _case_request(
        case: LiveCase, permit: RunAuthorization, destination: Destination
    ) -> tuple[Content, ModelRequest]:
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
        return content, request

    @staticmethod
    def _grants(
        case: LiveCase,
        permit: RunAuthorization,
        destination: Destination,
        content: Content,
        *items: Content,
    ) -> tuple[Grant, ...]:
        return tuple(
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

    @staticmethod
    def _validate_first(case: LiveCase, first: ModelReply) -> None:
        if case == "LIVE-01" and first.structured is None:
            raise GatewayError("HARNESS_OUTPUT_INVALID")
        if case == "LIVE-02" and (
            len(first.proposals) != 1
            or first.proposals[0].name != "fixture_lookup"
            or first.proposals[0].arguments != {"key": "sample"}
        ):
            raise GatewayError("HARNESS_PROPOSAL_INVALID")
        if case == "LIVE-03" and not first.text.strip():
            raise GatewayError("HARNESS_OUTPUT_INVALID")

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
        content, request = self._case_request(case, permit, destination)

        async def send(candidate: ModelRequest, *items: Content) -> ModelReply:
            grants = self._grants(case, permit, destination, content, *items)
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
        self._validate_first(case, first)
        if case == "LIVE-02":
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
        settlements = tuple(self._settlement(reply) for reply in replies)
        return CaseEvidence(
            profile.provider,
            case,
            "NOT RUN",
            "Mocked transport only.",
            mocked_workflow_verified=True,
            mocked_attempts=settlements,
        )

    async def execute_live(
        self,
        case: LiveCase,
        permit: RunAuthorization,
        pricing: Pricing,
        settings: Settings,
        *,
        expected_version: int,
        inner_transport: httpx.AsyncBaseTransport | None = None,
    ) -> CaseEvidence:
        """Execute one explicitly authorized live case and inspect durable ledger outcomes."""
        if settings.ci or settings.app_env == "ci" or is_ci_environment():
            raise GatewayError("CI_LIVE_DISABLED")
        if case not in permit.cases or not permit.opt_in:
            raise GatewayError("RUN_NOT_AUTHORIZED")
        profile = permit.profile
        destination = Destination(provider=profile.provider, model=profile.model)
        self._gateway.register_run(permit, pricing)
        content, request = self._case_request(case, permit, destination)
        attempt_ids: list[UUID] = []

        async def send(candidate: ModelRequest, *items: Content) -> ModelReply:
            grants = self._grants(case, permit, destination, content, *items)
            return await self._gateway.paid_live(
                candidate,
                destination,
                grants,
                pricing,
                permit,
                settings,
                expected_version=expected_version,
                attempts=attempt_ids,
                inner_transport=inner_transport,
            )

        try:
            first = await send(request)
            self._validate_first(case, first)
            if case == "LIVE-02":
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
                raw_summary = (
                    f"tool={first.proposals[0].name}"
                    f"({json.dumps(first.proposals[0].arguments, sort_keys=True)})"
                    f" -> {continuation.text}"
                )
            elif case == "LIVE-01":
                raw_summary = json.dumps(first.structured, sort_keys=True, ensure_ascii=True)
            else:
                raw_summary = first.text
            recorded = tuple(self._attempt_evidence(attempt) for attempt in attempt_ids)
            expected_count = 2 if case == "LIVE-02" else 1
            if len(recorded) != expected_count or any(
                item.settlement != "SETTLED" for item in recorded
            ):
                raise GatewayError("HARNESS_SETTLEMENT_MISSING")
            return CaseEvidence(
                provider=profile.provider,
                case=case,
                status="PASS",
                live_attempts=recorded,
                destination=destination,
                run_id=permit.id,
                authorization_ref=permit.approval_ref,
                response_summary=_sanitize_summary(raw_summary),
            )
        except GatewayError as error:
            if not attempt_ids:
                raise
            recorded = tuple(self._attempt_evidence(attempt) for attempt in attempt_ids)
            return CaseEvidence(
                provider=profile.provider,
                case=case,
                status="FAIL",
                reason=f"Live case failed with code {error}.",
                live_attempts=recorded,
                destination=destination,
                run_id=permit.id,
                authorization_ref=permit.approval_ref,
            )

    def _attempt_evidence(self, attempt: UUID) -> AttemptEvidence:
        row = self._gateway.ledger.read(lambda records: records.reservation(attempt))
        if row is None:
            raise GatewayError("HARNESS_SETTLEMENT_MISSING")
        if row.status == "SETTLED":
            usage_row = self._gateway.ledger.read(lambda records: records.usage(attempt))
            if usage_row is None:
                raise GatewayError("HARNESS_SETTLEMENT_MISSING")
            meter = Meter(
                input_tokens=usage_row.input_tokens,
                output_tokens=usage_row.output_tokens,
                cached_input_tokens=usage_row.cached_input_tokens,
                reasoning_output_tokens=usage_row.reasoning_output_tokens,
            )
            return AttemptEvidence(
                attempt,
                row.provider_request_id,
                meter,
                usage_row.charge,
                settlement="SETTLED",
                held_micro_usd=0,
            )
        if row.status == "UNCERTAIN":
            holds = self._gateway.ledger.read(lambda records: records.holds(attempt))
            return AttemptEvidence(
                attempt,
                row.provider_request_id,
                None,
                0,
                settlement="UNCERTAIN",
                held_micro_usd=max(holds.values(), default=row.maximum),
            )
        if row.status == "RELEASED":
            return AttemptEvidence(
                attempt,
                row.provider_request_id,
                None,
                0,
                settlement="RELEASED",
                held_micro_usd=0,
            )
        raise GatewayError("HARNESS_SETTLEMENT_MISSING")

    def _settlement(self, reply: ModelReply) -> AttemptEvidence:
        attempt = reply.attempt_id
        if attempt is None:
            raise GatewayError("HARNESS_SETTLEMENT_MISSING")
        row = self._gateway.ledger.read(lambda records: records.reservation(attempt))
        usage = self._gateway.ledger.read(lambda records: records.usage(attempt))
        if row is None or row.status != "SETTLED" or usage is None:
            raise GatewayError("HARNESS_SETTLEMENT_MISSING")
        return AttemptEvidence(attempt, reply.request_id, reply.usage, usage.charge)


async def run_authorized_provider_qualification(
    database: Database,
    settings: Settings,
    profile: ReviewedLiveProfile,
    *,
    approval_ref: UUID,
    cases: tuple[LiveCase, ...] = CASES,
    owner: str = "owner",
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    inner_transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[CaseEvidence, ...]:
    """Run authorized LIVE-01..03 qualification for one reviewed profile against a durable DB."""
    if settings.ci or settings.app_env == "ci" or is_ci_environment():
        raise GatewayError("CI_LIVE_DISABLED")
    if database.path is None:
        raise GatewayError("IN_MEMORY_LEDGER_DENIED")
    active_profile = settings.cloud_test_profile
    if (
        not settings.enable_live_providers
        or active_profile is None
        or (active_profile.provider, active_profile.model)
        != (profile.destination.provider, profile.destination.model)
        or active_profile.spend_cap_micro_usd > profile.qualification_profile.spend_cap_micro_usd
        or any(
            getattr(active_profile, field) > getattr(profile.qualification_profile, field)
            for field in (
                "input_tokens",
                "output_tokens",
                "max_requests",
                "max_retries",
                "deadline_seconds",
            )
        )
    ):
        raise GatewayError("RUN_NOT_AUTHORIZED")
    if not cases or any(case not in CASES for case in cases):
        raise GatewayError("RUN_NOT_AUTHORIZED")

    gateway = ModelGateway(database, clock=clock)
    gateway.ledger.write(lambda records: records.ensure_rate(profile.pricing.revision))
    now = clock()
    conversations = ConversationManager(database)
    repo = ConversationRepository(database)
    chat = Conversation(
        id=uuid4(),
        owner_id=owner,
        title=f"Live qualification {profile.key}",
        created_at=now,
        updated_at=now,
    )
    repo.create(chat)
    turn = repo.queue_turn(
        TurnIntake(
            conversation_id=chat.id,
            owner_id=owner,
            request_key=f"qual-{uuid4().hex}",
            expected_revision=1,
            content=f"Authorized live qualification for {profile.key}",
            received_at=now,
        )
    )
    queued_chat = repo.get(owner, chat.id)
    conversations.claim_generation(owner, chat.id, turn.id, queued_chat.revision, now)
    expected_version = queued_chat.revision + 1
    permit = RunAuthorization(
        id=uuid4(),
        owner=owner,
        subject=turn.id,
        approval_ref=approval_ref,
        profile=active_profile,
        price_revision=profile.pricing.revision.id,
        cases=frozenset(cases),
        deadline=now + timedelta(seconds=active_profile.deadline_seconds),
        opt_in=True,
    )
    harness = LiveHarness(gateway)
    results: list[CaseEvidence] = []
    try:
        for case in cases:
            results.append(
                await harness.execute_live(
                    case,
                    permit,
                    profile.pricing,
                    settings,
                    expected_version=expected_version,
                    inner_transport=inner_transport,
                )
            )
            if results[-1].status != "PASS":
                break  # A failed/uncertain send ends this bounded run, never retry another case.
    finally:
        all_passed = len(results) == len(cases) and all(item.status == "PASS" for item in results)
        try:
            conversations.finish_generation(
                owner,
                chat.id,
                turn.id,
                expected_version,
                "COMPLETED" if all_passed else "FAILED",
                clock(),
                text=(
                    f"Qualification {profile.key}: {len(results)}/{len(cases)} passed."
                    if all_passed
                    else f"Qualification {profile.key}: incomplete."
                ),
            )
        except LifecycleError:
            pass
    return tuple(results)


def _profile_catalog_payload() -> list[dict[str, object]]:
    payload: list[dict[str, object]] = []
    for key, profile in (
        (key, revision) for key, revisions in PROFILE_REVISIONS.items() for revision in revisions
    ):
        q = profile.qualification_profile
        per_request_bound = profile.pricing.tariff.bound(q.input_tokens, q.output_tokens)
        payload.append(
            {
                "key": key,
                "provider": profile.destination.provider,
                "model": profile.destination.model,
                "endpoint": profile.destination.endpoint,
                "transport_api": profile.transport_api,
                "reasoning_effort": profile.reasoning_effort,
                "price_revision_id": str(profile.pricing.revision.id),
                "effective_from": profile.pricing.revision.effective_from.isoformat(),
                "effective_until": profile.pricing.revision.effective_until.isoformat(),
                "tariff": profile.pricing.tariff.model_dump(mode="json"),
                "qualification_profile": q.model_dump(mode="json"),
                "worst_case_per_request_micro_usd": per_request_bound,
                "worst_case_4_request_micro_usd": per_request_bound * q.max_requests,
            }
        )
    return payload


def _serialize_case_evidence(evidence: CaseEvidence) -> dict[str, object]:
    return {
        "provider": evidence.provider,
        "case": evidence.case,
        "status": evidence.status,
        "reason": evidence.reason,
        "destination": (
            evidence.destination.model_dump(mode="json") if evidence.destination else None
        ),
        "run_id": str(evidence.run_id) if evidence.run_id else None,
        "authorization_ref": str(evidence.authorization_ref)
        if evidence.authorization_ref
        else None,
        "response_summary": evidence.response_summary,
        "live_attempts": [
            {
                "attempt_id": str(item.attempt_id),
                "request_id": item.request_id,
                "usage": item.usage.model_dump(mode="json") if item.usage else None,
                "charge_micro_usd": item.charge_micro_usd,
                "settlement": item.settlement,
                "held_micro_usd": item.held_micro_usd,
            }
            for item in evidence.live_attempts
        ],
    }


def _parse_cases(raw: str) -> tuple[LiveCase, ...]:
    selected: list[LiveCase] = []
    for part in (token.strip() for token in raw.split(",") if token.strip()):
        if part not in CASES or part in selected:
            raise ValueError(f"Unsupported or duplicate case: {part}")
        selected.append(part)  # type: ignore[arg-type]
    if not selected:
        raise ValueError("At least one LIVE case is required.")
    return tuple(selected)


def main(argv: list[str] | None = None) -> int:
    """Explicit CLI for listing reviewed live profiles or executing authorized qualification."""
    parser = argparse.ArgumentParser(description="P1-08.1 live provider qualification harness")
    parser.add_argument("--list-profiles", action="store_true")
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--profile")
    parser.add_argument("--env-file")
    parser.add_argument("--project-root")
    parser.add_argument("--approval-ref")
    parser.add_argument("--confirm-live-spend", action="store_true")
    parser.add_argument("--cases", default="LIVE-01,LIVE-02,LIVE-03")
    parser.add_argument("--spend-cap-micro-usd", type=int)
    parser.add_argument("--deadline-seconds", type=int)
    parser.add_argument("--max-requests", type=int)
    parser.add_argument("--input-tokens", type=int)
    parser.add_argument("--output-tokens", type=int)
    parser.add_argument("--database-url", default="sqlite:///./data/live_qualification.sqlite")
    args = parser.parse_args(argv)

    if args.list_profiles and not args.execute:
        print(json.dumps({"profiles": _profile_catalog_payload()}, indent=2))
        return 0
    if not args.execute:
        parser.error("Specify --list-profiles or --execute.")
    if is_ci_environment():
        print(json.dumps({"error": "CI_LIVE_DISABLED"}), file=sys.stderr)
        return 1
    if not (
        args.profile
        and args.env_file
        and args.project_root
        and args.approval_ref
        and args.confirm_live_spend
    ):
        print(json.dumps({"error": "MISSING_EXPLICIT_AUTHORIZATION"}), file=sys.stderr)
        return 1

    try:
        reviewed = get_reviewed_profile(args.profile, datetime.now(UTC))
        approval_uuid = UUID(args.approval_ref)
        selected_cases = _parse_cases(args.cases)
        base = reviewed.qualification_profile
        overrides: dict[str, int] = {}
        if args.spend_cap_micro_usd is not None:
            overrides["spend_cap_micro_usd"] = args.spend_cap_micro_usd
        if args.deadline_seconds is not None:
            overrides["deadline_seconds"] = args.deadline_seconds
        if args.max_requests is not None:
            overrides["max_requests"] = args.max_requests
        if args.input_tokens is not None:
            overrides["input_tokens"] = args.input_tokens
        if args.output_tokens is not None:
            overrides["output_tokens"] = args.output_tokens
        bounded = CloudTestProfile.model_validate({**base.model_dump(), **overrides})
        if bounded.spend_cap_micro_usd > base.spend_cap_micro_usd:
            raise ValueError("Spend cap exceeds reviewed qualification cap.")
        settings = load_live_qualification_settings(
            Path(args.env_file), profile=bounded, database_url=args.database_url
        )
        project_root = Path(args.project_root)
        with open_durable_live_ledger(settings, project_root=project_root) as database:
            results = asyncio.run(
                run_authorized_provider_qualification(
                    database,
                    settings,
                    reviewed,
                    approval_ref=approval_uuid,
                    cases=selected_cases,
                )
            )
            month = datetime.now(UTC).strftime("%Y-%m")
            balance = ModelGateway(database).ledger.read(lambda records: records.balance(month))
    except Exception as exc:
        code = str(exc) if isinstance(exc, GatewayError) else type(exc).__name__
        print(json.dumps({"error": code}), file=sys.stderr)
        return 1

    print(
        json.dumps(
            {
                "profile": reviewed.key,
                "results": [_serialize_case_evidence(item) for item in results],
                "ledger_balance_utc_month": {
                    "month": month,
                    "settled_micro_usd": balance.settled,
                    "held_micro_usd": balance.held,
                    "available_micro_usd": balance.available,
                },
            },
            indent=2,
        )
    )
    return 0 if all(item.status == "PASS" for item in results) else 1


def _fixture(text: str, scope: str) -> Content:
    return Content(text=text, scope=scope, classes=frozenset({Classification.SYNTHETIC_TEST}))


if __name__ == "__main__":
    raise SystemExit(main())
