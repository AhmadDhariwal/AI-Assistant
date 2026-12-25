"""/research and the workflow choose the same sources, and that choice always fits (P3-06D)."""

from __future__ import annotations

import re
from pathlib import Path

import httpx
import pytest
import test_research_synthesis
from fastapi.testclient import TestClient
from orchestration_fixture import MODEL, Runtime
from test_research_synthesis import (  # noqa: F401 - the fixture blocks real network access
    DEEPSEEK_PROFILE,
    NOW,
    OPENAI_PROFILE,
    ORIGINS,
    QUERY_PEP,
    _build_app,
    _headers,
    _make_html_factory,
    _openai_json_response,
    _run_research,
    block_real_network,
)

PAGE = Path(__file__).parents[1] / "fixtures" / "pep_0695_reconstructed.html"


def _consent(client: TestClient, chat: str, research: dict, ids: list[str], question: str):
    return client.post(
        f"/api/v1/conversations/{chat}/research/synthesize/consent",
        json={
            "evidence_id": research["evidence_id"],
            "citation_ids": ids,
            "profile_key": DEEPSEEK_PROFILE,
            "question": question,
            "expected_revision": research["conversation_revision"],
            "confirmed": True,
        },
        headers=_headers(),
    )


def _selection(client: TestClient, chat: str, research: dict, profile: str, question: str):
    return client.post(
        f"/api/v1/conversations/{chat}/research/synthesize/selection",
        json={
            "evidence_id": research["evidence_id"],
            "profile_key": profile,
            "question": question,
        },
        headers=_headers(),
    )


@pytest.mark.parametrize("question", [QUERY_PEP, "Why was this syntax introduced?"])
def test_automatic_selection_fits_where_every_source_together_does_not(
    tmp_path: Path, question: str
) -> None:
    sent: list[bytes] = []

    def reply(request: httpx.Request) -> httpx.Response:
        sent.append(request.content)
        cited = re.findall(r"src-\d+", request.content.decode("utf-8"))[-1]
        return _openai_json_response(f"Answer [{cited}].", model="deepseek-flash")

    _, _, db, app = _build_app(
        tmp_path,
        html_body=PAGE.read_bytes(),
        live_transports={"deepseek": httpx.MockTransport(reply)},
    )
    try:
        with TestClient(app) as client:
            chat, research = _run_research(client)
            every = [c["citation_id"] for c in research["citations"]]
            # What /research selected before this fix: all sources, which the model cannot take.
            rejected = _consent(client, chat, research, every, question)
            assert rejected.status_code == 422
            assert rejected.json()["error"]["code"] == "INPUT_LIMIT"

            response = _selection(client, chat, research, DEEPSEEK_PROFILE, question)
            assert response.status_code == 200, response.text
            chosen = response.json()["citation_ids"]
            assert chosen and set(chosen) < set(every)

            consent = _consent(client, chat, research, chosen, question)
            assert consent.status_code == 201, consent.text
            done = client.post(
                f"/api/v1/conversations/{chat}/research/synthesize",
                json={
                    "evidence_id": research["evidence_id"],
                    "citation_ids": chosen,
                    "question": question,
                    "expected_revision": research["conversation_revision"],
                    "provider_profile": DEEPSEEK_PROFILE,
                    "consent_id": consent.json()["consent_id"],
                    "synthesis_digest": consent.json()["synthesis_digest"],
                },
                headers=_headers(),
            )
            assert done.status_code == 200, done.text
            # The number shown to the owner is the size of the request that was sent.
            assert [len(body) for body in sent] == [consent.json()["estimated_wire_bytes"]]
            assert len(sent[0]) <= 1792
    finally:
        db.close()


def test_workflow_and_research_page_send_the_same_sources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One search in a workflow and one on /research, then the same question and model."""
    html = _make_html_factory(PAGE.read_bytes())
    monkeypatch.setattr(test_research_synthesis, "_make_html_factory", lambda *_: html)
    runtime = Runtime(tmp_path, monkeypatch)
    with runtime.boot() as owner:
        owner.open_chat()
        plan = owner.start(
            owner.ask(
                "Research PEP 695 type parameter syntax and summarize with citations.",
                provider="deepseek",
                model=MODEL,
            )
        )
        query = owner.handoff(plan)["query"]
        owner.research(plan)
        view = owner.handoff(plan)
        assert view["action"] == "synthesize" and view["ready"], view

        def sources(citations: list[dict], ids: list[str]) -> list[tuple]:
            return [
                (c["origin"], c["excerpt_sha256"], c["line_start"], c["line_end"])
                for c in citations
                if c["citation_id"] in ids
            ]

        owner.open_chat()
        scope = dict(
            query=query,
            expected_revision=owner.revision(),
            allowed_domains=["peps.python.org", "docs.python.org"],
            allowed_origins=ORIGINS,
            max_search_results=3,
            max_pages_to_fetch=1,
        )
        root = f"/conversations/{owner.chat}/research"
        grant = owner.post(root + "/authorize", 201, **scope, max_https_requests=2, confirmed=True)
        page = owner.post(
            root,
            **scope,
            approval_ref=grant["approval_ref"],
            binding_digest=grant["binding_digest"],
        )
        ids = owner.post(
            root + "/synthesize/selection",
            evidence_id=page["evidence_id"],
            profile_key=view["profile_key"],
            question=view["question"],
        )["citation_ids"]
        chosen = sources(page["citations"], ids)
        assert chosen == sources(view["citations"], view["selected_citation_ids"])
        assert len(chosen) == 2
        assert runtime.sent == []


def test_selection_follows_the_model_and_the_question(tmp_path: Path) -> None:
    _, _, db, app = _build_app(tmp_path, html_body=PAGE.read_bytes())
    try:
        with TestClient(app) as client:
            chat, research = _run_research(client)
            every = [c["citation_id"] for c in research["citations"]]

            def chosen(profile: str, question: str) -> list[str]:
                response = _selection(client, chat, research, profile, question)
                assert response.status_code == 200, response.text
                return response.json()["citation_ids"]

            short = chosen(DEEPSEEK_PROFILE, QUERY_PEP)
            assert set(short) <= set(chosen(OPENAI_PROFILE, QUERY_PEP)) <= set(every)
            # A long question leaves less room. Whatever is chosen still fits, or nothing is.
            question = QUERY_PEP + " 説明" * 150
            ids = chosen(DEEPSEEK_PROFILE, question)
            assert ids != short
            if ids:
                assert _consent(client, chat, research, ids, question).status_code == 201
    finally:
        db.close()


def test_selection_is_scoped_to_the_conversation_and_sends_nothing(tmp_path: Path) -> None:
    def refuse(_: httpx.Request) -> httpx.Response:
        pytest.fail("Selecting sources must not contact a provider")

    _, _, db, app = _build_app(
        tmp_path,
        html_body=PAGE.read_bytes(),
        live_transports={"deepseek": httpx.MockTransport(refuse)},
    )
    try:
        with TestClient(app) as client:
            chat, research = _run_research(client)
            other = client.post(
                "/api/v1/conversations", json={"title": "Other"}, headers=_headers()
            ).json()["id"]
            assert _selection(client, other, research, "mock", QUERY_PEP).status_code >= 400
            body = {"evidence_id": research["evidence_id"], "profile_key": "mock", "question": "q"}
            path = f"/api/v1/conversations/{chat}/research/synthesize/selection"
            assert client.post(path, json=body, headers={"Host": "127.0.0.1:8000"}).status_code in (
                401,
                403,
            )
            assert _selection(client, chat, research, "no-such-model", QUERY_PEP).status_code == 422
            before = client.get(f"/api/v1/conversations/{chat}", headers=_headers()).json()
            assert _selection(client, chat, research, "mock", QUERY_PEP).status_code == 200
            after = client.get(f"/api/v1/conversations/{chat}", headers=_headers()).json()
            assert after["revision"] == before["revision"]
    finally:
        db.close()
