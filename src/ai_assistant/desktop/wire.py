"""Shared closed-model validation and redacted error types for local IPC."""

import json

from pydantic import BaseModel, ConfigDict, ValidationError


class IPCError(RuntimeError):
    """An intentionally redacted channel failure."""


class CleanupFailed(IPCError):
    """A contained child could not be proved quiescent."""


class WireModel(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, extra="forbid", hide_input_in_errors=True)


def unique_object_pairs(items: list[tuple[str, object]]) -> dict[str, object]:
    """Reject duplicate JSON object keys during strict wire decoding."""
    value: dict[str, object] = {}
    for key, item in items:
        if key in value:
            raise ValueError("Duplicate key.")
        value[key] = item
    return value


def decode[T: BaseModel](kind: type[T], content: bytes) -> T:
    """Decode UTF-8 strict JSON without duplicate keys into a closed Pydantic model."""
    try:
        data = json.loads(content.decode("utf-8"), object_pairs_hook=unique_object_pairs)
        return kind.model_validate(data, strict=True)
    except (ValueError, ValidationError, RecursionError):
        raise IPCError("Invalid IPC message.") from None
