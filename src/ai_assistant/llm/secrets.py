"""Exact configured-secret containment checks, supplementary to OS isolation."""

from collections.abc import Iterable

from pydantic import SecretStr

from ai_assistant.llm.contracts import GatewayError


def secret_values(credentials: Iterable[SecretStr]) -> tuple[str, ...]:
    return tuple(
        dict.fromkeys(item.get_secret_value() for item in credentials if item.get_secret_value())
    )


def reject_secret(text: str, secrets: tuple[str, ...], code: str = "EGRESS_DENIED") -> None:
    if any(secret in text for secret in secrets):
        raise GatewayError(code)
