# ADR-0013: Provider-neutral coding-agent integration and execution boundary

Status: **Proposed for P3-04A Offline Boundary / P3-04B Real Qualification Pending Owner Approval**.
Date: 2026-12-21.
Supersedes: nothing. Extends [ADR-0011](0011-hardened-central-hybrid.md) and
[ADR-0012](0012-phase3-public-search-and-readonly-browser-boundary.md) without modifying
Phase 2 production restrictions, database schema (v3), or locked dependencies.

## 1. Context

AI-Assistant has completed core local/cloud hybrid coordination (P3-01C), offline retrieval
with layered prompt-injection protection (P3-02), and real Tavily free-tier research with
consented DeepSeek grounded synthesis (P3-03B). Before enabling specialist coding agents,
the application requires a provider-neutral architecture, portable discovery/provisioning
planning, strict execution boundaries, single-use owner approval binding, and independent
post-execution verification.

During **P3-04A**, **zero** real coding agents may be installed, authenticated, or invoked.
All real coding agents remain **blocked** until OS-enforced filesystem/secret isolation
(`AGENT-ISO-01`) and network/egress isolation (`AGENT-ISO-02`) are demonstrated in
disposable repositories during a separately approved **P3-04B** qualification.

## 2. Candidate Evaluation (Verified Official Interfaces)

Only officially documented CLI flags, authentication modes, and sandboxing capabilities
are evaluated below. No unsupported or invented parameters are assumed.

| Dimension | OpenAI Codex CLI (`codex`) | Google Gemini CLI (`gemini`) | Anthropic Claude Code (`claude`) | Google Antigravity CLI (`agy`) | Future Specialist Agents |
| --- | --- | --- | --- | --- | --- |
| Programmatic execution | `codex exec "<prompt>"` (non-interactive; `-o` / `--output-last-message <path>`, `--skip-git-repo-check`, `codex exec resume "<thread_id>"`) | `gemini -p "<prompt>"` / `--prompt` (stdin piping supported) | `claude -p "<prompt>"` / `--print` (exit code + stdin piping) | `agy -p "<prompt>"` / `--print` / `--prompt` (`stdout`/`stderr` split), `--continue` / `--conversation <id>`, Python SDK | Via `CodingAgentAdapter` protocol |
| Structured output | `--json` emits JSONL runtime event stream (`thread.started`, `thread_id`, message/tool telemetry) | `--output-format json` (`{response, stats, error}`) or `stream-json` | `--output-format text\|json\|stream-json` + `--json-schema '{...}'` | `--output-format text\|json\|stream-json`, `--input-format stream-json` | Typed `CodingTaskResult` / `ProposedFileChange` |
| Workspace restrictions | Explicit working repo + native Windows sandbox modes (`mxc`, `elevated`, `unelevated`) configured via `%USERPROFILE%\.codex\config.toml` | Container/sandbox flag `-s` / `GEMINI_SANDBOX=true` | App-level `--permission-mode` (`dontAsk`, `manual`, `acceptEdits`, `plan`, `auto`, `bypassPermissions`) & `--allowedTools` | No independent Windows OS workspace/network sandbox flags verified | `IsolatedWorkspaceGuard` + explicit `allowed_paths` |
| Authentication | ChatGPT subscription (`codex login`) **or** per-token `OPENAI_API_KEY` | Gemini Code Assist Standard/Enterprise or explicit Gemini API / Vertex key | Anthropic Pro/Max/Team/Enterprise subscription or Anthropic Console API key | Interactive local Google account sign-in (cached user credentials; fails closed in unauthenticated headless runs) | Isolated credential policy per adapter |
| Subscription / API cost | Fits existing OpenAI provider and `$27` monthly operational budget via pay-per-token `OPENAI_API_KEY` (no new subscription required) | Free personal Google logins shifted toward Antigravity; org plan or billed API key required | Adds a **4th** cloud vendor subscription/billing pipeline outside OpenAI/Gemini/DeepSeek | Tied to personal Antigravity account session; not governed by per-token SQLite ledger | Must declare `cost_limit_microusd` against ledger |
| Cancellation support | Subprocess termination via `WindowsJob` (`KILL_ON_JOB_CLOSE`) | Subprocess termination via `WindowsJob` | Subprocess termination via `WindowsJob` | Subprocess termination via `WindowsJob` | `cancel_event` + `WindowsJob` quiescence |
| Process & network isolation | Native Windows `mxc` sandbox backend without Docker, WSL, or admin elevation (still requires independent `AGENT-ISO-01`/`02` verification) | Sandbox relies on Docker/Podman containers (Docker deferred — no ADR) | App-level permission flags only; no native Windows kernel sandbox comparable to `mxc` | Cannot run in credential-scrubbed child env without sharing personal session | Default-deny; blocked until OS isolation passes |
| Windows compatibility | Native Windows distribution; no global Node/npm required | Requires Node/npm runtime (`@google/gemini-cli`) | Native/CLI distribution; weaker native Windows OS sandboxing | Installed locally alongside desktop app; interactive session coupling | Windows 11 x64 portable discovery |
| Installation requirements | Standalone binary; optional owner-approved install | Global Node/npm package | Vendor installer / CLI | Bundled/local interactive install | Explicit install plan; no silent elevation |

## 3. Decision

1. **Adopt a provider-neutral `CodingAgentAdapter` architecture (`src/ai_assistant/coding/`)**
   supporting strict capability states: `not_installed`, `detected`, `configured`,
   `evaluation_only`, `blocked`, and `qualified`. **Detection alone never grants execution
   permission.**
2. **Select OpenAI Codex CLI (`codex`) as the primary candidate for later P3-04B
   qualification** because it offers:
   - Native Windows process isolation (`mxc`) without requiring Docker, WSL, or admin
     elevation.
   - Deterministic non-interactive JSONL execution (`codex exec --json`).
   - Pay-per-token `OPENAI_API_KEY` support that maps directly onto our existing OpenAI
     provider governance and `$27` monthly operational ceiling (with `$3` protected
     reserve), avoiding a new mandatory vendor subscription.
   - Clean standalone Windows executable discovery without requiring a global Node/npm
     toolchain.
3. **Keep Gemini CLI, Claude Code, Antigravity CLI, and future specialist agents
   pluggable** through `CodingAgentAdapter`, with fail-closed
   `DisabledRealCodingAgentAdapter` instances in P3-04A.
4. **Enforce `R3` owner approval and independent post-execution verification** through
   the existing `TaskManager`, `ToolRegistry` (`boundary="coding_workspace"`), `Policy`,
   `ApprovalManager`, `Executor`, `Worker`, `ExecutionGate`, `ExecutionControl`
   (Emergency Stop), single-writer SQLite database, and `LedgerRecords` budget engine.
5. **Keep all real coding agents `blocked` throughout P3-04A.** Only the deterministic,
   clearly labeled `MockCodingAgentAdapter` (`simulated=True`,
   `capability_state="evaluation_only"`) executes inside disposable temporary repositories.

## 4. Application Policy Checks vs. OS-Enforced Isolation

P3-04A explicitly distinguishes **application-layer policy checks** (enforced in Python
today) from **OS-enforced kernel isolation** (required before any real coding agent runs):

| Security Control | Layer | P3-04A Status | Required for P3-04B Real Execution |
| --- | --- | --- | --- |
| Canonical path, `relative_path`, `.git`/`.env`/key blocklist | Application policy | Enforced (`IsolatedWorkspaceGuard`, `WindowsPathGuard`) | Supplementary to OS ACLs / sandbox |
| Symlink, junction, reparse-point, hardlink rejection | Application policy + NTFS handle checks | Enforced (pre- & post-snapshot) | Must hold against adversarial child process |
| Fixed executable allowlist & shell metacharacter rejection | Application policy | Enforced (`validate_command_spec`) | Enforced at spawn |
| Scrubbed minimal child env (strips all `_SECRET_ENV_KEYS`, `LOCAL_API_TOKEN`, proxy vars) | Application + `CreateProcessW` env block | Enforced (`build_minimal_child_env` + `WindowsJob`) | Re-verify under real CLI (`AGENT-ISO-01`) |
| Process-tree containment, timeout, cancellation & Emergency Stop | OS primitive (`WindowsJob` `KILL_ON_JOB_CLOSE`) | Enforced & verified with parent+grandchild fixture | Re-verify with real CLI tree |
| Single-use expiring `R3` approval bound to agent, task, workspace, revision, limits, cost | Application + SQLite atomic consumption | Enforced (`ApprovalManager` + `LedgerRecords`) | Mandatory |
| Independent diff/hash/mutation & test verification | Application + bounded subprocess | Enforced (`verify_coding_result`) | Mandatory |
| Prevention of arbitrary host filesystem reads outside disposable repo | **OS-enforced isolation (`AGENT-ISO-01`)** | **NOT verified for real CLIs (blocked)** | **Mandatory gate before P3-04B** |
| Prevention of unauthorized network egress (arbitrary endpoints, metadata IPs, proxies) | **OS-enforced isolation (`AGENT-ISO-02`)** | **NOT verified for real CLIs (blocked)** | **Mandatory gate before P3-04B** |
| Zero automatic Git commit, push, deploy, or owner-repo auto-apply | Application policy + contract literals | Enforced (`allow_git_mutations=False`, `allow_auto_apply=False`) | Mandatory |

## 5. Threat Model & Mitigations

- **Prompt injection via repository contents or agent output**: All agent summaries,
  diffs, and retrieved files are labeled `trust="untrusted"`. Model/agent output never
  authorizes tools, widens `allowed_paths`, bypasses approvals, or triggers network egress.
- **Workspace escape (symlink / NTFS junction / hardlink / `..`)**: `IsolatedWorkspaceGuard`
  and `snapshot_workspace` reject any symlink, Windows reparse point (`0x400`), hardlink
  (`st_nlink > 1`), UNC path, or mutation outside `allowed_paths` (including `.git/` and
  `.env`).
- **Secret exposure via environment or stdout**: `build_minimal_child_env` uses a strict
  allowlist stripping all keys in `local_isolation._SECRET_ENV_KEYS`, `_PROXY_ENV_KEYS`,
  `CODEX_API_KEY`, `CLAUDE_API_KEY`, `GITHUB_TOKEN`, `GH_TOKEN`, AWS keys, and any
  secret-like variable name or credential value. Instructions and outputs are scanned via
  `contains_credential` and fail closed.
- **Shell injection / arbitrary command execution**: `FORBIDDEN_EXECUTABLES` blocks
  `cmd.exe`, `powershell.exe`, `pwsh.exe`, `bash`, `sh`, `wsl.exe`, and script hosts.
  Commands use fixed validated absolute executables and validated argument arrays with zero
  shell interpolation.
- **Rogue background/grandchild processes**: `WindowsJob` assigns child processes
  atomically at `CreateProcessW` with `KILL_ON_JOB_CLOSE` (no breakaway). Timeout,
  cancellation, and Emergency Stop terminate the entire job and verify
  `active_count() == 0`.
- **Self-reported false success & silent mutation**: `verify_coding_result` ignores
  `agent_result.claimed_success`, re-hashes the entire workspace tree against the
  pre-execution snapshot, rejects unexpected or protected mutations, compares declared vs.
  actual diffs, and independently executes the approved bounded verification test command.
- **Unbounded spending**: `CodingAgentTools.evidence` and `_start` check
  `cost_limit_microusd <= LedgerRecords.balance(month).available` under the shared
  `$27` operational ceiling (`27_000_000` µUSD), preserving the `$3` protected reserve.
  Any agent reporting cost above its approved cap fails closed.

## 6. Deferred P3-04B Qualification Criteria

Real OpenAI Codex CLI qualification in **P3-04B** requires separate explicit owner
approval covering:

1. Passing `AGENT-ISO-01` (host filesystem & secret boundary verified against a real
   Windows `mxc` sandboxed invocation on a disposable synthetic repository).
2. Passing `AGENT-ISO-02` (outbound network egress restricted solely to the approved
   OpenAI endpoint; unauthorized loopback/LAN/metadata/internet hosts denied).
3. One bounded synthetic coding task with a disposable temp repository, explicit single-use
   approval, zero auto-apply, zero Git commit/push, and an explicit micro-USD spend cap
   well within the remaining `$27` monthly operational budget.
4. Independent verification of actual file changes, unified diff, test exit code,
   process-tree quiescence, and ledger settlement.
