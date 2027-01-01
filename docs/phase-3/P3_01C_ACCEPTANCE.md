# P3-01C — hybrid coordination and credential boundary

Baseline: clean `feature/P2`, HEAD
`19d9376f03e344d979e550311852bec9c3dd2654`. Scope authorized by the owner on
2026-12-20: ADR-0011 **Alternative A**, implementation and bounded offline verification.
P3-01A and P3-01B are accepted historical evidence; their live approvals are consumed.
No additional paid requests are authorized or dispatched in P3-01C.

**Final disposition: PASS for P3-01C engineering and bounded offline verification.**
Single consolidated regression: **919 passed, 1 skipped in 369.48s (6m09s)**.
This does not commission blocked production capabilities or authorize P3-02.

## Implementation disposition

| Gap | Implemented behavior |
| --- | --- |
| Shared inference gate | All local adapters and mock/cloud gateway calls own the same non-queued slot in ExecutionGate. Competing cloud calls return `INFERENCE_BUSY` before reservations/HTTP; local calls retain `LOCAL_BUSY`. Stop ordering uses the existing lock and durable latch. Cancellation, exceptions, drain completion and shutdown release the slot; uncertain paid outcomes retain durable holds. |
| Credential containment | The central gateway keeps SecretStr references to all configured OpenAI/Gemini/DeepSeek keys and LOCAL_API_TOKEN, regardless of selected provider. Exact values are rejected from model context, payloads and unauthorized headers; streamed prefixes are held back across chunks; responses, proposals and request IDs are checked. DeepSeek joins protected child-environment classifications. Minimal environments remain supplementary to OS isolation. |
| Deterministic routing | Actual conversation generation calls the existing router after server-validated selection and consent. Selected identity must equal routed identity; Direct requires verified runtime eligibility. No model failure, missing runtime or invalid consent triggers fallback or escalation. |
| Capability discovery | Direct and Ollama are enumerated independently. Same-named models carry provider identity and cannot mask each other's readiness. API/UI distinguish detected, configured, evaluation-only, blocked and commissioned. Cloud discovery also checks current reviewed pricing. Production Direct denial remains authoritative. |
| Context privacy | Full completed eligible history is used or rejected at the explicit bound; no oldest-message truncation. The owner can visibly choose only the current cloud message, or start a new conversation. That choice binds one-use consent and idempotency alongside destination/model, revision, message IDs and content digests. Sensitive/restricted history is denied before cloud dispatch. |

[Accepted ADR-0011](../adr/0011-hardened-central-hybrid.md) retains the central
FastAPI process, ModelGateway, policy engine and single SQLite writer. No resident
Python daemon, infrastructure or dependency was introduced. Schema remains v3;
context-selection identity is added to the existing intake fingerprint only when
message-only selection is explicit, preserving historical full-context fingerprints.
No owner database, protected credentials, installed policy or commissioning receipt
was read or modified for verification. Tests use synthetic settings and disposable DBs.

## Process and credential isolation evidence

The native fixture `native/local-boundary-probe/main.cpp` is built using the
existing LLVM/MinGW toolchain, only into a disposable test directory. It opens
handles without reading credential contents or process memory. It never accesses
the owner's `.env`. Control and LPAC child receive the same minimal environment.

| Actual Windows probe | Unrestricted control | Zero-capability LPAC child |
| --- | --- | --- |
| Open fresh synthetic credential file outside worker grants | Allowed, error 0 | Denied, error 5 |
| Open parent with PROCESS_VM_READ | Allowed, error 0 | Denied, error 5 |
| Open parent with PROCESS_DUP_HANDLE | Allowed, error 0 | Denied, error 5 |
| Open parent with PROCESS_VM_WRITE / PROCESS_VM_OPERATION | Allowed, error 0 | Denied, error 5 |
| Cloud keys / LOCAL_API_TOKEN in child environment | Absent | Absent |

This bounded probe uses the existing WindowsLpac suspended-token/child restriction,
explicit inherited-handle and kill-on-close Job path. It is **not** a production
identity enrollment or formal Direct hardware qualification. Real Direct still
requires its immutable artifacts, per-launch checks and original admission rules.

Existing Ollama network-only WFP receipts cannot establish file/parent-process
denial. Such real dispatch remains unavailable even for an offline central process,
whose owner token also needs protection. An explicit hybrid provider ID, responding
loopback port or known model file is not an isolation attestation. Offline injected
Ollama transports remain available solely in the existing test profile. A real
isolated Ollama boundary needs separate implementation/evidence/commissioning; no
settings switch waives this. Existing offline/live launcher modes and mutual-exclusion
validators remain; no previously failed runtime is promoted.

Arbitrary code execution inside the central credential-owning process can expose
its secrets and subvert application checks. SecretStr and scanning are not process
isolation. Pattern screening cannot recognize all sensitive information; owner
review and explicit context minimization remain necessary. Reconsider a separate
cloud process before Phase 4 remote exposure. Owner/admin/kernel compromise is
outside the LPAC boundary claim.

## Hybrid routing and continuity evidence

Deterministic fixtures exercise Direct → Ollama → DeepSeek → OpenAI → Gemini in
one conversation, without restart. All HTTP is injected; Direct is a fake worker
port. The real router and gateway, shared slot, durable SQLite conversation and
budget machinery are used. Ten user/assistant messages persist across close/reopen.
Independent discovery lists both local identities alongside all three configured
cloud providers, with Direct explicitly evaluation-only in the fixture.

Tests cover local/cloud competition, Direct/cloud competition, cancellation before
dispatch and after dispatch, Emergency Stop, closing admission, uncertain holds and
restart recovery. Other cases cover all four configured credentials against all five
provider identities, local worker/transport payload denial, cross-provider split
stream leaks, minimal environments, unauthorized escalation, stale/mismatched
consent, explicit context-selection replay identity, local sensitive history, full
context rejection and uncommissioned Direct denial. Existing consent-expiry and
revision security regressions run in the consolidated suite.

The changed old tests strengthen expectations for the accepted behavior: busy
inference is denied before budget admission, oversized Direct context must fail
instead of truncating, and readiness for a same-named Direct model must select its
Direct identity. No HW-01, production isolation, pricing, budget or consent threshold
was relaxed to make a test pass.

## Configuration and exact launch instructions

No protected configuration was changed by this task. An owner may later prepare a
**separate owner-restricted, Git-ignored** `D:\AI-Assistant\credentials\hybrid.env`
through the established trusted-file procedure. Do not overwrite existing credentials.
The relevant non-secret settings are:

```dotenv
ENABLE_LIVE_CHAT=false
ENABLE_LIVE_PROVIDERS=false
ENABLE_LOCAL_INFERENCE=false
ENABLE_UNIFIED_CHAT=false
ALLOW_CLOUD_FALLBACK=false
DEFAULT_MODEL_PROVIDER=
DEFAULT_MODEL_NAME=
LOCAL_PROFILE=
CLOUD_TEST_PROFILE=
HYBRID_PROFILE='{"architecture":"central-isolated-workers-v1","providers":["direct","ollama","deepseek","openai","gemini"]}'
```

The explicit hybrid launcher sets unified selection in its validated settings view.
All three legacy inference/live flags must stay false; an ordinary live loader
rejects a hybrid profile. Unknown architectures/providers, duplicates, CI, in-memory
production ledgers and conflicting profiles fail closed. The launcher clears the
child environment and uses only the verified file. Configure any independently
desired cloud credentials through a trusted editor, never command arguments/chat.
Provider membership requests discovery, not permission to send a paid request.

```powershell
Set-Location D:\AI-Assistant
.\scripts\Start-UnifiedAssistant.ps1 -Hybrid -EnvFile D:\AI-Assistant\credentials\hybrid.env
```

Controlled Direct evaluation additionally requires a separately reviewed worker path:

```powershell
.\scripts\Start-UnifiedAssistant.ps1 -Hybrid -EnvFile D:\AI-Assistant\credentials\hybrid.env -WorkerPath '<reviewed absolute DirectWorker.exe path>'
```

Do not add `-DirectProduction` to bypass failed qualification. Unqualified local
models stay blocked/evaluation-only as appropriate. The existing legacy commands are:

```powershell
.\scripts\Start-LocalAssistant.ps1
.\scripts\Start-LiveAssistant.ps1 -EnvFile '<separate protected live-only configuration>'
.\scripts\Start-UnifiedAssistant.ps1 -Offline -WorkerPath '<reviewed absolute DirectWorker.exe path>'
```

`-Hybrid` cannot combine with `-Offline`. Existing offline loaders do not read the
hybrid/cloud credential file. No listed launch command was executed against owner
configuration in this task. Launching grants no cloud consent or paid-test authority.
Choose a model each turn. For cloud, review completed context or explicitly uncheck
history, then give fresh per-turn consent. Switching provider clears pending consent.
If full history exceeds the bound, retain the draft and select message-only or use
the existing New conversation action; the server never quietly substitutes a suffix.

## Verification results

Focused shared/runtime scope: **124 passed, 1 failed in 34.26s**. The new Direct
Stop test incorrectly expected HTTP 200; the existing contract returns HTTP 202.
After correcting that fixture assertion, the case passed independently in 4.87s.
An earlier focused run had **113 passed, 2 deselected in 23.59s**. The final consolidated run below is authoritative
for the finalized implementation, including that corrected case and the native probe.

- Ruff: all checks passed.
- Formatting: 139 Python files already formatted.
- Mypy: success for 90 source files.
- JavaScript syntax: `node --check src/ai_assistant/api/web/chat.js`, exit 0.
- JavaScript behavior: 13 tests passed in 261.60ms, including context consent reset
  and independent readiness states.
- Offline lock validation: 93 packages, 6ms, exit 0; dependency files unchanged.
- Changed unified PowerShell launcher: parser reports no syntax errors.
- `git diff --check`: passed (existing LF/CRLF normalization notices only).

Exact static commands:

```powershell
.\.venv\Scripts\ruff.exe check src tests --output-format concise
.\.venv\Scripts\ruff.exe format --check src tests
.\.venv\Scripts\mypy.exe
node --check src/ai_assistant/api/web/chat.js
node --test tests/unit/voice_browser.test.cjs
uv lock --check --offline --cache-dir D:\AI-Assistant\artifacts\p3-01c-uv-cache
```

The focused actual LPAC test ran outside the sandbox so temporary native fixtures
could execute. No elevation, system policy install or protected credential change
was made. An earlier sandbox-only launcher attempt was blocked by its unsigned-script
policy; the focused owner-context launcher fixtures subsequently passed without
changing execution policy.

Single consolidated offline command, outside the sandbox for disposable NTFS/LPAC
and isolated loopback browser fixtures:

```powershell
$env:P104_RUN_BROWSER_FIXTURE='1'
.\.venv\Scripts\python.exe -m pytest -q tests --ignore=tests/integration/test_authenticated_fixture.py -o asyncio_default_fixture_loop_scope=function --tb=short --durations=10
```

Final consolidated result: **919 passed, 1 skipped in 369.48s**, exit 0. The five real authenticated
desktop mutation tests are intentionally excluded. Paid opt-in qualification suites,
formal Direct benchmark collectors and physical-device smoke files are not collected.
No additional live provider calls, physical voice or desktop mutation occurred.

## Remaining limitations, commissioning and P3-02 readiness

This delivery is engineering/offline acceptance, not blanket production acceptance.
Production Direct still fails its frozen qualification; Ollama requires a real
credential-file/parent-process boundary; voice, protected enrollment and independent
capability commissioning remain gated. Prior cloud invoice reconciliation remains
open and no paid approval is renewed. LPAC probe and model fixtures are finite
evidence, not proof of arbitrary central-code or administrator compromise resistance.

P3-02 is ready for **separately authorized offline contracts/planning** (for example,
retrieval trust labels and prompt-injection fixtures) on this architecture. It is
not authorized here, has not begun, and must not depend on failed local production
capabilities or infer permission for external fetches, authenticated browser use,
specialist CLI execution, remote exposure or paid calls.

No commit, push, merge, staging, protected credential change or new dependency.

## Exact changed files

- `.env.example`
- `docs/03_ARCHITECTURE.md`
- `docs/04_SECURITY_AND_THREAT_MODEL.md`
- `docs/08_ROADMAP_AND_GATES.md`
- `docs/adr/0010-phase3-deepseek-provider.md`
- `docs/adr/0011-hardened-central-hybrid.md`
- `docs/phase-3/DEEPSEEK_HANDOFF.md`
- `docs/phase-3/P3_01C_ACCEPTANCE.md`
- `native/local-boundary-probe/main.cpp`
- `scripts/Start-UnifiedAssistant.ps1`
- `src/ai_assistant/api/__main__.py`
- `src/ai_assistant/api/events.py`
- `src/ai_assistant/api/listener.py`
- `src/ai_assistant/api/schemas.py`
- `src/ai_assistant/api/services.py`
- `src/ai_assistant/api/web/chat.js`
- `src/ai_assistant/api/web/index.html`
- `src/ai_assistant/config.py`
- `src/ai_assistant/domain/conversations.py`
- `src/ai_assistant/llm/adapters.py`
- `src/ai_assistant/llm/gateway.py`
- `src/ai_assistant/llm/local_isolation.py`
- `src/ai_assistant/llm/routing.py`
- `src/ai_assistant/llm/runtime_admission.py`
- `src/ai_assistant/llm/secrets.py`
- `src/ai_assistant/runtime/gate.py`
- `src/ai_assistant/storage/conversations.py`
- `src/ai_assistant/storage/records.py`
- `tests/integration/test_direct_chat_app.py`
- `tests/integration/test_hybrid_coordination.py`
- `tests/integration/test_hybrid_os_boundary.py`
- `tests/integration/test_model_gateway.py`
- `tests/unit/voice_browser.test.cjs`

Final Git review: all 33 changed paths are unstaged. The index remains empty and HEAD remains `19d9376f03e344d979e550311852bec9c3dd2654` on `feature/P2`. No unrelated or frozen native qualification source was changed.
