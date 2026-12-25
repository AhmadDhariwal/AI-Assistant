"""P1-05 offline provider contracts, privacy, reservation, routing and harness."""

import asyncio
import json
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import uuid4

import httpx
import pytest
from test_http_chat import _loop

from ai_assistant.config import CloudTestProfile, LocalProfile
from ai_assistant.llm.adapters import exchange
from ai_assistant.llm.contracts import (
    Classification as C,
)
from ai_assistant.llm.contracts import (
    Content,
    Destination,
    GatewayError,
    Grant,
    Message,
    ModelRequest,
    ToolProposal,
)
from ai_assistant.llm.gateway import ModelGateway, RunAuthorization
from ai_assistant.llm.live_harness import LiveHarness, pending_matrix
from ai_assistant.llm.pricing import Pricing, Rates, Tariff
from ai_assistant.llm.privacy import authorize, content_digest
from ai_assistant.llm.routing import Candidate, LocalEvidence, route
from ai_assistant.storage.conversations import ConversationRepository
from ai_assistant.storage.database import Database
from ai_assistant.storage.ledger import OPERATIONAL_CEILING, ProviderRate
from ai_assistant.storage.records import Conversation, TurnIntake

NOW = datetime(2026, 12, 7, tzinfo=UTC)


@pytest.fixture
def db(monkeypatch) -> Iterator[Database]:
    monkeypatch.setenv("GOOGLE_API_KEY", "synthetic-fixture-only")
    monkeypatch.setenv("GEMINI_API_KEY", "synthetic-fixture-only")
    with Database.open() as database:
        yield database


def scope(
    db: Database,
    provider: Literal["openai", "gemini"],
    *,
    now: datetime = NOW,
    input_tokens: int = 8192,
    spend: int = OPERATIONAL_CEILING,
    input_rate: int = 1_000_000,
    requests: int = 10,
    retries: int = 1,
):
    repo = ConversationRepository(db)
    chat = Conversation(
        id=uuid4(), owner_id="owner", title="Fixture", created_at=now, updated_at=now
    )
    repo.create(chat)
    turn = repo.queue_turn(
        TurnIntake(
            conversation_id=chat.id,
            owner_id="owner",
            request_key="sample",
            expected_revision=1,
            content="Synthetic fixture",
            received_at=now,
        )
    )
    profile = CloudTestProfile(
        provider=provider,
        model="fixture-model",
        input_tokens=input_tokens,
        output_tokens=256,
        max_requests=requests,
        max_retries=retries,
        deadline_seconds=60,
        spend_cap_micro_usd=spend,
    )
    destination = Destination(provider=provider, model=profile.model)
    tariff = Tariff(
        base=Rates(input_rate=input_rate, output_rate=3_000_000, cached_rate=500_000),
        framing_tokens=64,
        tokens_per_wire_byte=1,
        billing_lag_seconds=0,
    )
    rate = ProviderRate(
        id=uuid4(),
        provider=provider,
        model=profile.model,
        endpoint=destination.endpoint,
        tariff=tariff.model_dump(mode="json"),
        source="synthetic test tariff",
        effective_from=now - timedelta(days=1),
        effective_until=now + timedelta(days=1),
        verified_at=now,
    )
    gateway = ModelGateway(db, clock=lambda: now)
    gateway.ledger.write(lambda ledger: ledger.register_rate(rate))
    pricing = Pricing(revision=rate, tariff=tariff)
    permit = RunAuthorization(
        id=uuid4(),
        owner="owner",
        subject=turn.id,
        approval_ref=uuid4(),
        profile=profile,
        price_revision=rate.id,
        cases=frozenset({"LIVE-01", "LIVE-02", "LIVE-03"}),
        deadline=now + timedelta(seconds=30),
        opt_in=True,
    )
    gateway.register_run(permit, pricing)
    item = Content(
        text="A synthetic fixture.", classes=frozenset({C.SYNTHETIC_TEST}), scope="fixture"
    )
    data = ModelRequest(
        owner="owner",
        subject=turn.id,
        purpose="LIVE-03",
        messages=(Message(role="user", content=item),),
    )
    return gateway, destination, pricing, permit, data, (grant(data, destination, item, now),)


def grant(request, destination, item, now=NOW):
    return Grant(
        destination=destination,
        purpose=request.purpose,
        subject=request.subject,
        owner=request.owner,
        scope=item.scope,
        digest=content_digest(item),
        classes=item.classes,
        expires_at=now + timedelta(seconds=60),
        review_ref=uuid4(),
    )


def openai_reply(*, tool=None, text="Synthetic answer.", usage=True):
    message = {"role": "assistant", "content": text if tool is None else None}
    if tool:
        name, args = tool
        message["tool_calls"] = [
            {
                "id": "fixture-call",
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(args)},
            }
        ]
    body = {
        "id": "fixture-chat",
        "object": "chat.completion",
        "created": 0,
        "model": "fixture-model",
        "choices": [
            {"index": 0, "message": message, "finish_reason": "tool_calls" if tool else "stop"}
        ],
    }
    if usage:
        body["usage"] = {
            "prompt_tokens": 20,
            "completion_tokens": 10,
            "total_tokens": 30,
            "prompt_tokens_details": {"cached_tokens": 4},
            "completion_tokens_details": {"reasoning_tokens": 3},
        }
    return httpx.Response(200, headers={"x-request-id": "fixture-openai"}, json=body)


def gemini_reply(*, tool=None, text="Synthetic answer."):
    part = {"text": text}
    if tool:
        name, args = tool
        part = {"functionCall": {"name": name, "args": args}}
    return httpx.Response(
        200,
        headers={"x-goog-request-id": "fixture-gemini"},
        json={
            "candidates": [{"content": {"role": "model", "parts": [part]}, "finishReason": "STOP"}],
            "usageMetadata": {
                "promptTokenCount": 20,
                "candidatesTokenCount": 7,
                "thoughtsTokenCount": 3,
                "cachedContentTokenCount": 4,
                "totalTokenCount": 30,
            },
        },
    )


@pytest.mark.parametrize("provider", ("openai", "gemini"))
@pytest.mark.parametrize("case", ("LIVE-01", "LIVE-02", "LIVE-03"))
def test_prov01_harness_shapes_for_each_provider(db, provider, case):
    gateway, destination, pricing, permit, _, _ = scope(db, provider)
    wires = []
    reply = openai_reply if provider == "openai" else gemini_reply

    def handler(http_request):
        assert str(http_request.url).startswith(destination.endpoint)
        body = json.loads(http_request.content)
        assert "tools" in body if case != "LIVE-03" else "tools" not in body
        wires.append(body)
        if case == "LIVE-01":
            assert "report_plan" in http_request.content.decode()
            return reply(tool=("report_plan", {"steps": ["read", "sort"]}))
        if case == "LIVE-02" and len(wires) == 1:
            return reply(tool=("fixture_lookup", {"key": "sample"}))
        if case == "LIVE-02":
            assert "Synthetic result: blue square." in http_request.content.decode()
            assert "fixture_lookup" in http_request.content.decode()
            response = reply()
            header = "x-request-id" if provider == "openai" else "x-goog-request-id"
            response.headers[header] += "-continuation"
            return response
        return reply()

    with asyncio.Runner(loop_factory=_loop) as runner:
        evidence = runner.run(LiveHarness(gateway).verify_mock(case, permit, pricing, handler))
    assert evidence.status == "NOT RUN" and evidence.mocked_workflow_verified
    assert len(evidence.mocked_attempts) == len(wires) == (2 if case == "LIVE-02" else 1)
    for index, attempt in enumerate(evidence.mocked_attempts):
        assert attempt.usage.input_tokens == 20
        assert attempt.usage.total_tokens == 30
        assert attempt.usage.cached_input_tokens == 4
        assert attempt.usage.reasoning_output_tokens == 3
        assert attempt.request_id == "fixture-" + provider + ("-continuation" if index else "")
        assert attempt.charge_micro_usd == 48
    assert len({(row.provider, row.case) for row in pending_matrix()}) == 6


@pytest.mark.parametrize("classification", list(C))
def test_priv01_classes_and_independent_destination(db, classification):
    _, destination, _, _, request, _ = scope(db, "openai")
    content = Content(
        text="Reviewed text about a person." if classification == C.PERSONAL else "Reviewed text.",
        minimized="Reviewed text." if classification == C.PERSONAL else None,
        scope="source",
        classes=frozenset({classification}),
    )
    request = replace(
        request, purpose="planning", messages=(Message(role="user", content=content),)
    )
    authorization = grant(request, destination, content)
    with pytest.raises(GatewayError, match="EGRESS_DENIED"):
        authorize(request, destination, (), NOW)
    if classification in {C.SECRET, C.SENSITIVE}:
        with pytest.raises(GatewayError, match="EGRESS_DENIED"):
            authorize(request, destination, (authorization,), NOW)
    else:
        assert authorize(request, destination, (authorization,), NOW)[1] == ("Reviewed text.",)
    with pytest.raises(GatewayError, match="EGRESS_DENIED"):
        authorize(
            request, Destination(provider="gemini", model=destination.model), (authorization,), NOW
        )


def test_priv01_provenance_scope_expiry_and_minimization(db):
    _, destination, _, _, request, _ = scope(db, "openai")
    public_source = Content(
        text="Only reviewed text.",
        scope="public-source",
        classes=frozenset({C.PUBLIC, C.WORKSPACE_SOURCE}),
    )
    request = replace(
        request, purpose="planning", messages=(Message(role="user", content=public_source),)
    )
    exact = grant(request, destination, public_source)
    assert authorize(request, destination, (exact,), NOW)[1] == (public_source.text,)
    for changed in (
        {"classes": frozenset({C.PUBLIC})},
        {"expires_at": NOW},
        {"scope": "other"},
        {"subject": uuid4()},
        {"owner": "other"},
        {"purpose": "conversation"},
        {"destination": Destination(provider="openai", model="other")},
    ):
        with pytest.raises(GatewayError, match="EGRESS_DENIED"):
            authorize(request, destination, (exact.model_copy(update=changed),), NOW)
    for text in ("Changed snapshot.", "API_KEY=synthetic-secret-fixture"):
        altered = public_source.model_copy(update={"text": text})
        with pytest.raises(GatewayError, match="EGRESS_DENIED"):
            authorize(
                replace(request, messages=(Message(role="user", content=altered),)),
                destination,
                (exact, grant(request, destination, altered)) if "KEY" in text else (exact,),
                NOW,
            )
    private = public_source.model_copy(
        update={
            "classes": frozenset({C.PERSONAL}),
            "minimized": "Redacted.",
        }
    )
    request = replace(request, messages=(Message(role="user", content=private),))
    gemini = Destination(provider="gemini", model=destination.model)
    private_grant = grant(request, gemini, private)
    with pytest.raises(GatewayError, match="EGRESS_DENIED"):
        authorize(request, gemini, (private_grant,), NOW)
    approved = private_grant.model_copy(update={"paid_privacy_verified": True})
    assert authorize(request, gemini, (approved,), NOW)[1] == ("Redacted.",)


def test_cost02_retry_attempts_do_not_bypass_ledger(db):
    gateway, destination, pricing, permit, request, grants = scope(db, "openai")
    attempts = 0

    def handler(outbound):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(
                429, json={"error": {"message": "fixture"}}, headers={"x-fixture-no-send": "proven"}
            )
        return openai_reply()

    with asyncio.Runner(loop_factory=_loop) as runner:
        result = runner.run(
            gateway.paid_fixture(request, destination, grants, pricing, permit, handler)
        )
    assert result.attempt_id is not None and attempts == 2
    assert db.read(
        lambda cx: [
            row[0] for row in cx.execute("SELECT status FROM budget_reservations ORDER BY status")
        ]
    ) == ["RELEASED", "SETTLED"]


def test_cost02_ambiguous_timeout_retains_rollover_holds(db):
    now = datetime(2026, 12, 31, 23, 59, 45, tzinfo=UTC)
    gateway, destination, pricing, permit, request, grants = scope(db, "openai", now=now)
    sends = 0

    def handler(outbound):
        nonlocal sends
        sends += 1
        raise httpx.ReadTimeout("synthetic failure")

    with asyncio.Runner(loop_factory=_loop) as runner:
        with pytest.raises(GatewayError, match="PROVIDER_ATTEMPT_FAILED"):
            runner.run(gateway.paid_fixture(request, destination, grants, pricing, permit, handler))
    assert sends == 1
    for month in ("2026-12", "2027-01"):
        assert gateway.ledger.read(lambda ledger, key=month: ledger.balance(key)).held == 8960
    gateway.ledger.write(lambda ledger: ledger.reconcile_restart(now + timedelta(hours=1)))
    assert (
        db.read(lambda cx: cx.execute("SELECT status FROM budget_reservations").fetchone()[0])
        == "UNCERTAIN"
    )


def test_cost01_two_providers_share_atomic_ceiling(db):
    a = scope(db, "openai", input_rate=2_000_000_000)
    b = scope(db, "gemini", input_rate=2_000_000_000)
    entered, finish = None, None

    async def run():
        nonlocal entered, finish
        entered, finish = asyncio.Event(), asyncio.Event()

        async def hold(outbound):
            entered.set()
            await finish.wait()
            return openai_reply()

        first = asyncio.create_task(a[0].paid_fixture(a[4], a[1], a[5], a[2], a[3], hold))
        try:
            await asyncio.wait_for(entered.wait(), 3)
            with pytest.raises(GatewayError, match="INFERENCE_BUSY"):
                await b[0].paid_fixture(b[4], b[1], b[5], b[2], b[3], lambda _: pytest.fail("sent"))
        finally:
            finish.set()
            await first

    with asyncio.Runner(loop_factory=_loop) as runner:
        runner.run(run())
    balance = a[0].ledger.read(lambda ledger: ledger.balance("2026-12"))
    assert balance.held == 0 and balance.settled > 0
    assert balance.settled + balance.available == 27_000_000


@pytest.mark.parametrize("scenario", ("stale", "scope", "spend", "bytes", "stop", "request_cap"))
def test_negative_controls_before_transport(db, scenario):
    gateway, destination, pricing, permit, request, grants = scope(
        db,
        "openai",
        input_tokens=1 if scenario == "bytes" else 8192,
        spend=1 if scenario == "spend" else OPERATIONAL_CEILING,
        requests=1 if scenario == "request_cap" else 10,
    )
    if scenario == "stale":
        pricing = pricing.model_copy(
            update={"revision": pricing.revision.model_copy(update={"effective_until": NOW})}
        )
    if scenario == "scope":
        grants = ()
    if scenario == "stop":
        db.write(
            lambda c: (
                c.execute("UPDATE system_control SET stop_latched=1 WHERE singleton=1").rowcount
            )
        )
    codes = {
        "stale": "UNKNOWN_PRICING",
        "scope": "EGRESS_DENIED",
        "spend": "BUDGET_DENIED",
        "bytes": "INPUT_LIMIT",
        "stop": "STOP_ACTIVE",
        "request_cap": "BUDGET_DENIED",
    }
    with asyncio.Runner(loop_factory=_loop) as runner:
        if scenario == "request_cap":
            runner.run(
                gateway.paid_fixture(
                    request, destination, grants, pricing, permit, lambda _: openai_reply()
                )
            )
        with pytest.raises(GatewayError, match=codes[scenario]):
            runner.run(
                gateway.paid_fixture(
                    request, destination, grants, pricing, permit, lambda _: pytest.fail("sent")
                )
            )
    assert gateway.ledger.read(lambda ledger: ledger.balance("2026-12")).held == 0


def test_route01_exact_and_explicit_escalation():
    request = ModelRequest(owner="owner", subject=uuid4(), purpose="planning", messages=())
    exact = ToolProposal(name="fixture_lookup", call_id="sample", arguments={"key": "sample"})
    model = Destination(provider="openai", model="fixture-model")
    cloud = Candidate(model, True, True, True)
    assert route(request, exact_skills=(exact,), cloud=cloud).kind == "skill"
    assert route(request, exact_skills=(exact, exact), cloud=cloud).kind == "clarify"
    assert route(request, cloud=cloud).kind == "unavailable"
    assert route(request, cloud=cloud, authorized_cloud=model).model == model
    assert (
        route(
            request, cloud=cloud, authorized_cloud=Destination(provider="gemini", model=model.model)
        ).kind
        == "unavailable"
    )


def local_profile():
    return LocalProfile(
        model="fixture:small",
        artifact_sha256="a" * 64,
        context_tokens=4352,
        input_tokens=4096,
        output_tokens=256,
        queue_capacity=1,
        cpu_threads=1,
        memory_mib=128,
        timeout_seconds=1,
    )


def test_local01_pinned_transport_and_gates(db):
    gateway, _, _, _, request, _ = scope(db, "openai")
    profile = local_profile()
    local = Destination(provider="ollama", model=profile.model)
    evidence = LocalEvidence(profile, True, False, True, True, True)
    candidate = Candidate(local, True, True, True, evidence, profile)
    assert route(request, local=candidate).kind == "unavailable"
    assert (
        route(
            request, local=replace(candidate, local_evidence=replace(evidence, local_net_02=True))
        ).model
        == local
    )
    grants = (grant(request, local, request.messages[0].content),)

    def handler(outbound):
        assert str(outbound.url) == "http://127.0.0.1:11434/v1/chat/completions"
        assert json.loads(outbound.content)["model"] == profile.model
        return openai_reply()

    with asyncio.Runner(loop_factory=_loop) as runner:
        assert runner.run(gateway.ollama_fixture(request, profile, grants, handler)).text
        with pytest.raises(GatewayError, match="REDIRECT_DENIED"):
            runner.run(
                gateway.ollama_fixture(
                    request,
                    profile,
                    grants,
                    lambda _: httpx.Response(
                        302,
                        headers={"location": "http://192.0.2.1/"},
                    ),
                )
            )
    with pytest.raises(ValueError, match="Local model required"):
        LocalProfile.model_validate({**profile.model_dump(), "model": "fixture:cloud"})


def test_cancellation_holds_paid_attempt_and_unlocks_local(db):
    gateway, destination, pricing, permit, request, grants = scope(db, "openai")
    profile = local_profile()
    local = Destination(provider="ollama", model=profile.model)
    local_grants = (grant(request, local, request.messages[0].content),)

    async def run():
        entered = asyncio.Event()

        async def paused(outbound):
            entered.set()
            await asyncio.Event().wait()
            raise AssertionError("unreachable")

        pending = asyncio.create_task(
            gateway.paid_fixture(request, destination, grants, pricing, permit, paused)
        )
        await asyncio.wait_for(entered.wait(), 3)
        pending.cancel()
        with pytest.raises(asyncio.CancelledError):
            await pending
        entered.clear()
        local_pending = asyncio.create_task(
            gateway.ollama_fixture(request, profile, local_grants, paused)
        )
        await asyncio.wait_for(entered.wait(), 3)
        with pytest.raises(GatewayError, match="LOCAL_BUSY"):
            await gateway.ollama_fixture(request, profile, local_grants, paused)
        local_pending.cancel()
        with pytest.raises(asyncio.CancelledError):
            await local_pending
        assert (
            await gateway.ollama_fixture(request, profile, local_grants, lambda _: openai_reply())
        ).text

    with asyncio.Runner(loop_factory=_loop) as runner:
        runner.run(run())
    assert gateway.ledger.read(lambda ledger: ledger.balance("2026-12")).held == 8960


def _stream_body(provider):
    if provider == "gemini":
        frames = [
            {"candidates": [{"content": {"role": "model", "parts": [{"text": "First "}]}}]},
            {
                "candidates": [
                    {
                        "content": {"role": "model", "parts": [{"text": "second."}]},
                        "finishReason": "STOP",
                    }
                ],
                "usageMetadata": {
                    "promptTokenCount": 9,
                    "candidatesTokenCount": 8,
                    "totalTokenCount": 17,
                },
            },
        ]
    else:

        def chunk(choices, **extra):
            return {
                "id": "fixture-stream",
                "object": "chat.completion.chunk",
                "created": 0,
                "model": "fixture-model",
                "choices": choices,
                **extra,
            }

        frames = [
            chunk([{"index": 0, "delta": {"role": "assistant", "content": "First "}}]),
            chunk([{"index": 0, "delta": {"content": "second."}, "finish_reason": "stop"}]),
            chunk([], usage={"prompt_tokens": 9, "completion_tokens": 8, "total_tokens": 17}),
        ]
    data = "".join(f"data: {json.dumps(frame)}\n\n" for frame in frames)
    if provider != "gemini":
        data += "data: [DONE]\n\n"
    return httpx.Response(200, content=data, headers={"content-type": "text/event-stream"})


@pytest.mark.parametrize("provider", ("openai", "gemini", "ollama"))
def test_provider_streams_emit_only_text_and_finalize_usage(db, provider):
    gateway, destination, pricing, permit, request, grants = scope(
        db, "gemini" if provider == "gemini" else "openai"
    )
    pieces = []

    async def delta(text):
        pieces.append(text)

    def handle(outbound):
        return _stream_body(provider)

    with asyncio.Runner(loop_factory=_loop) as runner:
        if provider == "ollama":
            profile = local_profile()
            destination = Destination(provider="ollama", model=profile.model)
            grants = (grant(request, destination, request.messages[0].content),)
            reply = runner.run(
                gateway.ollama_fixture(request, profile, grants, handle, delta=delta)
            )
        else:
            reply = runner.run(
                gateway.paid_fixture(
                    request, destination, grants, pricing, permit, handle, delta=delta
                )
            )
    assert pieces == ["First ", "second."]
    assert reply.text == "First second."
    assert reply.usage.total_tokens == 17


@pytest.mark.parametrize("provider", ("openai", "gemini"))
def test_invalid_provider_proposal_is_billed_without_new_dispatch(db, provider):
    gateway, _, pricing, permit, _, _ = scope(db, provider)
    reply = openai_reply if provider == "openai" else gemini_reply
    with asyncio.Runner(loop_factory=_loop) as runner:
        with pytest.raises(GatewayError, match="INVALID_PROPOSAL"):
            runner.run(
                LiveHarness(gateway).verify_mock(
                    "LIVE-02",
                    permit,
                    pricing,
                    lambda _: reply(tool=("fixture_lookup", {"key": "wrong"})),
                )
            )
    assert gateway.ledger.read(lambda ledger: ledger.balance("2026-12")).settled == 48
    assert (
        db.read(lambda cx: cx.execute("SELECT count(*) FROM budget_reservations").fetchone()[0])
        == 1
    )


def test_tariff_overrun_records_full_charge_and_blocks_new_reservations(db):
    gateway, destination, pricing, permit, request, grants = scope(db, "openai")

    def overrun(outbound):
        payload = json.loads(openai_reply().content)
        payload["usage"] = {"prompt_tokens": 9000, "completion_tokens": 400, "total_tokens": 9400}
        return httpx.Response(200, json=payload)

    with asyncio.Runner(loop_factory=_loop) as runner:
        with pytest.raises(GatewayError, match="USAGE_LIMIT"):
            runner.run(gateway.paid_fixture(request, destination, grants, pricing, permit, overrun))
        with pytest.raises(GatewayError, match="BUDGET_DENIED"):
            runner.run(
                gateway.paid_fixture(
                    request, destination, grants, pricing, permit, lambda _: pytest.fail("sent")
                )
            )
    balance = gateway.ledger.read(lambda ledger: ledger.balance("2026-12"))
    assert balance.held == 0 and balance.settled == 10200


def test_live_harness_rejects_missing_opt_in_and_wrong_provider(db):
    gateway, destination, pricing, permit, request, grants = scope(db, "openai")
    harness = LiveHarness(gateway)
    with asyncio.Runner(loop_factory=_loop) as runner:
        with pytest.raises(GatewayError, match="RUN_NOT_AUTHORIZED"):
            runner.run(
                harness.verify_mock(
                    "LIVE-03",
                    permit.model_copy(update={"opt_in": False}),
                    pricing,
                    lambda _: pytest.fail("sent"),
                )
            )
        with pytest.raises(GatewayError, match="RUN_NOT_AUTHORIZED"):
            runner.run(
                gateway.paid_fixture(
                    request,
                    Destination(provider="gemini", model=destination.model),
                    grants,
                    pricing,
                    permit,
                    lambda _: pytest.fail("sent"),
                )
            )


@pytest.mark.parametrize("provider", ("openai", "gemini"))
def test_ci_remains_mock_only_even_with_opt_in(db, monkeypatch, provider):
    monkeypatch.setenv("CI", "true")
    gateway, destination, pricing, permit, request, grants = scope(db, provider)
    monkeypatch.setattr(
        httpx.AsyncHTTPTransport,
        "handle_async_request",
        lambda *_: pytest.fail("network attempted"),
    )
    response = openai_reply if provider == "openai" else gemini_reply
    with asyncio.Runner(loop_factory=_loop) as runner:
        with pytest.raises(GatewayError, match="REAL_TRANSPORT_DISABLED"):
            runner.run(exchange(destination, request, (None, ("Synthetic fixture.",), None), 20))
        assert (
            runner.run(
                gateway.paid_fixture(
                    request, destination, grants, pricing, permit, lambda _: response()
                )
            ).usage.total_tokens
            == 30
        )
