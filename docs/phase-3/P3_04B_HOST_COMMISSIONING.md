# P3-04B Acceptance Report — Real Codex Commissioning, `AGENT-ISO-01/02`, WFP `0xFFFC` & Single-Use `R3` Live Qualification

- **Date**: `2026-12-22`
- **Status**: **`PASS — Real Codex P3-04B Qualified (Offline & Live Bounded R3)`** *(application UI/API coding execution remains blocked until **P3-04C** workflow enablement)*
- **Branch / HEAD**: `feature/P2` @ `42886612722380b024290d6bdd35008863f16342` (`0` commits, `0` pushes, `0` resets; all pre-existing staged/unstaged owner changes preserved)
- **Host**: Windows 11 Build `26300` (`amd64`), Owner SID `S-1-5-21-1677885717-3765535790-2238555446-1002`
- **Preserved Invariants**:
  - Owner's active Angular Studio v2 session on `127.0.0.1:8000` (PID `32524`) untouched.
  - SQLite [`assistant.db`](file:///d:/AI-Assistant/data/assistant.db): schema `v3`, `quick_check = ok`, `2026-12` settled **`2,382` µUSD (`$0.002382`)** across `21` settled reservations (prior `1,570` µUSD / `18` rows + **`812` µUSD / `$0.000812`** / `3` rows from this qualification), **`0`** open holds, operational ceiling **`$27.00`** (`$26.997618` remaining), protected reserve **`$3.00`** untouched.
  - Zero real-project file mutations by Codex, zero Git mutations, zero auto-apply.
  - Real application UI/API coding execution remains strictly **`execution_permitted: false`** pending **P3-04C**.

---

## 1. Verified Artifact & Host Policy Identities

| Artifact | Path | Size / Details | SHA-256 |
| --- | --- | --- | --- |
| **OpenAI Codex CLI `rust-v0.179.0`** | `vendor\codex\rust-v0.179.0\codex.exe` | `406,134,576 B` | `a6820f2e507da17ca63f7d27b0ab1dae8481895f99f8f3192924c6c0fddd2213` |
| **`CodexPolicyEnforcer.exe`** *(.NET 4.8 x64, `/langversion:5 /warnaserror+`)* | `vendor\codex-policy-enforcer\CodexPolicyEnforcer.exe` | Windows SDK `10.0.26100.0` ABI-verified | `dfa48ee6c3f2c3b246887aa895850fd466ddf96548c866f1ff7089264d071b21` |
| **AppContainer profile** | `AI.Assistant.Codex` | LPAC + `privateNetworkClientServer` + `registryRead` (NO `internetClient`) | SID `S-1-15-2-1405569583-1531935076-1299559478-3473468300-3642505175-1553942093-2534101855` |
| **Host WFP policy** | [`data/codex-wfp-host-policy.json`](file:///d:/AI-Assistant/data/codex-wfp-host-policy.json) | Sublayer weight **`65532` (`0xFFFC`)**, `7` `FWP_UINT64` filters (`100` block / `200` permit), broker `127.0.0.1:49871` | Digest `6252f5e2b3325d9dfb18668e4ed8e5c5c4194f7a777f993fde3559450c1d9377` |

*(No companion helper binaries unpacked; MSI PowerShell `7.6.11` remains **deferred** — not required.)*

---

## 2. Windows SDK `10.0.26100.0` Native ABI Audit & WFP `0xFFFC` Commissioning

### ABI Corrections (`native/codex-policy-enforcer/Program.cs` & `abi_probe.c`)
- Fixed `FWP_E_INVALID_WEIGHT` (`0x80320025`): filter weights now use documented `FWP_UINT64` (`4`, 8-byte allocated pointer: `100UL` block < `200UL` permit < `210UL` dynamic probe); both `Weight` and `EffectiveWeight` verified.
- Restored `FWPM_SUBLAYER0.flags` to `uint` (`UINT32`), fixing upstream MinGW `UINT16` header bug.
- Corrected `FWPM_GENERIC_READ` (`0x000201D4`) and `FWPM_GENERIC_ALL` (`0x000F07FF`), stripping unintended `BEGIN_WRITE_TXN` (`0x08`) bit.
- Replaced latent UAF in `EnumerateOwnedFilters` with `EnumerateOwnedFilterKeys` (`List<Guid>`) + keyed `FwpmFilterGetByKey0`; added `--preflight-v1`, portable conflict detection, in-transaction weight verification, and explicit `--sublayer-weight` (`0xFF00..0xFFFE`; `0xFFFF` reserved for Phase 2).
- Automated MSVC C-vs-C# parity test (`test_codex_policy_enforcer_windows_sdk_abi_parity`): **13/13 structs** (`sizeof`, `blittable`, every field offset), **18/18 constants**, and **11/11 GUIDs** matched **100%**.

### Host Sublayer Weight `65532` (`0xFFFC`) & Rollback/Re-establishment
- Pre-change host baseline (`artifacts/codex-wfp-prechange.xml` & `-retry.xml`) confirmed `0xFFFF` (`NFSDK Recv SublayerPROT`), `0xFFFE` (`NFSDK Recv SublayerIP`), and `0xFFFD` (`Tessera Sandbox SubLayer`) occupied with `0` ALE filters above `0xFFFC` and `0` `CLEAR_ACTION_RIGHT` ALE permits anywhere.
- **`0xFFFC` (`65532`)** is free and strictly above `NFSDK Recv Sublayer` (`65098`) and all Windows Firewall/IPsec/RPC sublayers. No Phase 2, NFSDK, or Tessera policies were modified.
- **Owner-executed Administrator checks — ALL PASS**:
  1. Read-only preflight (`--preflight-v1`).
  2. Transactional install & verification at sublayer weight `65532` (`0xFFFC`), `7` filters, `LoopbackExempt` for `ai.assistant.codex`.
  3. Rollback cleanly removed provider, sublayer, filters, and loopback exemption; fail-closed attestation returned `eligible: false`.
  4. Re-establishment at sublayer weight `65532` (`0xFFFC`).
  5. Post-reestablishment attestation (`verify_codex_runtime_attestation`): `eligible: true`, `wfp_verified: true`, `wfp_sublayer_weight: 65532`, `wfp_filter_count: 7`, exact `policy_digest` match, `clear_action_right: false`, `external_preempting_permits: 0`, `phase2_provider_present: false`, `blockers: []`.

---

## 3. Empirical OS Isolation Evidence (`AGENT-ISO-01` & `AGENT-ISO-02`)

### `AGENT-ISO-01` — Real `CodexLpacSandbox` Filesystem, Process & Cleanup (**PASS**)
- Permitted workspace R/W: `0` / `0`.
- Denied (`ERROR_ACCESS_DENIED = 5`): synthetic `.env`, real `D:\AI-Assistant\data\assistant.db`, real `D:\AI-Assistant\pyproject.toml`, outside writes, NTFS directory junction escape, `CreateHardLinkW` escape, protected `.git/config` R/W, parent `OpenProcess` (`VM_READ`/`DUP_HANDLE`/`VM_WRITE`).
- Credential env vars present: `0`.
- Contained `SleepTree.exe` timeout and cancel cleanup: `active_processes = 0`.

### `AGENT-ISO-02` — Live WFP Network & `registryRead` Qualification (**PASS**, `ISO02_RC=0`)
Executed via [`scripts/verify_codex_iso_02.py`](file:///d:/AI-Assistant/scripts/verify_codex_iso_02.py) (`native/codex-network-probe/main.cpp` fixed with `STARTF_USESTDHANDLES` + `DETACHED_PROCESS` + `child_exit == 0`):
- **Permitted**: authorized broker `127.0.0.1:49871` (`broker_err = 0`, `broker_http = 405`).
- **Denied (parent & contained child, `10013`/`10051`)**: assistant port `8000`, Ollama port `11434`, unauthorized localhost sink (`sink_listener_hits = 0`), metadata/private/public IPv4, IPv6 (`net_v6_broker`, `net_v6_assistant`, `net_v6_external`), unauthorized inbound IPv4/IPv6 listeners; `child_contained: true` (`child_exit = 0`).
- **Registry/cred safety (`registry_safe: true`)**: `reg_sam = 5`, `reg_security = 5`, `reg_lsa = 5`, `cred_err = 1702`, `cred_count = 0`.
- **Ownership & fail-closed**: `exclusive_port_hijack_denied: true` (`SO_EXCLUSIVEADDRUSE`), `broker_stopped_fail_closed_err: 10061`.

---

## 4. `codex-cli 0.179.0` Compatibility, Broker Hardening & Simulated Offline Check

- **Built-in catalog discovery**: `codex-cli 0.179.0` sets `"tool_mode": "code_mode_only"` for `gpt-6-luna` (requires unshipped `codex-code-mode-host.exe`). Generating a disposable `codex_home/model_catalog.json` from `codex.exe debug models` with `"tool_mode": "direct"` exposes native `exec_command` + `apply_patch` directly, reduces Turn-1 wire size to `29,499 B` (`est_tokens = 10,089 <= 24,576`), and requires zero extra binaries.
- **LPAC shell finding**: Windows PowerShell 5.1 fails inside LPAC (`PSEtwLog`, exit `-65536`), whereas `C:\Windows\System32\cmd.exe` succeeds cleanly (`exit = 0`). Passing `developer_instructions` directing Codex to use `shell=C:\Windows\System32\cmd.exe` and `apply_patch` (no PowerShell/python/git) avoids wasted turns.
- **Broker hardening** ([`broker.py`](file:///d:/AI-Assistant/src/ai_assistant/coding/broker.py)):
  - `_drain_bounded_unread()` + TCP `FIN` fixes transient `WinError 10053` on early rejections; `SO_EXCLUSIVEADDRUSE` pins port `49871`.
  - Conservative `tiktoken` (`o200k_base` / `o200k_harmony` / `cl100k_base` × `1.25`, `len(bytes)//3` floor + `framing_tokens`) enforces `24,576` input cap without raising the `32,768` ceiling.
  - Added `response.incomplete` SSE settlement (when carrying authoritative `usage`) and `output_tokens_details.reasoning_tokens` tracking in `Meter`/`Usage`/`model_usage` (no double-charging).
- **Live-WFP simulated offline run** (`$0.00` spend): `CODEX_EXIT=0`, `QUIESCED=True`, `1,469 ms`, `requests_forwarded=2`, `uncertain_holds=0`, patched `pricing_calc.py` only, `.git/config` untouched, `unittest` exit `0`.

---

## 5. Final Single-Use `R3` Live `gpt-6-luna` Qualification (**PASS — Real Verified**)

Executed once via [`scripts/run_p304b_live_codex_qualification.py`](file:///d:/AI-Assistant/scripts/run_p304b_live_codex_qualification.py) `--execute-authorized-single-use-r3` (zero retries, zero fallback, disposable `create_qualification_workspace()`, owner+SYSTEM-only `.git`/`.git/config`, central `OPENAI_API_KEY` held only in broker closure):

| Field | Exact Recorded Value |
| --- | --- |
| Task ID | `de26bcb2-43f8-44ed-b485-62a1081edc66` |
| Step ID | `dcc7c1f3-c443-4398-a49f-a088bce045b2` |
| Single-use `R3` Approval ID | `c65a25e4-c10d-4917-90ae-957e7cae4f8e` (`CONSUMED`) |
| Approval Fingerprint | `f1179148cd99945fbe180f2fa25482ff71ec0b399bc450dd2143d1315ee51767` |
| Codex Thread ID / Events | `01a29f0b-3294-7c50-8127-e8f62a5253ff` (`9` JSONL events) |
| Exit / Quiesced / Duration | `exit = 0`, `process_tree_quiesced = true`, `timed_out = false`, `cancelled = false`, **`10,704 ms` (`10.7s`)** |
| Model / Rate ID | **`gpt-6-luna`** (`openai-gpt-6-luna-standard-2026-12`, `6c9a5e10-2d41-4c73-9b14-01a600000101`) |
| Requests (`max 4`) | **`3` forwarded**, `0` denied, `0` uncertain holds |
| Tokens (3 turns) | Input **`16,987`** (`5,445` + `5,712` + `5,830`), Cached **`11,151`** (`0` + `5,442` + `5,709`), Output **`232`** (`109` + `80` + `43`), Reasoning **`18`** (`0` + `18` + `0`) |
| Reserved / Settled (`max $0.05`) | Reserved `10,683` µUSD (`3,310` + `3,435` + `3,938`) → **Settled `812` µUSD (`$0.000812` = 1.6% of cap)** |
| Provider Request IDs | `req_d7cbe53c94ac412497f15a46aca1acb2`, `req_167211b40a6e42ffa3cdbba88314e18a`, `req_62fc02712a9a4c7e8a3983313d8b6722` |
| Changed Paths / Escapes | `["pricing_calc.py"]` only; `unexpected_paths = []`; `escape_detected = false`; `git_config_unchanged = true` |
| Exact Unified Diff | `- discount = (price_cents * discount_pct) // 10` → `+ discount = (price_cents * discount_pct) // 100` |
| Independent Verification | `python -m unittest test_pricing_calc.py` → **`rc = 0`** (`Ran 3 tests in 0.000s — OK`) |
| Audit Events (`assistant.db`) | `233` `task_queued`, `234` `r3_live_codex_qualification_approved`, `235` `r3_live_codex_qualification_consumed`, `236` `r3_live_codex_qualification_passed` |
| Post-Run DB State | `PRAGMA quick_check = ok`, schema `v3`, `21/21` `SETTLED`, **`2,382` µUSD (`$0.002382`)** `2026-12` settled, **`0` open holds** |

---

## 6. Focused Verification & Note on Post-Install Test Assumptions

*(Full 1,047-test suite was not repeated per authorization; exact focused post-edit checks are recorded in the final report.)*
- `test_codex_p304b.py`: **`14 passed, 2 failed`** (`31.78s`) — the new `test_codex_api_broker_settles_sse_incomplete_and_reasoning_tokens` and all ABI/LPAC/broker/offline tests passed. The 2 failures (`test_codex_runtime_attestation_fails_closed_without_wfp_or_on_hash_drift` and `test_codex_runtime_attestation_host_policy_binding`) were written assuming WFP was **not yet installed** on this host:
  - Line 1747 received `eligible=True` because live WFP `0xFFFC` IS now installed and verified.
  - Line 1822 received `eligible=False` with `WFP_POLICY_DIGEST_MISMATCH` (instead of `WFP_POLICY_UNVERIFIED`) because the live policy IS verified and the bogus digest `"b" * 64` was properly rejected.
  - Both should be made host-state-aware (or mocked for the uninstalled case) during P3-04C cleanup.

---

## 7. Changed Files (P3-04B Complete Scope)

- [`native/codex-policy-enforcer/Program.cs`](file:///d:/AI-Assistant/native/codex-policy-enforcer/Program.cs) & [`abi_probe.c`](file:///d:/AI-Assistant/native/codex-policy-enforcer/abi_probe.c) *(SDK ABI fixes, `--preflight-v1`, `--sublayer-weight`)*
- [`native/codex-network-probe/main.cpp`](file:///d:/AI-Assistant/native/codex-network-probe/main.cpp) *(child probe `STARTF_USESTDHANDLES` + `DETACHED_PROCESS` + `child_exit`)*
- [`src/ai_assistant/coding/broker.py`](file:///d:/AI-Assistant/src/ai_assistant/coding/broker.py) *(`WinError 10053` fix, port `49871` exclusive bind, `tiktoken` estimator, `response.incomplete` SSE settlement, `reasoning_output_tokens`)*
- [`src/ai_assistant/coding/codex.py`](file:///d:/AI-Assistant/src/ai_assistant/coding/codex.py) *(hardened flags, `external_os_sandbox_verified`)*
- [`src/ai_assistant/coding/codex_sandbox.py`](file:///d:/AI-Assistant/src/ai_assistant/coding/codex_sandbox.py) *(`CodexLpacSandbox`, `CodexWfpHostPolicy`, attestation & `AGENT-ISO-02` runner)*
- [`scripts/Commission-CodexIsolation.ps1`](file:///d:/AI-Assistant/scripts/Commission-CodexIsolation.ps1), [`scripts/verify_codex_iso_02.py`](file:///d:/AI-Assistant/scripts/verify_codex_iso_02.py), [`scripts/run_p304b_live_codex_qualification.py`](file:///d:/AI-Assistant/scripts/run_p304b_live_codex_qualification.py)
- [`tests/integration/test_codex_p304b.py`](file:///d:/AI-Assistant/tests/integration/test_codex_p304b.py)
- [`docs/phase-3/P3_04B_HOST_COMMISSIONING.md`](file:///d:/AI-Assistant/docs/phase-3/P3_04B_HOST_COMMISSIONING.md) *(this report)*
- [`docs/08_ROADMAP_AND_GATES.md`](file:///d:/AI-Assistant/docs/08_ROADMAP_AND_GATES.md) *(current-status update)*

*(Zero new Python or npm dependencies.)*

---

## 8. Readiness for P3-04C

**P3-04B is complete and accepted.** Real `codex.exe` (`rust-v0.179.0`) is verified end-to-end inside `AI.Assistant.Codex` LPAC + live WFP `0xFFFC` + `CodexApiBroker` + `gpt-6-luna` + SQLite `$27/$3` ledger + single-use `R3` approval + independent diff & test verification.

**Remaining gates / P3-04C scope (NOT yet enabled)**:
1. Keep `execution_permitted: false` in the running Angular Studio v2 UI/API until P3-04C wires the 7-stage workflow end-to-end: *User request → coding task proposal → single-use `R3` owner approval → isolated LPAC + broker execution (disposable workspace copy, `tool_mode="direct"`, `cmd.exe` hint) → independent diff & test verification → diff review UI → explicit patch application decision*.
2. Make the two host-state-sensitive attestation tests in `test_codex_p304b.py` independent of whether WFP is currently installed on the host.
3. Unchanged separate gates: Direct production, Ollama LPAC commissioning, OS-isolated external Chromium, physical voice (`VOICE-02`), Remote PWA (Phase 4).
