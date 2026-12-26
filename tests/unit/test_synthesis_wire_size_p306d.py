"""The synthesis size estimate equals the body that the real adapter sends (P3-06D)."""

import asyncio
from datetime import UTC, datetime
from threading import RLock
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr

from ai_assistant.api.services import (
    LIVE_CHAT_MAX_OUTPUT_TOKENS,
    _estimate_synthesis_wire_bytes,
)
from ai_assistant.llm.adapters import WireEvidence, exchange
from ai_assistant.llm.contracts import Classification, Content, Message, ModelRequest
from ai_assistant.llm.profiles import (
    QUALIFIED_LIVE_CHAT_KEYS,
    ReviewedLiveProfile,
    get_live_chat_profile,
)

PUBLIC = frozenset({Classification.PUBLIC})
INSTRUCTIONS = 'Use only "sources".\nCite [src-1] <now> & stop.'
BODIES = {
    "ascii": ("What is the syntax?", "class A[T]:\n    pass  # \\n stays \\\\ escaped"),
    "quotes": ('"' * 40, "\\" * 40 + "\t\r\n\x01\x7f"),
    "accents": ("Où est la réponse — « ici » ?", "“quoted” naïve café"),
    "wide": ("構文は何ですか", "\U0001d518\U0001f600 \u2028\u2029 مثال"),
}


def request_of(question: str, context: str) -> ModelRequest:
    def content(text: str) -> Content:
        return Content(text=text, scope="owner", classes=PUBLIC)

    return ModelRequest(
        owner="owner",
        subject=uuid4(),
        purpose="conversation",
        instructions=content(INSTRUCTIONS),
        messages=(
            Message(role="user", content=content(question)),
            Message(role="user", content=content(context)),
        ),
        tools=(),
    )


def sent_body(profile: ReviewedLiveProfile, request: ModelRequest) -> bytes:
    """Bytes of the real adapter's request, read by a transport that opens no connection."""
    sent: list[bytes] = []

    def handler(outgoing: httpx.Request) -> httpx.Response:
        sent.append(outgoing.content)
        return httpx.Response(500, json={})

    assert request.instructions is not None
    secret = "AIza" + "b" * 35 if profile.destination.provider == "gemini" else "sk-" + "a" * 40
    with pytest.raises(Exception):  # noqa: B017 - the 500 reply; only the request matters
        asyncio.run(
            exchange(
                profile.destination,
                request,
                (request.instructions.text, tuple(m.content.text for m in request.messages), None),
                LIVE_CHAT_MAX_OUTPUT_TOKENS,
                before_send=lambda _: None,
                evidence=WireEvidence(),
                gate=RLock(),
                credential=SecretStr(secret),
                live=True,
                inner_transport=httpx.MockTransport(handler),
            )
        )
    assert len(sent) == 1
    return sent[0]


@pytest.mark.parametrize("name", BODIES)
@pytest.mark.parametrize("key", sorted(QUALIFIED_LIVE_CHAT_KEYS))
def test_estimate_equals_the_real_body(
    key: str, name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("CI", raising=False)
    profile = get_live_chat_profile(key, datetime.now(UTC))  # type: ignore[arg-type]
    request = request_of(*BODIES[name])
    assert _estimate_synthesis_wire_bytes(request, profile) == len(sent_body(profile, request))
