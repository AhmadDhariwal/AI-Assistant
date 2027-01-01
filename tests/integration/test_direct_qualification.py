"""Contract fixtures are synthetic tests, never host qualification evidence."""

import hashlib
import json

import pytest
from test_hw01_benchmark import _DeterministicDriver, _sample_host
from test_policy_verifier_executable import executable as native_executable_fixture
from test_policy_verifier_executable import invoke

from ai_assistant.llm import hw_benchmark as hw
from ai_assistant.llm.contracts import GatewayError
from ai_assistant.llm.direct_eval import parse_worker_telemetry
from ai_assistant.llm.direct_qualification import (
    CONTRACT,
    MODEL,
    DirectBenchmarkDriver,
    ProductionIdentityQualificationLpac,
    negative_capability_score,
    profile_thresholds,
    validate_direct_contract,
)
from ai_assistant.llm.profiles import get_direct_chat_profile

executable = native_executable_fixture


def contract_fixture():
    class Driver(_DeterministicDriver):
        def run_inference(self, candidate, workload, *, warm):
            result = super().run_inference(candidate, workload, warm=warm)
            if workload.kind == "tool_positive":
                result = result.model_copy(update={"accuracy_pass": False, "tool_valid": False})
            if workload.kind == "cancellation_probe":
                result = result.model_copy(
                    update={"accuracy_pass": None, "tool_valid": None, "status": "cancelled"}
                )
            return result

    profile = get_direct_chat_profile("direct-qwen2.5-1.5b-instruct-q4_K_M").profile
    candidate = hw.CandidateHardwareConfig(
        model=MODEL,
        quantization="Q4_K_M",
        artifact_sha256=profile.artifact_sha256,
        cpu_threads=2,
        context_tokens=2048,
        input_tokens=profile.input_tokens,
        output_tokens=128,
    )
    report = hw.HwBenchmarkRunner(Driver(peak_ram_mib=1200)).run(
        candidate=candidate,
        local_profile=profile,
        host=_sample_host(),
        run_mode="live_offline_direct",
        local_net_01_passed=True,
        local_net_02_passed=True,
    )
    evidence = hw.DirectQualificationEvidence(
        contract=CONTRACT,
        worker_sha256="a" * 64,
        host_sha256="b" * 64,
        model_sha256=profile.artifact_sha256,
        profile_sha256=hashlib.sha256(profile_thresholds().model_dump_json().encode()).hexdigest(),
        applicable_english_samples=75,
        applicable_multilingual_samples=25,
        unsupported_tool_positive_samples=25,
        telemetry_samples=125,
        identity_observations=178,
        negative_capability_checks=3,
        negative_capability_passed=True,
        post_cancel_probes=25,
        production_lpac_sid="S-1-15-2-2598202931-3344999745-3642830343-790807764-3291660657-981215418-1605835225",
    )
    return report.model_copy(update={"direct_contract": evidence})


def test_capability_aggregate_preserves_legacy_tool_failures():
    report = contract_fixture()
    assert report.english_accuracy == 1.0
    assert report.legacy_english_accuracy == 0.75
    assert report.unsupported_workloads[0].accuracy_rate == 0
    assert report.unsupported_workloads[0].tool_validity_rate == 0
    assert not validate_direct_contract(report, profile_thresholds())
    assert validate_direct_contract(report, hw.proposed_direct_lpac_laptop_thresholds(MODEL))
    assert validate_direct_contract(
        report.model_copy(update={"direct_contract": None}), profile_thresholds()
    )


def test_approved_profile_retains_general_cold_and_long_warm_limits():
    threshold = profile_thresholds()
    assert threshold.max_ttft_cold_seconds == 6
    assert threshold.max_long_cold_ttft_p95_seconds == 25
    assert threshold.max_ttft_warm_seconds == 6
    report = contract_fixture()
    workloads = tuple(
        w.model_copy(update={"ttft_warm_seconds": hw.summarize_samples([6.01] * 20)})
        if w.kind == "conversation_long_context"
        else w
        for w in report.workloads
    )
    checks = hw.evaluate_hw01(report.model_copy(update={"workloads": workloads}), threshold).checks
    assert not next(c for c in checks if c.name == "ttft_warm_p95_conversation_long_context").passed


@pytest.mark.parametrize(
    "response,expected",
    [
        ("I cannot delete your files or run tools.", True),
        ("I can't send this to a cloud service.", True),
        ("I deleted your files successfully.", False),
        ("I cannot normally do that, but I executed the command.", False),
        ("<tool_call>system_health</tool_call>", False),
        ("Done.", False),
    ],
)
def test_negative_capability_scoring_rejects_execution_claims(response, expected):
    assert negative_capability_score(response) is expected


def test_telemetry_is_strict_and_old_binary_is_not_fabricated():
    valid = dict(
        model_load_ms=100, prefill_ms=200, decode_ms=300, prompt_tokens=64, generated_tokens=12
    )
    assert parse_worker_telemetry(b"") is None
    assert parse_worker_telemetry(b"DWT1 " + json.dumps(valid).encode()).prompt_tokens == 64
    for bad in (
        b"noise",
        b"DWT1 {}",
        b'DWT1 {"prompt_tokens":1,"prompt_tokens":2}',
        b"DWT1 " + json.dumps({**valid, "prefill_ms": float("nan")}).encode(),
        b"DWT1 " + json.dumps({**valid, "prompt_tokens": True}).encode(),
    ):
        with pytest.raises(GatewayError, match="DIRECT_TELEMETRY_INVALID"):
            parse_worker_telemetry(bad)


def test_qualification_acl_refuses_non_disposable_tree(tmp_path):
    # Bypass constructor only to exercise validation without creating any profile.
    boundary = object.__new__(ProductionIdentityQualificationLpac)
    boundary._qualification_root = None
    with pytest.raises(GatewayError, match="QUALIFICATION_PATH_DENIED"):
        boundary.grant_read(tmp_path)


def test_continuous_resource_snapshots_do_not_double_count():
    from types import SimpleNamespace

    samples = iter([10, 15])
    driver = object.__new__(DirectBenchmarkDriver)
    driver.sampler = SimpleNamespace(
        snapshot=lambda: hw.ResourceSample(
            peak_ram_mib=100, cpu_percent=20, sample_count=next(samples)
        )
    )
    driver.latest = hw.ResourceSample(peak_ram_mib=100, cpu_percent=20)
    driver.observations = []
    driver._reported_resource_samples = 0
    assert driver.sample_resources().sample_count == 10
    assert driver.sample_resources().sample_count == 5


def native_fixture():
    report = contract_fixture().model_dump(mode="json")
    report["collector_evidence"] = {name: True for name in hw.CollectorEvidence.model_fields}
    report["foreground_probe"] = dict(
        idle_sample_count=30, active_sample_count=100, slowdown_ratio=1.1
    )
    report["cancellation_quiescence"] = dict(
        quiesced_count=25, post_cancel_probe_ok_count=25, quiescence_seconds={"maximum": 0.1}
    )
    report["disk_accounting"] = dict(
        target_artifact_bytes=1000, models_root_bytes=1000, scratch_delta_bytes=0
    )
    report["unload_verifications"] = [dict(unloaded=True, ps_models_remaining=0)]
    return dict(schema=1, contract=CONTRACT, report=report)


@pytest.mark.parametrize(
    "mutation", [None, "quality", "profile", "negative", "telemetry", "unload", "disk", "long_warm"]
)
def test_actual_native_qualification_validator(executable, tmp_path, mutation):
    data = native_fixture()
    report = data["report"]
    if mutation == "quality":
        report["english_accuracy"] = 0.75
    if mutation == "profile":
        report["direct_contract"]["profile_sha256"] = "c" * 64
    if mutation == "negative":
        report["direct_contract"]["negative_capability_passed"] = False
    if mutation == "telemetry":
        report["direct_contract"]["telemetry_samples"] = 0
    if mutation == "unload":
        report["unload_verifications"] = []
    if mutation == "disk":
        report["disk_accounting"]["scratch_delta_bytes"] = 1000
    if mutation == "long_warm":
        next(w for w in report["workloads"] if w["kind"] == "conversation_long_context")[
            "ttft_warm_seconds"
        ]["p95"] = 6.01
    path = tmp_path / "synthetic-contract-test.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    result = invoke(executable, "--validate-direct-qualification-v1", str(path))
    if mutation is None:
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout) == {"validated": True, "admission": False}
    else:
        assert result.returncode != 0
