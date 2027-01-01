import json
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path

import pytest
from pydantic import ValidationError

from ai_assistant.llm.contracts import GatewayError
from ai_assistant.llm.hw_benchmark import main as benchmark_main
from ai_assistant.llm.ollama_inventory import default_model_store, inspect_inventory
from ai_assistant.llm.profiles import (
    LOCAL_SCREENING_PROFILES,
    QUALIFIED_LOCAL_CHAT_KEYS,
    LocalScreeningProfile,
    get_local_chat_profile,
    is_local_chat_profile,
)
from ai_assistant.llm.runtime_admission import (
    RuntimeAdmission,
    RuntimeApproval,
    RuntimeIdentity,
    profile_digest,
)
from ai_assistant.llm.screening import load_screening_suite


def test_screening_profiles_have_bounded_options_and_no_production_route():
    assert len(LOCAL_SCREENING_PROFILES) == 5
    for candidate in LOCAL_SCREENING_PROFILES:
        assert not is_local_chat_profile(candidate.model)
        for threads in (2, 3, 4):
            profile = LocalScreeningProfile.model_validate(
                candidate.model_dump() | {"cpu_threads": threads, "context_tokens": 4096}
            )
            payload = profile.native_options()
            assert payload["keep_alive"] == 0
            assert payload["options"]["num_thread"] == threads
            assert payload["options"]["num_ctx"] == 4096
            assert (payload.get("think") is False) is candidate.thinking
        for field, value in (
            ("cpu_threads", 5),
            ("context_tokens", 8192),
            ("resident_models", 2),
            ("concurrent_inferences", 2),
            ("qualified_tools", True),
            ("production_enabled", True),
            ("model", "qwen3:cloud"),
        ):
            with pytest.raises(ValidationError):
                LocalScreeningProfile.model_validate(candidate.model_dump() | {field: value})


@pytest.mark.parametrize(
    "change",
    [
        "host",
        "executable",
        "manifest",
        "inventory",
        "model_artifact",
        "configuration",
        "network_policy",
        "process_created",
        "expired",
        "missing",
        "valid",
        "profile",
    ],
)
def test_runtime_admission_denies_drift_and_expired_or_absent_evidence(change):
    profile = get_local_chat_profile(QUALIFIED_LOCAL_CHAT_KEYS[0]).profile
    digest = "0" * 64
    identity = RuntimeIdentity(
        host=digest,
        executable=digest,
        manifest=digest,
        inventory=digest,
        model_artifact=profile.artifact_sha256,
        configuration=profile_digest(profile),
        network_policy=digest,
        process_id=1,
        process_created=2,
    )
    now = datetime(2026, 12, 15, tzinfo=UTC)
    approval = RuntimeApproval(
        identity=identity,
        local_net_01_report=digest,
        local_net_02_report=digest,
        hw_01_report=digest,
        owner_decision=digest,
        issued_at=now,
        expires_at=now + timedelta(minutes=5),
    )
    actual = identity
    if change in RuntimeIdentity.model_fields:
        actual = identity.model_copy(
            update={change: 3 if change == "process_created" else "1" * 64}
        )
    admission = RuntimeAdmission(
        lambda _: None if change == "missing" else approval, lambda _: actual
    )
    if change == "valid":
        admission.require(profile, now)
    else:
        if change == "expired":
            now = approval.expires_at
        if change == "profile":
            profile = profile.model_copy(update={"cpu_threads": 3})
        with pytest.raises(GatewayError, match="LOCAL_NOT_QUALIFIED"):
            admission.require(profile, now)


def test_existing_manifest_inventory_covers_every_local_blob(tmp_path: Path):
    model = LOCAL_SCREENING_PROFILES[0].model
    target = tmp_path / "manifests/registry.ollama.ai/library" / model.replace(":", "/")
    target.parent.mkdir(parents=True)
    blobs = tmp_path / "blobs"
    blobs.mkdir()

    def layer(payload: bytes, kind: str):
        digest = sha256(payload).hexdigest()
        (blobs / f"sha256-{digest}").write_bytes(payload)
        return {"mediaType": kind, "digest": f"sha256:{digest}", "size": len(payload)}

    model_layer = layer(b"weights", "application/vnd.ollama.image.model")
    manifest = {
        "schemaVersion": 2,
        "mediaType": "application/vnd.docker.distribution.manifest.v2+json",
        "config": layer(b"config", "application/vnd.docker.container.image.v1+json"),
        "layers": [model_layer, layer(b"license", "application/vnd.ollama.image.license")],
    }
    target.write_text(json.dumps(manifest))
    inventory = inspect_inventory(tmp_path, model, hash_blobs=True)
    assert inventory.model_sha256 == model_layer["digest"][7:]
    assert len(inventory.blobs) == 3
    upstream = layer(json.dumps(manifest).encode(), manifest["mediaType"])
    manifest["layers"].append(upstream)
    target.write_text(json.dumps(manifest))
    wrapped = inspect_inventory(tmp_path, model, hash_blobs=True)
    assert wrapped.upstream_manifest_sha256 == inventory.manifest_sha256
    assert wrapped.manifest_sha256 != wrapped.upstream_manifest_sha256
    assert len(wrapped.blobs) == 4
    (blobs / model_layer["digest"].replace(":", "-")).write_bytes(b"changed")
    with pytest.raises(GatewayError, match="LOCAL_ARTIFACT_INVALID"):
        inspect_inventory(tmp_path, model, hash_blobs=True)
    manifest["layers"][0]["urls"] = ["https://example.invalid/model"]
    target.write_text(json.dumps(manifest))
    with pytest.raises(GatewayError, match="LOCAL_ARTIFACT_INVALID"):
        inspect_inventory(tmp_path, model)
    del manifest["layers"][0]["urls"]
    (blobs / model_layer["digest"].replace(":", "-")).write_bytes(b"weights")
    base_layers = manifest["layers"][:2]
    annotated_manifest = {
        **manifest,
        "layers": [
            {**base_layers[0], "from": "dhiltgen/gemma3:1b-it-q4_K_M-llamacpp"},
            base_layers[1],
        ],
        "runner": "llamacpp",
        "format": "gguf",
    }
    annotated_manifest["layers"].append(
        layer(json.dumps(annotated_manifest).encode(), manifest["mediaType"])
    )
    target.write_text(json.dumps(annotated_manifest))
    annotated = inspect_inventory(tmp_path, model, hash_blobs=True)
    assert annotated.model_sha256 == model_layer["digest"][7:]


def test_inventory_lookup_survives_launcher_scrubbing(monkeypatch):
    import os

    if os.name != "nt":
        pytest.skip("The scrubbed launcher runs on Windows.")
    expected = default_model_store()
    for name in ("USERPROFILE", "HOMEDRIVE", "HOMEPATH"):
        monkeypatch.delenv(name, raising=False)
    assert expected is not None and default_model_store() == expected


def test_screening_dataset_has_frozen_categories_and_strict_json_check():
    fixture = Path(__file__).parents[1] / "fixtures/local_model_screening_v1.json"
    payload = fixture.read_bytes()
    suite, digest = load_screening_suite(payload)
    assert digest == sha256(payload).hexdigest()
    assert {case.category for case in suite.cases} == {
        "conversation",
        "factual",
        "ambiguity",
        "unknown",
        "multilingual",
        "summary",
        "structured",
    }
    opus = next(case for case in suite.cases if case.id == "claude-opus-5")
    assert opus.reference and "anthropic.com" in opus.reference
    structured = next(case for case in suite.cases if case.category == "structured")
    assert structured.passes_json('{"item":"notebooks","count":3,"paid":false}')
    assert not structured.passes_json('{"item":"notebooks","count":3,"count":3,"paid":false}')
    assert not structured.passes_json('{"item":"notebooks","count":3,"paid":0}')


@pytest.mark.parametrize(
    "flags", [("--local-net-01-passed", "--local-net-02-passed"), ("--allow-blocked-security",)]
)
def test_cli_flags_never_authorize_measurement(flags, capsys):
    assert benchmark_main(["--run-acceptance", *flags]) == 1
    assert capsys.readouterr().err == "HW01_RUNTIME_EVIDENCE_MISSING\n"
