# P3-04A Acceptance Report — Provider-Neutral Coding-Agent Architecture, Contracts & Offline Verification

## 1. Executive Summary & Verified Baseline

- **Date**: 2026-12-21
- **Branch / HEAD**: `feature/P2` @ `cb8a434ce5b544662ac64cddfd780086811163f6`
- **Git Index State**: All **14** pre-existing staged P3-03B paths remain **staged and untouched** (`A  `/`M  `). Zero commits, pushes, resets, or index edits were performed.
- **Database State**: `D:\AI-Assistant\data\assistant.db` remains at schema **v3** (`PRAGMA user_version = 3`), `2026-12` settled spend **`1,570` µUSD (`$0.001570`)**, **`0`** open holds, `system_control = (0, 4, 0, 0)`. **`$0.00` spent during P3-04A.**
- **Dependencies / Migrations**: **Zero** new dependencies (`uv lock --check --offline`: `93` packages), **zero** database migrations.
- **Port 8000**: Confirmed **free**.
- **Real Coding-Agent Execution**: **ZERO** real coding agents (`codex`, `gemini`, `claude`, `agy`) were installed, authenticated, or invoked during P3-04A. All real coding agents remain **`blocked`** pending OS-enforced isolation (`AGENT-ISO-01`, `AGENT-ISO-02`).
- **Overall P3-04A Disposition**: **PASS (Offline Engineering & Verification)** — ready for owner review and separate authorization of **P3-04B**. *(See Section 8 for one unrelated pre-existing timing flake in `test_ui_retrieval_research.py`.)*

---

## 2. Architectural Decision (ADR-0013)

See [ADR-0013](../adr/0013-phase3-coding-agent-integration-boundary.md) for the full comparison across officially documented CLI surfaces (no invented flags):

| Candidate | Programmatic CLI / Output | Windows Sandbox / Isolation | Auth & Budget Fit | P3-04A Status |
| --- | --- | --- | --- | --- |
| **OpenAI Codex CLI (`codex`)** | `codex exec "<prompt>" --json` (JSONL) | Native Windows `mxc` backend (no Docker/WSL/admin required) | Subscription or pay-per-token `OPENAI_API_KEY` mapped to existing `$27` ledger | **Selected P3-04B candidate** (`blocked` in P3-04A) |
| **Google Gemini CLI (`gemini`)** | `gemini -p "<prompt>" --output-format json\|stream-json` | Container/Docker/Podman (`-s` / `GEMINI_SANDBOX=true`) | Org plan or API/Vertex key; requires Node/npm | Pluggable (`blocked`) |
| **Anthropic Claude Code (`claude`)** | `claude -p "<prompt>" --output-format stream-json --json-schema` | App-level permission flags only (no native Windows kernel sandbox) | Adds 4th cloud vendor/billing pipeline | Pluggable (`blocked`) |
| **Google Antigravity CLI (`agy`)** | `agy -p "<prompt>" --output-format json\|stream-json` & SDK | Coupled to interactive local user credentials | Personal session; fails scrubbed headless isolation | Pluggable (`blocked`) |
| **Future specialist agents** | `CodingAgentAdapter` protocol | Default-deny until OS isolation passes | Bound to `cost_limit_microusd` | Pluggable (`not_installed` / `blocked`) |

---

## 3. Implemented Contracts & Capability States

New strictly typed package: [`src/ai_assistant/coding/`](file:///D:/AI-Assistant/src/ai_assistant/coding/__init__.py)

- **[`contracts.py`](file:///D:/AI-Assistant/src/ai_assistant/coding/contracts.py)**:
  - `CodingAgentAdapter` protocol, `CodingAgentCapabilities`, `CodingAgentDiscovery`, `CodingExecutionPolicy`, `CodingApprovalBinding`, `CodingTaskRequest`, `ProposedFileChange`, `CodingExecutionTelemetry`, `CodingVerificationResult`, `CodingTaskResult`, `CodingAgentError`.
  - Capability states: `not_installed`, `detected`, `configured`, `evaluation_only`, `blocked`, `qualified`.
  - Enforced via Pydantic validators: **detection alone never sets `execution_permitted=True`**; real agents cannot reach `qualified` without `os_isolation_verified=True`; simulated fixtures can never report `qualified`.
  - `DisabledRealCodingAgentAdapter` fails closed with `AGENT_ISO_UNCOMMISSIONED` for `codex`, `gemini_cli`, `claude_code`, and `antigravity`.
  - `CodingExecutionPolicy` pins `allow_git_mutations=False`, `allow_auto_apply=False`, and `allow_shell_interpolation=False` as literal `False`.
  - All `allowed_paths` and `ProposedFileChange.path` entries are validated via `relative_path()` (converting `Denied` to `ValueError` for clean Pydantic `ValidationError` reporting).
  - All agent outputs and diffs carry `trust="untrusted"`.

---

## 4. Portable Discovery & Provisioning Integration

- **[`discovery.py`](file:///D:/AI-Assistant/src/ai_assistant/coding/discovery.py)** + **[`provisioning.py`](file:///D:/AI-Assistant/src/ai_assistant/runtime/provisioning.py)**:
  - Dynamic Windows discovery via `SHGetFolderPathW` (`ProgramFiles`, `ProgramFiles(x86)`, `LocalAppData`, `AppData\npm`) and validated `PATH` entries — zero hardcoded usernames, drive letters, or development directories; full support for paths containing spaces.
  - `validate_agent_executable()` rejects relative paths, UNC/network paths, `..` traversal, non-fixed drives, symlinks/reparse points on the binary or any ancestor, non-regular/oversized/empty files, and CWD hijacking, and computes SHA-256.
  - Live `--version` binary probing is disabled by default in P3-04A (injectable `probe_version` supported for tests).
  - `inspect_environment()` integrates `discover_coding_agents()` / `build_coding_agent_install_plan()` (optional injectable `coding_agent_probe`):
    - Omitted (`status="not_selected"`) when `coding-agent` is not requested.
    - Skips already-installed trusted agents idempotently (`action="skip_compatible"`).
    - Emits explicit manual prerequisite / approval-gated plan entries with download MB, disk MB, destination, and `requires_admin=False` for missing agents — never auto-installs global packages or elevates privileges.
    - Preserves `.env` and `assistant.db` untouched.
    - Keeps device-specific hardware/performance recommendations (`SetupPlan.recommendation`) separate from application compatibility.

---

## 5. Secure Execution Boundary: Application Policy vs. OS-Enforced Isolation

Implemented in [`boundary.py`](file:///D:/AI-Assistant/src/ai_assistant/coding/boundary.py):

| Control | Layer | P3-04A Status |
| --- | --- | --- |
| Canonical path, private blocklist (`.git`, `.env`, keys, `.ssh`, `.codex`, `.agents`) | Application policy | Enforced (`IsolatedWorkspaceGuard`, `WindowsPathGuard`) |
| Symlink, NTFS directory junction (`0x400`), and hardlink (`st_nlink > 1`) rejection | Application + NTFS handle check | Enforced & verified via real NTFS fixtures |
| Fixed executable allowlist & shell/metacharacter denial (`cmd`, `powershell`, `pwsh`, `bash`, `|`, `&`, `;`, `$(`, `..`) | Application policy | Enforced (`validate_command_spec`) |
| Minimal allowlisted child env (strips `_SECRET_ENV_KEYS`, `_PROXY_ENV_KEYS`, `CODEX_API_KEY`, `CLAUDE_API_KEY`, `GITHUB_TOKEN`, `COMSPEC`, `PSMODULEPATH`, etc.) | Application + `CreateProcessW` env block | Enforced & verified via real child Python subprocess |
| Process-tree containment, timeout, cancellation & Emergency Stop | OS primitive (`WindowsJob`, `KILL_ON_JOB_CLOSE`) | Enforced & verified via real parent+grandchild PID check |
| Host filesystem read isolation against real arbitrary CLIs | **OS-enforced (`AGENT-ISO-01`)** | **Uncommissioned — real agents blocked** |
| Outbound network egress isolation against real arbitrary CLIs | **OS-enforced (`AGENT-ISO-02`)** | **Uncommissioned — real agents blocked** |

---

## 6. Approval Workflow, Budget Enforcement & Independent Verification

Implemented across [`verification.py`](file:///D:/AI-Assistant/src/ai_assistant/coding/verification.py), [`fixture.py`](file:///D:/AI-Assistant/src/ai_assistant/coding/fixture.py), [`registry.py`](file:///D:/AI-Assistant/src/ai_assistant/tools/registry.py), and [`approvals.py`](file:///D:/AI-Assistant/src/ai_assistant/tools/approvals.py):

- Added `"coding_workspace"` to `Boundary` in [`registry.py`](file:///D:/AI-Assistant/src/ai_assistant/tools/registry.py) (backward-compatible).
- Registered `R3` tool `coding_execute_task` (matches `ToolProposal.name` pattern `^[A-Za-z][A-Za-z0-9_]{0,63}$`), using strictly JSON-canonical (no floats) `CodingTaskToolArgs` and `CodingTaskToolOutput` (`list[...]` fields so `ToolSchema`'s `strict=True` accepts JSON-decoded lists cleanly).
- **Transactional evidence fix (discovered during testing)**: Added optional backward-compatible `transactional_evidence` on `ApprovalManager` (`src/ai_assistant/tools/approvals.py`) so `CodingAgentTools.evidence_in()` reads `LedgerRecords(connection).balance(month).available` directly on the active writer transaction — preventing single-threaded in-memory SQLite deadlock and ensuring transactional accuracy on file-backed DBs.
- Single-use expiring `R3` approval binds agent identity & version, exact task digest, workspace identity, repository revision, permitted actions, `allowed_paths`, network permission, timeout, output limit, and `cost_limit_microusd`.
- Pre-approval and single-snapshot pre-execution (`_start`) checks enforce the shared **`$27` operational ceiling (`27_000_000` µUSD)** and **`$3` protected reserve**, plus durable Emergency Stop latch (`STOP_ACTIVE` / `StopActive`).
- **Independent verification (`verify_coding_result`)** never trusts `agent_result.claimed_success`:
  - Re-snapshots the workspace directly from disk and detects symlinks/junctions/hardlinks, protected `.git`/`.env` mutations (`escape_detected=True`), unexpected mutations outside `allowed_paths`, secret leaks in summaries/diffs, and declared-vs-actual SHA-256 mismatches.
  - Executes approved bounded verification tests via `run_bounded_process` (`WindowsJob` + scrubbed env) and verifies real exit code (`0`) and process-tree quiescence.
  - Never auto-applies changes to the owner's real project.
- **Simulated vs. real distinction**: `MockCodingAgentAdapter` (`agent_id="mock_fixture"`, `simulated=True`, `capability_state="evaluation_only"`) exercises the real application contracts, approval workflow, orchestration, NTFS checks, `WindowsJob` cleanup, and independent unittest verification in disposable temporary repositories. It is **not** real specialist-agent qualification.

---

## 7. Exact Changed Files

### New P3-04A Files (Untracked)
- [`docs/adr/0013-phase3-coding-agent-integration-boundary.md`](file:///D:/AI-Assistant/docs/adr/0013-phase3-coding-agent-integration-boundary.md)
- [`docs/phase-3/P3_04A_ACCEPTANCE.md`](file:///D:/AI-Assistant/docs/phase-3/P3_04A_ACCEPTANCE.md)
- [`src/ai_assistant/coding/__init__.py`](file:///D:/AI-Assistant/src/ai_assistant/coding/__init__.py)
- [`src/ai_assistant/coding/contracts.py`](file:///D:/AI-Assistant/src/ai_assistant/coding/contracts.py)
- [`src/ai_assistant/coding/discovery.py`](file:///D:/AI-Assistant/src/ai_assistant/coding/discovery.py)
- [`src/ai_assistant/coding/boundary.py`](file:///D:/AI-Assistant/src/ai_assistant/coding/boundary.py)
- [`src/ai_assistant/coding/verification.py`](file:///D:/AI-Assistant/src/ai_assistant/coding/verification.py)
- [`src/ai_assistant/coding/fixture.py`](file:///D:/AI-Assistant/src/ai_assistant/coding/fixture.py)
- [`tests/integration/test_coding_agent_p304a.py`](file:///D:/AI-Assistant/tests/integration/test_coding_agent_p304a.py)

### Modified P3-04A Files (Unstaged)
- [`src/ai_assistant/tools/registry.py`](file:///D:/AI-Assistant/src/ai_assistant/tools/registry.py) *(added `"coding_workspace"` to `Boundary`)*
- [`src/ai_assistant/tools/approvals.py`](file:///D:/AI-Assistant/src/ai_assistant/tools/approvals.py) *(added optional backward-compatible `transactional_evidence`)*
- [`src/ai_assistant/runtime/provisioning.py`](file:///D:/AI-Assistant/src/ai_assistant/runtime/provisioning.py) *(integrated portable coding-agent discovery & install planning)*
- [`tests/integration/test_portability_provisioning.py`](file:///D:/AI-Assistant/tests/integration/test_portability_provisioning.py) *(asserted `"coding-agent": "not_selected"` in core-only plans)*
- [`docs/08_ROADMAP_AND_GATES.md`](file:///D:/AI-Assistant/docs/08_ROADMAP_AND_GATES.md) *(recorded P3-04A status while preserving historical sections)*

### Preserved Pre-Existing Staged P3-03B Paths (14 — Untouched)
`docs/phase-3/FINAL_PRACTICAL_APPLICATION_ACCEPTANCE.md`, `docs/phase-3/P3_03B_GROUNDED_SYNTHESIS_ACCEPTANCE.md`, `src/ai_assistant/api/{app,schemas,services}.py`, `src/ai_assistant/api/web/{chat.css,chat.js,index.html}`, `src/ai_assistant/retrieval/{contracts,orchestrator,research,search}.py`, `tests/integration/test_research_synthesis.py`, `tests/unit/voice_browser.test.cjs`.

---

## 8. Verification Results & Durations

| Command / Check | Result | Duration |
| --- | --- | --- |
| `.\.venv\Scripts\python.exe -m pytest -q tests/integration/test_coding_agent_p304a.py tests/integration/test_portability_provisioning.py` | **`24 passed, 0 failed`** (`15` new P3-04A + `9` portability) | `45.50s` |
| `.\.venv\Scripts\python.exe -m ruff check src tests` | **`All checks passed!`** (exit `0`) | `< 10s` |
| `.\.venv\Scripts\python.exe -m ruff format --check src tests` | **`166 files already formatted`** (exit `0`) | `< 10s` |
| `.\.venv\Scripts\python.exe -m mypy src` | **`Success: no issues found in 108 source files`** (exit `0`) | `< 10s` |
| `node --test tests/unit/voice_browser.test.cjs` | **`16/16 passed`** (exit `0`) | `816.04ms` |
| `uv lock --check --offline --cache-dir D:\AI-Assistant\artifacts\p3-01c-uv-cache` | **`Resolved 93 packages`** (exit `0`) | `47ms` |
| `$env:P104_RUN_BROWSER_FIXTURE='1'; .\.venv\Scripts\python.exe -m pytest -q tests --ignore=tests/integration/test_authenticated_fixture.py` | **`1,035 passed, 1 skipped, 1 failed`** *(see note below)* | `780.27s` |

### Note on Single Unrelated Regression Failure
- Failed test: `tests/integration/test_ui_retrieval_research.py::test_browser_ui_modes_citations_budget_and_emergency_stop` (reproduced in isolation: `1 failed in 20.67s`).
- Root cause (confirmed read-only): line `682` calls `wait_for("Boolean(document.getElementById('code'))")` and immediately calls `#pair-form.requestSubmit()` before `document.readyState === 'complete'` (before `chat.js` attaches its `submit` listener). By contrast, `tests/integration/test_research_synthesis.py:789` waits for `document.readyState === 'complete'` and **passed** in the same consolidated run.
- Neither `test_ui_retrieval_research.py` nor any of the 14 staged P3-03B UI files was modified by P3-04A. Recommend adding `document.readyState === 'complete' &&` to line `682` in a separate UI cleanup change.

---

## 9. Configuration & Usage Instructions

Read-only portable discovery plan including coding agents (zero installs, zero elevation, zero binary invocation):

```powershell
.\scripts\Setup-AIAssistant.ps1 -Mode Plan -Capabilities core,coding-agent -Json
```

Programmatic offline fixture usage (`simulated=True`):

```python
from ai_assistant.coding import (
    CODING_AGENT_TOOLS,
    CodingAgentTools,
    MockCodingAgentAdapter,
)
from ai_assistant.tools.approvals import ApprovalManager
from ai_assistant.tools.policy import Policy
from ai_assistant.tools.registry import PHASE_ONE

registry = PHASE_ONE.extended(CODING_AGENT_TOOLS)
policy = Policy(registry)
# Wire ApprovalManager(..., transactional_evidence=coding_tools.evidence_in)
```

---

## 10. Security Limitations & Uncommissioned Gates

1. **`AGENT-ISO-01` (OS filesystem & secret isolation)**: Not yet verified against a real coding-agent binary. All real adapters remain `blocked`.
2. **`AGENT-ISO-02` (OS network/egress isolation)**: Not yet verified against a real coding-agent binary. All real adapters remain `blocked`.
3. **Unchanged Phase 2 / Phase 3 restrictions**: Direct (`llama.cpp`) and Ollama LPAC commissioning, Chromium public OS isolation (fixture-only), physical voice (`VOICE-02`), native desktop mutation, and clean secondary Windows VM install verification remain gated.
4. **No live coding-agent API calls**: No credentials accessed, no `.env` changes, `$0.00` spent.

---

## 11. Proposed Minimal P3-04B Qualification Scope (Pending Separate Owner Approval)

Do **not** begin P3-04B without explicit owner authorization:

1. **Candidate**: OpenAI Codex CLI (`codex`), owner-approved manual installation (no silent download/elevation).
2. **Pre-qualification OS isolation probes**:
   - **`AGENT-ISO-01`**: Confirm native Windows `mxc` sandbox prevents a synthetic adversarial probe from reading files outside the disposable repo or accessing secrets/credentials.
   - **`AGENT-ISO-02`**: Confirm outbound network egress is restricted solely to the approved OpenAI endpoint (denying loopback, LAN, metadata IPs, and arbitrary hosts).
3. **Bounded single-task qualification**:
   - One disposable synthetic temporary repository (`calc.py` bug fix + `test_calc.py`).
   - Single-use expiring `R3` owner approval, zero auto-apply, zero Git commit/push, zero automatic retries/fallback.
   - Explicit micro-USD spend cap (e.g., `<= $0.05` inside the remaining `$26.998430` monthly operational ceiling; `$3.00` protected reserve untouched).
   - Independent diff/hash/mutation verification, real `unittest` run, `WindowsJob` quiescence check, and ledger settlement.
