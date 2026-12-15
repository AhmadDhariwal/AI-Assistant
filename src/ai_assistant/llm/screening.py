"""Offline quality workload contracts and deterministic JSON checks for model screening."""

import json
from hashlib import sha256
from typing import Literal

from pydantic import Field, JsonValue

from ai_assistant.llm.contracts import Contract


class ScreeningCase(Contract):
    id: str = Field(pattern=r"^[a-z0-9-]{1,48}$")
    category: Literal[
        "conversation", "factual", "ambiguity", "unknown", "multilingual", "summary", "structured"
    ]
    prompt: str = Field(min_length=1, max_length=4000)
    rubric: str = Field(min_length=1, max_length=1000)
    reference: str | None = None
    expected_json: JsonValue = None

    def passes_json(self, reply: str) -> bool:
        if self.category != "structured" or self.expected_json is None or len(reply) > 4096:
            return False

        def object_pairs(pairs: list[tuple[str, JsonValue]]) -> dict[str, JsonValue]:
            result: dict[str, JsonValue] = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError("Duplicate JSON key.")
                result[key] = value
            return result

        try:
            actual = json.loads(reply, object_pairs_hook=object_pairs)
            return json.dumps(actual, sort_keys=True) == json.dumps(
                self.expected_json, sort_keys=True
            )
        except (ValueError, RecursionError):
            return False


class ScreeningSuite(Contract):
    revision: Literal["local-screening-v1"]
    cases: tuple[ScreeningCase, ...]


def load_screening_suite(payload: bytes) -> tuple[ScreeningSuite, str]:
    if len(payload) > 65536:
        raise ValueError("Screening suite is too large.")
    suite = ScreeningSuite.model_validate_json(payload)
    if not suite.cases or len({case.id for case in suite.cases}) != len(suite.cases):
        raise ValueError("Screening case IDs must be unique.")
    return suite, sha256(payload).hexdigest()
