"""Offline quality workload contracts and deterministic JSON checks for model screening."""

import argparse
import json
import sys
from hashlib import sha256
from pathlib import Path
from typing import Literal

from pydantic import Field, JsonValue

from ai_assistant.llm.contracts import Contract, GatewayError
from ai_assistant.llm.ollama_inventory import default_model_store, inspect_inventory
from ai_assistant.llm.profiles import LOCAL_SCREENING_PROFILES
from ai_assistant.llm.runtime_admission import require_screening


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


def main(argv: list[str] | None = None) -> int:
    """Emit a reviewable fixture plan without contacting or starting Ollama."""
    parser = argparse.ArgumentParser(description="Prepare an offline local model screening plan")
    parser.add_argument("workload", type=Path)
    parser.add_argument(
        "--model", choices=[profile.model for profile in LOCAL_SCREENING_PROFILES], required=True
    )
    parser.add_argument("--cpu-threads", type=int, choices=(2, 3, 4), default=2)
    parser.add_argument("--context", type=int, choices=(2048, 4096), default=2048)
    parser.add_argument("--check-admission", action="store_true")
    options = parser.parse_args(argv)
    selected = next(
        profile for profile in LOCAL_SCREENING_PROFILES if profile.model == options.model
    )
    with options.workload.open("rb") as source:
        suite, digest = load_screening_suite(source.read(65537))
    profile = type(selected).model_validate(
        selected.model_dump()
        | {
            "cpu_threads": options.cpu_threads,
            "context_tokens": options.context,
        }
    )
    plan = {
        "workload": suite.revision,
        "workload_sha256": digest,
        "profile": profile.model_dump(mode="json"),
        "requests": [
            {
                "case": case.id,
                "body": profile.native_options()
                | {"messages": [{"role": "user", "content": case.prompt}]},
            }
            for case in suite.cases
        ],
        "scored": False,
    }
    scope = sha256(json.dumps(plan, ensure_ascii=True, sort_keys=True).encode()).hexdigest()
    if options.check_admission:
        try:
            store = default_model_store()
            if store is None:
                raise GatewayError("LOCAL_ARTIFACT_MISSING")
            inventory = inspect_inventory(store, selected.model)
            require_screening(
                selected.model, scope, inventory.manifest_sha256, inventory.model_sha256
            )
        except GatewayError as failure:
            print(str(failure), file=sys.stderr)
            return 1
        print("SCREENING_ADMISSION_VERIFIED")
    else:
        print(json.dumps(plan | {"approval_digest": scope}, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
