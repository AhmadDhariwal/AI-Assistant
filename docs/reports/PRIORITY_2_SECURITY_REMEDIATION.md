# Priority 2 security remediation

Scope: `feature/P2`, existing intentional staged audit changes preserved; this task adds unstaged implementation/test/documentation changes only. No production acceptance or WFP commissioning is claimed. No dependencies, lockfile, actual `.env`, databases, model files or vendor artifacts were changed.

## Cloud authorization and precedence

Before this remediation, live/unified launcher mode forced `enable_live_chat=True`, and unified settings required cloud enablement. After remediation, mode selects an interface; only explicit `ENABLE_LIVE_CHAT=true` authorizes cloud availability. Missing defaults false. Unified may operate with cloud disabled and without API keys; local inference remains independently qualified/disabled. All four launchers were reviewed: Local/Ollama construct offline settings; Live/Unified load trusted configuration and now describe cloud authorization as conditional.

Trusted dotenv loading uses that verified file as the configuration source, with explicit runtime arguments for token, database, application mode and unified interface selection. It no longer overrides the master flag. If an ambient `ENABLE_LIVE_CHAT` is present and disagrees with the file (including a missing-file flag's false default), loading fails closed. Generic dotenv overrides cannot change the flag's authorization value. Direct Settings initialization and process environment must agree when both specify the master flag. Invalid values fail validation. Local/Ollama loaders construct strictly offline settings and do not import cloud authorization or credentials. Launchers clear inherited environment before launching the child. CI restrictions remain unchanged.

Cloud-enabled settings still require usable credentials, authentication/pairing, explicit approved provider selection, fresh context-bound single-use consent, a durable budget reservation, stop/privacy/billing checks and existing spending limits. No fallback is added. Frontend availability comes from backend `live_chat_enabled` and `live_chat_profiles`; disabled scenarios return false/empty and reject consent and direct cloud messages before reservation or transport. The test matrix covers false/missing/true crossed with live/unified modes and checks zero requests and zero reservations for every disabled case. Additional tests cover conflicting sources and a local failure with cloud both enabled and disabled. Existing consent expiry/replay/tampering, insufficient-budget and no-retry/fallback tests remain in force.

## WFP transaction and cleanup outcomes

Installation still calls `RequireCommissionablePolicy()` and immediately denies. The unreachable legacy installation body, including its invalid in-transaction ACL modification and unchecked abort/close paths, was removed. No policy design is substituted. The verifier gate remains unchanged.

`Removal.cs` supplies an injectable `IRemovalApi` and shared enumeration cleanup. The production adapter opens BFE only from the separately authorized administrator removal mode. It enumerates filters and refuses ambiguous provider/sublayer ownership rather than deleting filters solely by deterministic GUID. It deletes only filters belonging to both the reserved provider and sublayer, then deletes those two policy objects. Only the documented object-specific NOT_FOUND codes are treated as idempotent absence. It never edits engine ACLs.

Begin, commit, abort, enum creation/destruction, deletion, observation and engine close errors are checked and retained. An operation plus abort failure preserves both errors; enum read plus enum destruction failure also preserves both. Post-commit observations run in a separate read-only transaction so enumeration and object checks share a consistent state; read begin/commit/abort errors also yield unknown state and preserve compound errors. Allocated enumeration pages are freed in finally blocks, including malformed-page/error exits. Acquired enumeration/engine handles have cleanup paths; cleanup errors are not silently dropped. Failed opens do not cause invalid engine handles to be closed.

| Outcome | Meaning | Exit |
| --- | --- | --- |
| `PARTIAL_CLEANUP` | Commit succeeded and a fresh enumeration plus sublayer/provider get-by-key checks observed policy-object absence. Engine ACL baseline/ownership remains unknown, so complete security cleanup is **not** claimed. | 2 |
| `REMOVAL_FAILED` | Open/begin failed or the operation failed and abort returned success. No rollback-success claim for failed aborts. | 1 |
| `POLICY_STATE_UNKNOWN` | Commit failed, abort failed, post-commit observation failed/found remaining objects, or engine closure failed. Preserve errors and require independent inspection; never assume retry is safe or claim removal. | 1 |

No result contains unqualified `removed=true`. `engine_acl_restored=false` is explicit. Even `policy_objects_absent` is an observation under administrator visibility, not a guarantee against subsequent privileged changes. Commit errors remain uncertain even after a successful abort attempt. The production adapter and orchestration are compiled in the tests, but no real WFP removal/install is performed.

Microsoft documents nonzero transaction return codes, explicitly aborted rollback only on successful abort, enumeration snapshots, and session closure behavior: [abort](https://learn.microsoft.com/en-us/windows/win32/api/fwpmu/nf-fwpmu-fwpmtransactionabort0), [commit](https://learn.microsoft.com/en-us/windows/win32/api/fwpmu/nf-fwpmu-fwpmtransactioncommit0), [enumeration](https://learn.microsoft.com/en-us/windows/win32/api/fwpmu/nf-fwpmu-fwpmfilterenum0), [engine close](https://learn.microsoft.com/en-us/windows/win32/api/fwpmu/nf-fwpmu-fwpmengineclose0), [error-code definitions](https://learn.microsoft.com/en-us/windows/win32/fwp/wfp-error-codes). Successful engine closure is not used to erase a previously recorded abort/commit uncertainty.

## Modified-file inventory for this task

- `src/ai_assistant/config.py`: independent unified interface; master flag preservation and conflicting-source rejection.
- `scripts/Start-LiveAssistant.ps1`, `scripts/Start-UnifiedAssistant.ps1`: conditional cloud-authorization text.
- `native/policy-enforcer/Program.cs`: partial class, checked removal delegation/output/exit codes, blocked installation without the unsafe legacy transaction body.
- `native/policy-enforcer/Removal.cs` (new): native adapter, fakeable removal/transaction boundary and explicit outcome model.
- `tests/integration/test_live_browser_chat.py`: replace the old false-override positive tests with the authorization matrix, explicit enabled fixtures and source-conflict tests.
- `tests/integration/test_unified_chat.py`: independent offline unified settings and local-failure/no-cloud-fallback tests.
- `tests/fixtures/wfp_removal_fake.cs`, `tests/integration/test_wfp_removal.py` (new): controlled native return codes, compound failures, idempotent repeated removal and handle cleanup tests compiled with production source. No test CLI/fake API option is added to the production executable.
- `docs/adr/0008-proposed-wfp-runtime-boundary.md` (new): separate review proposal; mechanisms, limits, privileges, standard-user viability, tests and failure responses.
- `docs/reports/PRIORITY_2_SECURITY_REMEDIATION.md` (new): this report. Additive notices in `docs/reports/WFP_PRECOMMISSIONING_SECURITY_AUDIT.md`, `docs/phase-2/POLICY_VERIFIER_COMMISSIONING.md` and `docs/phase-2/PERSONAL_LAPTOP_RUNTIME_ACCEPTANCE_HANDOFF.md`: current behavior supersedes historical override/removal descriptions.

## Remaining blockers and personal-laptop next steps

Do not elevate, commission WFP, enable local inference/physical voice/desktop mutation or mint admission receipts. Review [proposed ADR-0008](../adr/0008-proposed-wfp-runtime-boundary.md) before implementing the remaining architecture. Exact runner AppId coverage, creation-before-execution authorization, authenticated gateway/runner peer flows, DLL/code replacement protection, actual launch-token enforcement and reboot/BFE recovery are still unproven. The earlier audit's broad-loopback and snapshot findings remain blockers.

First review these implementation changes and offline results. Resolve the host's unsigned PowerShell fixture limitation through an authorized signing/test arrangement; do not bypass execution policy. Then independently review/select the enforcement architecture, implement its offline proofs and prepare an exact privileged installation/recovery proposal for separate owner authorization. Actual runtime network sinks, reboot/rollback qualification, per-model HW-01 and physical VOICE-02 remain future separately authorized acceptance work. The USD 27 operational ceiling, USD 3 reserve and every default-disabled production capability remain unchanged.

## Verification record

The historical 668-test handoff is not claimed as this remediation's result.

Executed using the existing environment:

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/integration/test_live_browser_chat.py tests/integration/test_unified_chat.py tests/integration/test_policy_verifier_executable.py tests/integration/test_wfp_removal.py tests/unit/test_config.py
.\.venv\Scripts\python.exe -m pytest -q tests/integration/test_live_browser_chat.py tests/integration/test_unified_chat.py tests/integration/test_policy_verifier_executable.py tests/integration/test_wfp_removal.py tests/unit/test_config.py tests/integration/test_local_ollama_chat.py -k 'not unified_launcher_start_pair_and_clean_stop' -rs
.\.venv\Scripts\ruff.exe check src tests
.\.venv\Scripts\ruff.exe format --check src tests
.\.venv\Scripts\python.exe -m mypy src
git diff --check
git diff HEAD --check
```

- Initial focused execution: **109 passed, 15 skipped, 1 failed in 35.50s**, exit 1. The generated Windows PowerShell launcher fixture was rejected as unsigned by host execution policy. The PowerShell 7 counterpart passed. No policy bypass was attempted.
- Final expanded focused execution: **127 passed, 17 skipped, 2 deselected in 35.91s**, exit 0. The two launcher cases were explicitly deselected after the known host-policy failure. Fifteen skips require opt-in live browser/listener fixtures; two local-Ollama Chromium cases require `P104_RUN_BROWSER_FIXTURE=1`. No skipped test is claimed as passed.
- Intermediate expanded execution before the last additional native cleanup scenarios: **121 passed, 17 skipped, 2 deselected in 36.28s**, exit 0. Native-only intermediate verification: **28 passed in 7.50s**, exit 0. Final expanded tests include the additional timeout, object-specific absence and wrong-error rejection scenarios.
- Real verifier, enforcer and SapiHost build tests passed using the installed .NET Framework x64 compiler, C# 5 and warnings-as-errors. The fake removal harness also compiles the production enforcer sources with an explicit test-only entry point. No production fake-mode switch exists. SapiHost receives invalid stdin and exits before COM/audio activation.
- Final Ruff lint passed; format check passed for **116 files**; mypy passed for **80 source files**. Both requested Git whitespace checks passed. Informational LF/CRLF notices and the existing pytest-asyncio unset-loop-scope deprecation warning were emitted.
- After adding consistent read-transaction observation and its failure cases, `.\.venv\Scripts\python.exe -m pytest -q tests/integration/test_policy_verifier_executable.py tests/integration/test_wfp_removal.py` passed **34 tests in 8.87s**, exit 0. The preceding native-only build check passed **31 tests in 9.23s**. Ruff, format, mypy and both whitespace checks were rerun successfully after the final native/test changes. No further cloud code changed after the expanded run.
- Index inventory was checked before and after: the nine intentional staged audit entries remain in place, with no staging/unstaging, history or branch operations by this task. Source edits and new files remain unstaged/untracked. No real policy install/removal, administrator installer, networking changes, physical audio, model inference, cloud requests or dependency downloads were performed.

Real BFE transaction/rollback, reboot and effective enforcement tests remain unexecuted and unauthorized. Fake tests validate failure orchestration and enumeration-handle cleanup; native buffer marshalling and actual privileged API behavior require later authorized qualification.
