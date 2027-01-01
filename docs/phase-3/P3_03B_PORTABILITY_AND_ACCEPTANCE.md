# AI-Assistant — Track A (Final Free Tavily Acceptance) & Track B (Portable Provisioning) Report

## 1. Executive Summary

- **Date**: 2026-12-21
- **Starting Branch / HEAD**: `feature/P2` @ `aa6cb7cb5c257a1a2a4d96aea2e321bf28f6491c` (`15` staged P3-03B-UI paths preserved untouched by this agent).
- **Ending HEAD**: `090f31361f3ce74d5683c79c44ba8d58faf38da9` (`Work on the phase P3` — external commit observed containing those 15 P3-03B-UI paths; this agent made zero Git commits/index edits). All Track B changes remain unstaged/untracked (`9` modified, `5` new, `0` staged).
- **Track A (Live Free-Tier Tavily PEP 695 UI Qualification)**: **PASS** — executed end-to-end through the real browser UI (`3.281s`, `1` search, `2` HTTPS requests incl. 1 redirect, `25,438` bytes extracted, `3` verified clickable `https://` citations rendered, `1` free Researcher credit settled, `$0.00` monetary spend, `0` PAYG, `0` paid LLM calls, `0` retries).
- **Optional Scope C (2-turn Real DeepSeek Browser UI Demo, `$0.005` cap)**: **NOT AUTHORIZED / NOT EXECUTED** (prepared in Section 3 below awaiting separate explicit approval).
- **Track B (Portable Installation & Hardware-Aware Provisioning)**: **PASS** — dynamic checkout/workspace path resolution, canonical Chromium discovery, read-only hardware detection & advisory recommendations, idempotent permission-gated provisioning engine with resumable staging, `scripts/Setup-AIAssistant.ps1`, launcher polish, and updated `README.md`.
- **Final Consolidated Offline Regression**: **`1,014 passed, 1 skipped, 0 failed`** (`381.52s`), Node browser tests **`14/14` passed**, Ruff/format/mypy (`102` source files)/PS 5.1 & PS 7 AST syntax/`uv lock --check --offline` (`93` packages) all **PASS**.
- **Dependencies / DB Migrations / Monetary Spend**: **Zero** new dependencies, **zero** DB schema migrations (stays `v3`), **`$0.00`** monetary expenditure (`settled_2026_12 = 965` micro-USD, `0` holds, port `8000` free).

---

## 2. Track A — Real-World Free-Tier Tavily UI Qualification Evidence

Executed against the **untouched baseline** prior to any Track B edits (`run_track_a_tavily.py`).

- **Pre-dispatch `GET https://api.tavily.com/usage` (`0` credits)**:
  - Audit seq `204` (`2026-12-21T05:43:23.514425Z`): `plan: Researcher`, `plan_usage: 2/1000`, `remaining: 998`, `paygo_limit: 0`, `paygo_usage: 0`, `eligible: 1`.
- **Fresh Single-Use Authorization & Execution**:
  - Query: `PEP 695 type parameter syntax Python`
  - Domain filter: `peps.python.org, docs.python.org`
  - Allowed origins: `https://docs.python.org, https://peps.python.org`
  - Approval ref (seq `205`–`206`): `482c04df-3188-478a-9c31-8e71ac57dc69` (freshly registered & single-use consumed)
  - Bounds: `1` basic search, `<= 2` static HTTPS requests incl. redirects, `0` retries, `0` fallback, `60s` deadline, `$0.00` spend, offline `mock` synthesis.
- **Measured Results**:
  - Startup: `4.546s` (PID `22320`, idle `101.36 MB` WS / `83.70 MB` private / `2.859s` CPU)
  - Pairing: `0.422s`
  - End-to-end research latency: **`3.281s`**
  - UI notice: **`Research complete: 3 source(s), 1 free credit(s), 2 HTTPS req, $0.00 spend.`**
  - Tavily UI counter updated live: `Researcher · 3/1000 used (997 remaining) · PAYG off ($0.00) · eligible`
  - Single-use consent checkbox auto-unchecked: **`true`**
  - Server metrics after work: `113.20 MB` WS / `92.09 MB` private / `3.750s` CPU
  - Graceful shutdown: **`0.469s`** (port `8000` free)
- **Verified Citations & Content Extraction**:
  - `[src-1] external_public_browser` → `https://peps.python.org/pep-0695/` (`SHA-256 eca0fe12f618 · lines 1-35`)
  - `[src-2] external_public_search` → `https://peps.python.org/pep-0695#scoping-behavior` (`SHA-256 a8a0827fb0c9 · lines 1-12`)
  - `[src-3] external_public_search` → `https://docs.python.org/fr/3.14/whatsnew/3.12.html` (`SHA-256 4be34772b1f5 · lines 1-9`)
  - `Fetched HTTPS page` → `PEP 695 – Type Parameter Syntax | peps.python.org` (`25,438` bytes, `text/html`, `SHA-256 a84bf5ee2128`)
  - Audit trail (`204`–`210`): `tavily_account_verified`, `live_research_auth_registered`, `live_research_auth_consumed`, `research_search_completed` (`results:3`), `retrieval_matched` (`excerpts:3, signals:0`), `research_completed` (`status:answered, fetched:1, skipped:2, citations:3`), `live_research_run_completed` (`search_req:1, https_req:2, credits_settled:1, credits_uncertain:0, bytes:25438, micro_usd:0`).
  - Minor UX observation: `[src-1]` (`external_public_browser`) falls back to the honest provenance label `browser/peps.python.org (lines 1-35)` because `BrowserRetrievalSource` excerpts aren't currently mapped back by `excerpt_sha256` inside `services.py`. No data was fabricated; acceptable polish for a future UI iteration.
- **Sanitized Screenshot (visually inspected — zero secrets/tokens/pairing codes)**:
  - [04_live_tavily_research_citations.png](file:///D:/AI-Assistant/artifacts/p3-03b-ui-acceptance/04_live_tavily_research_citations.png)
  - Previous Scope B screenshots remain preserved: [01_offline_chat_workspace_retrieval.png](file:///D:/AI-Assistant/artifacts/p3-03b-ui-acceptance/01_offline_chat_workspace_retrieval.png), [02_emergency_stop_latch.png](file:///D:/AI-Assistant/artifacts/p3-03b-ui-acceptance/02_emergency_stop_latch.png), [03_live_provider_budget_verified_tavily.png](file:///D:/AI-Assistant/artifacts/p3-03b-ui-acceptance/03_live_provider_budget_verified_tavily.png).

---

## 3. Optional Scope C — Prepared Real DeepSeek UI Demonstration (NOT EXECUTED)

Awaiting separate explicit owner approval (and temporary local edit `ENABLE_LIVE_CHAT=true` in `.env`, then restored to `false`):
- **Profile**: `deepseek-flash-nonthinking-2026-12` (`https://api.deepseek.com`, thinking disabled)
- **Bounds**: max `2` requests (Turn 1 synthetic question + Turn 2 follow-up with `include_history=true`), `2,048` input / `512` output tokens per request, `0` retries, `60s` whole-run deadline, **`$0.005`** (`5,000` micro-USD) ceiling, synthetic public text only, explicit per-turn UI consent.
- **Measurements planned**: TTFT (first SSE `text_delta`), total latency, answer quality, context continuity, server CPU/RAM, SQLite ledger settlement & holds, and sanitized screenshot.
- **Current status**: **0 requests executed.**

---

## 4. Track B — Portable Installation Architecture

- **Dynamic checkout paths** ([config.py](file:///D:/AI-Assistant/src/ai_assistant/config.py)): `_default_project_root()` resolves the active checkout dynamically (`Path(__file__).absolute().parents[2]` when `pyproject.toml` is present). Added frozen `ProjectPaths` + `resolve_project_paths()` for `project_root`, `workspace_root`, `isolated_repository`, `data_dir`, `database_path`, `backups_dir`, `logs_dir`, `artifacts_dir`, `vendor_dir`, `models_dir`, `credentials_dir`, and `temp_dir`. `Settings.validate_boundary()` now accepts validated canonical fixed-drive `<root>\workspace` + `<root>\workspace\demo-project` pairs (including spaces) while still rejecting system dirs, drive roots, dot segments, reserved names, and mismatched repos.
- **Browser discovery** ([browser_adapter.py](file:///D:/AI-Assistant/src/ai_assistant/retrieval/browser_adapter.py)): Added `discover_chromium_browser()` checking canonical non-symlink Chrome/Edge locations without relying on cwd/PATH hijacking.
- **Hardware detection** ([hardware.py](file:///D:/AI-Assistant/src/ai_assistant/runtime/hardware.py)): Read-only detection of OS/build, arch, logical CPU cores, RAM (`GlobalMemoryStatusEx`), disk space, privilege level, best-effort GPU/VRAM via fixed CIM query, installed local models, and optional runtimes. Advisory tiers: `unsupported`, `cloud_lightweight`, `local_eval_capable`, `local_standard_capable` — **always** sets `commissioning_required=True`.
- **Idempotent provisioning engine** ([provisioning.py](file:///D:/AI-Assistant/src/ai_assistant/runtime/provisioning.py)): Reuses `ARTIFACT_PINS` matching `scripts/provision_runtime.py`. Supports `core`, `cloud`, `local`, `voice`, `browser`, and deferred `coding-agent`. Checks disk margin (`+256 MiB`), write permissions, partial/interrupted staging (`<root>\.setup-staging\state.json`), and SHA-256 verification for `--approved-kit` restores. Never silently installs, elevates, modifies `.env`, or overwrites `data/assistant.db`.
- **PowerShell entry point** ([Setup-AIAssistant.ps1](file:///D:/AI-Assistant/scripts/Setup-AIAssistant.ps1)): PS 5.1 & PS 7 compatible; supports `-Mode Plan` (read-only default) and `-Mode Install` (explicit `Yes` prompt or `-ApprovePlan`), fresh-checkout bootstrap (when `.venv` does not exist yet), `-Offline`, `-ApprovedKit`, `-Json`, and ephemeral-token readiness smoke test (`python -m ai_assistant`).
- **Launcher polish**: Added `STORAGE_SECURITY_FAILED` handling to `Start-LocalAssistant.ps1` and actionable `Setup-AIAssistant.ps1 -Mode Plan` guidance on missing `.venv` Python across `Start-LocalAssistant.ps1`, `Start-LiveAssistant.ps1`, and `Start-UnifiedAssistant.ps1`.
- **Reference config & docs**: Updated [.env.example](file:///D:/AI-Assistant/.env.example) and [README.md](file:///D:/AI-Assistant/README.md).

---

## 5. Exact Setup, Hardware Check & Launch Commands

```powershell
# Read-only hardware & installation plan (zero changes)
.\scripts\Setup-AIAssistant.ps1 -Mode Plan
.\scripts\Setup-AIAssistant.ps1 -Mode Plan -Capabilities core,cloud,browser

# Permission-gated idempotent install (prompts for 'Yes')
.\scripts\Setup-AIAssistant.ps1 -Mode Install

# Read-only hardware detection
.\.venv\Scripts\python.exe -m ai_assistant.runtime.hardware

# Portable launch commands (any canonical fixed-drive checkout)
.\scripts\Start-LocalAssistant.ps1 -ProjectRoot "$PWD" -DatabaseUrl sqlite:///./data/assistant.db
.\scripts\Start-LiveAssistant.ps1 -EnvFile "$PWD\.env"
.\scripts\Start-UnifiedAssistant.ps1 -EnvFile "$PWD\.env"
```

---

## 6. Actual Machine Hardware & Setup Plan Output

Ran `scripts\Setup-AIAssistant.ps1 -Mode Plan -Capabilities core,cloud,local,browser,voice,coding-agent` and `python -m ai_assistant.runtime.hardware`:
- **OS / Arch**: `Windows` build `26300`, `amd64` (`supported=True`)
- **CPU / RAM**: `8` logical cores | `16,190 MiB` total / `3,563 MiB` free
- **Disk (`D:\`)**: `75,321 MiB` free / `263,105 MiB` total
- **GPU**: `Intel(R) UHD Graphics 620 [igpu]` (no discrete GPU)
- **Recommended Tier**: `local_eval_capable` → `cloud_plus_lightweight_local_eval_when_commissioned` (`threads=4`, `mem=2048 MiB`, `commissioning_required=True`)
- **Plan**: `Changes required: 1` (`create_dir logs`), `Est. download: 0 MB`, `Est. disk: 1 MB`, `Elevation required: False`, `venv-sync` skipped as compatible, `coding-agent` reported as deferred.

---

## 7. Verification, Idempotence & Compatibility Tests

- **Supported environment tested**: This Windows 11 x64 laptop (PS 5.1 & PS 7). **Explicit limitation**: No clean secondary Windows VM or second physical computer was available; multi-hardware and fresh-checkout scenarios were verified via isolated `tmp_path` fixtures (including paths with spaces) and injected hardware probes.
- **Scenarios verified** ([test_portability_provisioning.py](file:///D:/AI-Assistant/tests/integration/test_portability_provisioning.py), **`9/9` passed** in `14.39s`): fresh checkout, repeated idempotent planning (`changes_required=0`), compatible deps skipped, missing `uv`, incompatible Python `3.11.9`, permission denied, insufficient disk space, interrupted setup recovery + `.env`/`assistant.db` preservation, offline `--offline` flag & `0 MB` download, paths with spaces on alternate drives, no GPU / low-RAM / high-RAM+discrete-GPU recommendations, optional capabilities omitted, bad approved-kit SHA-256 rejection, and **PS 5.1 & PS 7 AST syntax validation across ALL `scripts\*.ps1` + real `-Mode Plan -Json`**.
- **Final static & lock checks**:
  - `ruff check src tests`: **All checks passed!**
  - `ruff format --check src tests`: **158 files already formatted**
  - `mypy src`: **Success: no issues found in 102 source files**
  - `uv lock --check --offline`: **Resolved 93 packages in 2ms**
  - `node --test tests/unit/voice_browser.test.cjs`: **14/14 passed** (`188.28ms`)
- **Final consolidated offline regression** (`$env:P104_RUN_BROWSER_FIXTURE='1'; pytest -q tests --ignore=tests/integration/test_authenticated_fixture.py`): **`1,014 passed, 1 skipped, 0 failed`** in `381.52s` (`6m 21s`).

---

## 8. Supported Platforms, Blockers & Readiness for P3-04

- **Supported OS/Shell**: Windows 11 x64 (build `22000+`, `AMD64`), PowerShell 5.1 or PowerShell 7. macOS, Linux, and Windows ARM are **not** supported or verified.
- **Remaining security / commissioning blockers**: Direct (`llama.cpp`) and legacy Ollama LPAC production commissioning, Chromium OS-level isolation (fixture-only), physical voice (`VOICE-02`), and clean-VM / second-PC end-to-end installation testing.
- **Expenditure**: **`$0.00`** monetary spend (`1` free Tavily credit used in Track A; `997/1000` remaining).
- **Readiness for P3-04**: **Ready** after owner review of this report and optional decision on **Scope C** (`$0.005` DeepSeek UI demo). Do not begin P3-04 until recorded.
