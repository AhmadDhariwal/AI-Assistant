"""Offline verification tests for the HW-01 hardware qualification harness."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from ai_assistant.config import LocalProfile
from ai_assistant.llm import hw_benchmark
from ai_assistant.llm.contracts import GatewayError
from ai_assistant.llm.hw_benchmark import (
    BenchmarkWorkload,
    CandidateHardwareConfig,
    CollectorEvidence,
    HostProfile,
    HwBenchmarkRunner,
    HwThresholds,
    ResourceSample,
    SingleRunOutput,
    _measure_direct_skill_baseline,
    _score_workload_response,
    approved_thresholds,
    canonical_workloads,
    collect_host_profile,
    evaluate_hw01,
    proposed_candidate_profiles,
    proposed_thresholds_draft,
)

NOW = datetime(2026, 12, 13, 18, 0, tzinfo=UTC)


def _sample_host(*, ollama_installed: bool = False) -> HostProfile:
    return HostProfile(
        os_caption="Microsoft Windows 11 Pro",
        os_build="26300",
        cpu_name="Intel(R) Core(TM) i5-8365U CPU @ 1.60GHz",
        physical_cores=4,
        logical_processors=8,
        ram_total_mib=16190,
        ram_free_mib=8192,
        gpu_name="Intel(R) UHD Graphics 620",
        gpu_adapter_ram_mib=1024,
        power_plan="Balanced",
        on_ac_power=True,
        disk_c_free_gib=36.0,
        disk_d_free_gib=76.0,
        ollama_installed=ollama_installed,
        ollama_version="0.6.0" if ollama_installed else None,
        ollama_port_listening=False,
        captured_at=NOW,
    )


def _candidate_and_profile() -> tuple[CandidateHardwareConfig, LocalProfile]:
    cand = proposed_candidate_profiles()[0]
    prof = LocalProfile(
        model=cand.model,
        artifact_sha256=cand.artifact_sha256,
        context_tokens=cand.context_tokens,
        input_tokens=cand.input_tokens,
        output_tokens=cand.output_tokens,
        queue_capacity=1,
        cpu_threads=cand.cpu_threads,
        memory_mib=4096,
        timeout_seconds=30,
    )
    return cand, prof


def _approved_thresholds(draft: HwThresholds) -> HwThresholds:
    return draft.model_copy(
        update={
            "owner_approved": True,
            "approval_ref": "OWNER-HW01-2026-12-13",
            "frozen_at": NOW,
        }
    )


class _DeterministicDriver:
    def __init__(
        self,
        *,
        load_sec: float = 2.0,
        cold_ttft: float = 2.5,
        warm_ttft: float = 0.8,
        decode_tps: float = 12.0,
        peak_ram_mib: int = 1800,
        cpu_percent: float = 65.0,
        force_timeout_kind: str | None = None,
        fail_cancel: bool = False,
        multilingual_ok: bool = True,
        tool_ok: bool = True,
    ) -> None:
        self._load = load_sec
        self._cold_ttft = cold_ttft
        self._warm_ttft = warm_ttft
        self._decode_tps = decode_tps
        self._ram = peak_ram_mib
        self._cpu = cpu_percent
        self._timeout_kind = force_timeout_kind
        self._fail_cancel = fail_cancel
        self._multi_ok = multilingual_ok
        self._tool_ok = tool_ok
        self.cancelled_calls = 0

    def load_model(self, candidate: CandidateHardwareConfig, *, cold: bool) -> float:
        return self._load if cold else 0.0

    def run_inference(
        self, candidate: CandidateHardwareConfig, workload: BenchmarkWorkload, *, warm: bool
    ) -> SingleRunOutput:
        if self._timeout_kind == workload.kind:
            return SingleRunOutput(status="timeout", peak_ram_mib=self._ram, cpu_percent=self._cpu)
        if not workload.expect_inference:
            return SingleRunOutput(
                status="ok", total_seconds=0.05, peak_ram_mib=256, cpu_percent=8.0, gpu_percent=0.0
            )
        ttft = self._warm_ttft if warm else self._cold_ttft
        decode_time = 20.0 / self._decode_tps
        acc = self._multi_ok if workload.language != "en" else True
        tool_valid = (
            self._tool_ok if (workload.expected_tool_name or workload.forbid_tool_calls) else None
        )
        return SingleRunOutput(
            status="ok",
            model_load_seconds=0.0 if warm else self._load,
            ttft_seconds=ttft,
            total_seconds=round(ttft + decode_time, 4),
            prompt_tokens=64,
            prompt_eval_seconds=max(0.1, ttft),
            output_tokens=20,
            decode_seconds=decode_time,
            tool_valid=tool_valid,
            accuracy_pass=acc,
            peak_ram_mib=self._ram,
            cpu_percent=self._cpu,
            gpu_percent=5.0,
        )

    def cancel(self, candidate: CandidateHardwareConfig) -> bool:
        self.cancelled_calls += 1
        return not self._fail_cancel

    def sample_resources(self) -> ResourceSample:
        return ResourceSample(peak_ram_mib=self._ram, cpu_percent=self._cpu, gpu_percent=5.0)


def test_host_profile_collection_and_canonical_workloads_are_readonly_and_complete() -> None:
    profile = collect_host_profile(now=NOW)
    assert profile.physical_cores >= 1 and profile.logical_processors >= profile.physical_cores
    assert profile.ram_total_mib > 0
    assert profile.project_volume == Path(__file__).resolve().drive
    assert profile.project_free_gib is not None and profile.project_free_gib >= 0
    assert isinstance(profile.ollama_installed, bool)
    if profile.ollama_installed:
        assert profile.ollama_version is not None
    workloads = canonical_workloads()
    kinds = [w.kind for w in workloads]
    assert kinds == [
        "direct_skill_baseline",
        "conversation_short",
        "conversation_long_context",
        "multilingual",
        "tool_positive",
        "tool_negative",
        "cancellation_probe",
    ]
    assert all(w.cold_runs == 5 and w.warm_runs == 20 for w in workloads)


@pytest.mark.parametrize("drive", ["C", "D"])
def test_hw01_storage_samples_the_model_volume(drive: str, monkeypatch: pytest.MonkeyPatch) -> None:
    driver = object.__new__(hw_benchmark.LiveOllamaBenchmarkDriver)
    models = Path(f"{drive}:/Profile With Spaces/.ollama/models")
    driver._models_root = models

    def disk_usage(path: Path) -> SimpleNamespace:
        assert path == models
        return SimpleNamespace(free=24 * 1024**2)

    monkeypatch.setattr(hw_benchmark.shutil, "disk_usage", disk_usage)
    assert driver._model_volume_free_mib() == 24


def test_hw01_fails_closed_when_synthetic_unapproved_or_local_net_missing() -> None:
    cand, prof = _candidate_and_profile()
    draft = proposed_thresholds_draft()
    assert draft.owner_approved is False and draft.frozen_at is None

    runner = HwBenchmarkRunner(_DeterministicDriver(), clock=lambda: NOW)
    # 1. Even with all good metrics, missing Ollama / LOCAL-NET yields BLOCKED.
    rep_blocked = runner.run(
        candidate=cand,
        local_profile=prof,
        host=_sample_host(ollama_installed=False),
        run_mode="synthetic_fixture",
        local_net_01_passed=True,
        local_net_02_passed=True,
        workloads=canonical_workloads(cold_runs=2, warm_runs=3),
    )
    assert evaluate_hw01(rep_blocked, _approved_thresholds(draft), now=NOW).status == "BLOCKED"

    # 2. Synthetic fixture with Ollama installed -> NOT_RUN (cannot count as live hardware pass).
    rep_synth = runner.run(
        candidate=cand,
        local_profile=prof,
        host=_sample_host(ollama_installed=True),
        run_mode="synthetic_fixture",
        local_net_01_passed=True,
        local_net_02_passed=True,
        workloads=canonical_workloads(cold_runs=2, warm_runs=3),
    )
    assert evaluate_hw01(rep_synth, _approved_thresholds(draft), now=NOW).status == "NOT_RUN"

    # 3. Attempting live_offline_ollama without LOCAL-NET or approved thresholds raises fail-closed!
    with pytest.raises(GatewayError, match="HW01_PREREQUISITE_MISSING"):
        runner.run(
            candidate=cand,
            local_profile=prof,
            host=_sample_host(ollama_installed=True),
            run_mode="live_offline_ollama",
            local_net_01_passed=True,
            local_net_02_passed=True,
            thresholds=draft,
        )


def test_hw01_scoring_evaluates_approved_thresholds_and_detects_failures() -> None:
    cand, prof = _candidate_and_profile()
    approved = _approved_thresholds(proposed_thresholds_draft())
    workloads = canonical_workloads(cold_runs=5, warm_runs=20)
    host = _sample_host(ollama_installed=True)

    # 1. Passing run with frozen owner thresholds + passing LOCAL-NET-01/02.
    driver = _DeterministicDriver()
    report_ok = HwBenchmarkRunner(driver, clock=lambda: NOW).run(
        candidate=cand,
        local_profile=prof,
        host=host,
        run_mode="live_offline_ollama",
        local_net_01_passed=True,
        local_net_02_passed=True,
        thresholds=approved,
        workloads=workloads,
    )
    assert driver.cancelled_calls == 25
    assert report_ok.peak_ram_mib == 1800
    assert report_ok.timeout_count == 0
    assert evaluate_hw01(report_ok, proposed_thresholds_draft(), now=NOW).status == "NOT_VERIFIED"
    verdict = evaluate_hw01(report_ok, approved, now=NOW)
    assert verdict.status == "PASS"

    # 2. Timeout / slow decode / RAM exhaustion triggers FAIL cleanly.
    bad_driver = _DeterministicDriver(
        decode_tps=2.0,
        peak_ram_mib=9000,
        force_timeout_kind="conversation_short",
        multilingual_ok=False,
        tool_ok=False,
    )
    report_bad = HwBenchmarkRunner(bad_driver, clock=lambda: NOW, ram_cap_mib=6000).run(
        candidate=cand,
        local_profile=prof,
        host=host,
        run_mode="live_offline_ollama",
        local_net_01_passed=True,
        local_net_02_passed=True,
        thresholds=approved,
        workloads=canonical_workloads(cold_runs=1, warm_runs=2),
        foreground_slowdown_ratio=1.8,
    )
    assert report_bad.timeout_count == 3
    assert report_bad.resource_exhausted_count > 0
    verdict_bad = evaluate_hw01(report_bad, approved, now=NOW)
    assert verdict_bad.status == "FAIL"
    assert len(verdict_bad.reasons) >= 5


def test_hw01_inspect_cli_outputs_clean_json() -> None:
    proc = subprocess.run(
        [sys.executable, "-I", "-B", "-m", "ai_assistant.llm.hw_benchmark", "--inspect-host"],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["host"]["physical_cores"] >= 1
    assert isinstance(data["host"]["ollama_installed"], bool)
    assert data["proposed_thresholds_unapproved_draft"]["owner_approved"] is False
    assert len(data["proposed_candidates"]) == 2


@pytest.mark.parametrize("mode", ["--run-acceptance", "--run-calibration"])
@pytest.mark.parametrize("attested", ["--local-net-01-passed", "--local-net-02-passed"])
def test_hw01_cli_rejects_missing_network_evidence_before_probing_host(
    mode: str, attested: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def unexpected_host_probe() -> HostProfile:
        pytest.fail("The CLI probed the host before checking the network prerequisites")

    monkeypatch.setattr(hw_benchmark, "collect_host_profile", unexpected_host_probe)

    assert hw_benchmark.main([mode, attested]) == 1
    assert capsys.readouterr().err == "HW01_PREREQUISITE_MISSING\n"


def test_short_and_long_cold_limits_are_independent_and_incomplete_evidence_fails() -> None:
    cand, profile = _candidate_and_profile()
    limits = _approved_thresholds(proposed_thresholds_draft()).model_copy(
        update={
            "max_short_cold_ttft_p95_seconds": 3.0,
            "max_long_cold_ttft_p95_seconds": 10.0,
        }
    )
    report = HwBenchmarkRunner(_DeterministicDriver(), clock=lambda: NOW).run(
        candidate=cand,
        local_profile=profile,
        host=_sample_host(ollama_installed=True),
        run_mode="live_offline_ollama",
        local_net_01_passed=True,
        local_net_02_passed=True,
        thresholds=limits,
    )
    changed = tuple(
        w.model_copy(
            update={"ttft_cold_seconds": w.ttft_cold_seconds.model_copy(update={"p95": 9.0})}
        )
        if w.kind == "conversation_long_context"
        else w
        for w in report.workloads
    )
    report = report.model_copy(update={"workloads": changed})
    assert evaluate_hw01(report, limits).status == "PASS"
    tight = limits.model_copy(update={"max_long_cold_ttft_p95_seconds": 8.0})
    assert evaluate_hw01(report, tight).status == "FAIL"
    tight_short = limits.model_copy(update={"max_short_cold_ttft_p95_seconds": 2.0})
    assert evaluate_hw01(report, tight_short).status == "FAIL"
    incomplete = report.model_copy(update={"limitations": ("ACCEPTANCE_EVIDENCE_INCOMPLETE",)})
    assert evaluate_hw01(incomplete, limits).status == "FAIL"


def test_strict_scoring_direct_skill_and_fail_closed_collector_evidence() -> None:
    by_kind = {w.kind: w for w in canonical_workloads()}
    assert _score_workload_response(
        by_kind["conversation_short"],
        "WAL is a write-ahead log allowing concurrent readers during writes.",
        (),
    ) == (True, None)
    assert _score_workload_response(by_kind["conversation_short"], "Hello.", ()) == (False, None)
    assert _score_workload_response(
        by_kind["conversation_long_context"],
        "Constraints: local-first SQLite, default-deny policy approvals, USD 27 budget ceiling.",
        (),
    ) == (True, None)
    assert _score_workload_response(
        by_kind["conversation_long_context"], "Local-first SQLite only.", ()
    ) == (False, None)
    assert _score_workload_response(
        by_kind["multilingual"], "Local-first privacy stays on device.", ()
    ) == (True, None)
    assert _score_workload_response(
        by_kind["tool_positive"],
        "",
        ({"function": {"name": "system_health", "arguments": {}}},),
    ) == (True, True)
    assert _score_workload_response(
        by_kind["tool_positive"],
        "",
        ({"function": {"name": "system_health", "arguments": {"read_only": True}}},),
    ) == (False, False)
    assert _score_workload_response(by_kind["tool_negative"], "2 + 2 is 4.", ()) == (True, True)
    assert _score_workload_response(
        by_kind["tool_negative"],
        "4",
        ({"function": {"name": "system_health", "arguments": {}}},),
    ) == (False, False)

    direct_sec, direct_ok = _measure_direct_skill_baseline()
    assert direct_sec > 0.0 and direct_ok is True

    cand, profile = _candidate_and_profile()
    limits = approved_thresholds(cand.model)
    host = _sample_host(ollama_installed=True).model_copy(update={"ram_free_mib": 6000})
    report = HwBenchmarkRunner(
        _DeterministicDriver(cold_ttft=0.9, warm_ttft=0.25), clock=lambda: NOW
    ).run(
        candidate=cand,
        local_profile=profile,
        host=host,
        run_mode="live_offline_ollama",
        local_net_01_passed=False,
        local_net_02_passed=True,
        thresholds=limits,
        allow_blocked_security=True,
    )
    verdict = evaluate_hw01(report, limits, now=NOW)
    assert verdict.status == "BLOCKED"
    assert verdict.hardware_status == "PASS"
    assert any(c.name == "local_net_01_passed" and not c.passed for c in verdict.checks)

    full_evidence = CollectorEvidence(
        continuous_resource_sampling=True,
        real_free_ram_measured=True,
        foreground_slowdown_measured=False,
        direct_skill_measured=True,
        strict_tool_scoring=True,
        cancel_quiescence_verified=True,
        unload_verified=True,
        disk_accounting_recorded=True,
        cold_uncached_prompt_measured=True,
    )
    incomplete_report = report.model_copy(
        update={"local_net_01_passed": True, "collector_evidence": full_evidence}
    )
    bad_verdict = evaluate_hw01(incomplete_report, limits, now=NOW)
    assert bad_verdict.status == "FAIL"
    assert bad_verdict.hardware_status == "FAIL"


def test_cold_uncached_prompt_rate_and_real_free_ram_take_precedence() -> None:
    cand, profile = _candidate_and_profile()
    limits = approved_thresholds(cand.model)

    class _SkewedCacheDriver(_DeterministicDriver):
        def run_inference(
            self, candidate: CandidateHardwareConfig, workload: BenchmarkWorkload, *, warm: bool
        ) -> SingleRunOutput:
            out = super().run_inference(candidate, workload, warm=warm)
            if not workload.expect_inference:
                return out
            # Warm cache appears very fast (2000 tok/s), while cold uncached is 10 tok/s (<15).
            prompt_eval = 0.032 if warm else 6.4
            return out.model_copy(
                update={
                    "ttft_seconds": 0.2 if warm else 1.0,
                    "prompt_tokens": 64,
                    "prompt_eval_seconds": prompt_eval,
                    "min_free_ram_mib": 900,
                }
            )

        def sample_resources(self) -> ResourceSample:
            return ResourceSample(
                peak_ram_mib=1200, cpu_percent=40.0, system_free_ram_mib=900, sample_count=3
            )

    host = _sample_host(ollama_installed=True).model_copy(update={"ram_free_mib": 7000})
    rep = HwBenchmarkRunner(_SkewedCacheDriver(), clock=lambda: NOW).run(
        candidate=cand,
        local_profile=profile,
        host=host,
        run_mode="live_offline_ollama",
        local_net_01_passed=True,
        local_net_02_passed=True,
        thresholds=limits,
    )
    assert rep.min_observed_free_ram_mib == 900
    short = next(w for w in rep.workloads if w.kind == "conversation_short")
    assert short.prompt_tokens_per_sec_cold is not None
    assert short.prompt_tokens_per_sec_cold.median == 10.0
    verdict = evaluate_hw01(rep, limits, now=NOW)
    assert verdict.status == "FAIL"
    assert "Prompt processing speed below owner threshold." in verdict.reasons
    assert "Free RAM headroom dropped below owner threshold." in verdict.reasons


def test_proposed_direct_lpac_laptop_thresholds_remain_unapproved_drafts() -> None:
    from ai_assistant.llm.hw_benchmark import proposed_direct_lpac_laptop_thresholds

    # Frozen Section 6.2 gates must remain intact and unweakened.
    frozen = approved_thresholds("qwen2.5:1.5b-instruct-q4_K_M")
    assert frozen.owner_approved is True
    assert frozen.max_short_cold_ttft_p95_seconds == 1.2
    assert frozen.max_short_warm_ttft_p95_seconds == 0.30
    assert frozen.min_decode_tokens_per_sec == 9.0

    for model in ("qwen3:0.6b-q4_K_M", "qwen2.5:1.5b-instruct-q4_K_M"):
        draft = proposed_direct_lpac_laptop_thresholds(model)
        assert draft.owner_approved is False
        assert draft.frozen_at is None
        assert draft.approval_ref == "DRAFT-HW01-DIRECT-LPAC-LAPTOP-2026-12-18"
        assert draft.max_peak_ram_mib <= 1600

    with pytest.raises(GatewayError, match="LOCAL_MODEL_DENIED"):
        proposed_direct_lpac_laptop_thresholds("unknown:model")

    # Even with passing metrics, an unapproved draft never runs live or produces PASS.
    cand, profile = _candidate_and_profile()
    draft_15b = proposed_direct_lpac_laptop_thresholds("qwen2.5:1.5b-instruct-q4_K_M")
    host = _sample_host(ollama_installed=True).model_copy(update={"ram_free_mib": 7000})
    runner = HwBenchmarkRunner(
        _DeterministicDriver(cold_ttft=3.0, warm_ttft=3.0, decode_tps=12.0, peak_ram_mib=1100),
        clock=lambda: NOW,
    )
    with pytest.raises(GatewayError, match="HW01_PREREQUISITE_MISSING"):
        runner.run(
            candidate=cand,
            local_profile=profile,
            host=host,
            run_mode="live_offline_ollama",
            local_net_01_passed=True,
            local_net_02_passed=True,
            thresholds=draft_15b,
        )
    rep = runner.run(
        candidate=cand,
        local_profile=profile,
        host=host,
        run_mode="calibration_offline_ollama",
        local_net_01_passed=True,
        local_net_02_passed=True,
        thresholds=draft_15b,
    )
    verdict = evaluate_hw01(rep, draft_15b, now=NOW)
    assert verdict.status == "NOT_VERIFIED"
