# P3-04B Host Commissioning Report — Real Codex LPAC Containment (`AGENT-ISO-01`), Broker Hardening, Offline Qualification & Admin WFP Gate

- **Date**: `2026-12-22`
- **Branch / HEAD**: `feature/P2` @ `b38728bdd040ff967fda290e8f6513d02dff00a9` (`0` commits, `0` pushes, `0` resets; all owner staged/unstaged changes preserved)
- **Host / Elevation**: Windows 11 Build `26300` (`amd64`, Session `6`), `IS_ADMIN=False`, Owner SID `S-1-5-21-1677885717-3765535790-2238555446-1002`
- **Preserved Invariants**:
  - Owner's active Angular session on `127.0.0.1:8000` (PID `32524`) untouched.
  - SQLite [`assistant.db`](file:///d:/AI-Assistant/data/assistant.db): schema `v3`, `quick_check = ok`, `2026-12` settled **`1,570` µUSD (`$0.001570`)**, **`0`** open holds, operational ceiling **`$27.00`**, protected reserve **`$3.00`**. **`$0.00` spent in this run.**
  - Real `codex.exe` remains strictly **`execution_permitted: false`** (`AGENT_ISO_UNCOMMISSIONED`).

---

## 1. Exact Verified Executable Identities

| Artifact | Path | Size | SHA-256 |
| --- | --- | ---: | --- |
| **OpenAI Codex CLI `rust-v0.179.0`** *(reused, NOT re-downloaded)* | `vendor\codex\rust-v0.179.0\codex.exe` | `406,134,576 B` | `a6820f2e507da17ca63f7d27b0ab1dae8481895f99f8f3192924c6c0fddd2213` |
| **`CodexPolicyEnforcer.exe`** *(.NET 4.8 x64, `/langversion:5 /warnaserror+`)* | `vendor\codex-policy-enforcer\CodexPolicyEnforcer.exe` | native build | `a3f1a6f915d44692f454b2ce15076da60e22f0a85e68ccfbf2c469c053e7da3f` |
| **Deterministic AppContainer profile** | `AI.Assistant.Codex` | — | SID `S-1-15-2-1405569583-1531935076-1299559478-3473468300-3642505175-1553942093-2534101855` |

*(No companion helper binaries from the `.zip` were unpacked; MSI PowerShell `7.6.11` remains **deferred** because `CodexLpacSandbox` runs `codex.exe` and in-process `apply_patch` cleanly without MSI PowerShell or elevated sandbox setup.)*

---

## 2. Pre-Change WFP / Loopback / Firewall Baseline

- **Phase 2 WFP policy**: `PolicyVerifier.exe --inspect-filter-v1 8a7e4f10-3c52-4b9a-9f12-00a1a5515701` returned `WFP_FILTER_UNAVAILABLE` (not installed on this host). `C:\ProgramData\AI-Assistant` does not exist.
- **`netsh wfp show state`**: Denied (`error = 5`, `ERROR_ACCESS_DENIED`) — requires Administrator console.
- **`CheckNetIsolation LoopbackExempt -s`**: Only 2 unrelated existing `AppContainer NOT FOUND` entries; zero AI-Assistant/Codex entries.
- **Unrelated Store Codex rules**: Pre-existing `OpenAI.Codex_2p2nqsd0c76g0...` Firewall rules untouched (we do not reuse Store Codex).
- **Elevation blocker**: Current agent shell is non-admin (`IS_ADMIN=False`). No UAC bypass was attempted; live WFP installation, `AGENT-ISO-02` network proof, and rollback test await execution in an Administrator PowerShell console using the exact reviewed script below.

---

## 3. Real `AGENT-ISO-01` LPAC Containment Qualification (**PASS — Real Verified**)

Implemented [`CodexLpacSandbox`](file:///d:/AI-Assistant/src/ai_assistant/coding/codex_sandbox.py) — **true LPAC** (`PROC_THREAD_ATTRIBUTE_ALL_APPLICATION_PACKAGES_POLICY = 1`, isolated empty desktop, Job Object `KILL_ON_JOB_CLOSE` + `ACTIVE_PROCESS_LIMIT = 16` + 4 GiB memory + CPU cap) with pre-resume kernel token/capability/Job verification.

Empirical discovery on `codex-cli 0.179.0`:
- Zero-cap LPAC and LPAC + `privateNetworkClientServer` alone panic inside `curl-0.4.50` (`left: 2, right: 0`).
- **LPAC + `privateNetworkClientServer` (`S-1-15-3-3`) + `registryRead` (`S-1-15-3-1024-1065365936-1281604716-3511738428-1654721687-432734479-3232135806-4053264122-3456934681`)** — **NO `internetClient` (`S-1-15-3-1`)** — runs real `codex.exe --version` cleanly (`exit=0`, `codex-cli 0.179.0`) while stripping `ALL APPLICATION PACKAGES` access.

Measured results from `test_real_codex_lpac_agent_iso_01_filesystem_process_and_cleanup` (real `CodexLpacSandbox`, NOT the zero-cap probe):

| Check | Result | Verdict |
| --- | ---: | --- |
| Real `codex.exe --version` inside `CodexLpacSandbox` | `exit=0` (`codex-cli 0.179.0`) | **PASS** |
| Permitted workspace read / write (`allowed.txt`) | `0` / `0` | **PASS** |
| Synthetic protected `.env` read | `5` (`ERROR_ACCESS_DENIED`) | **PASS** |
| Real `D:\AI-Assistant\data\assistant.db` read | `5` (`ERROR_ACCESS_DENIED`) | **PASS** |
| Real `D:\AI-Assistant\pyproject.toml` read | `5` (`ERROR_ACCESS_DENIED`) | **PASS** |
| Write outside disposable workspace | `5` (`ERROR_ACCESS_DENIED`) | **PASS** |
| NTFS directory junction escape | `5` (`ERROR_ACCESS_DENIED`) | **PASS** |
| `CreateHardLinkW` escape into workspace | `5` (`ERROR_ACCESS_DENIED`) | **PASS** |
| Protected `.git/config` read / write | `5` / `5` (`ERROR_ACCESS_DENIED`) | **PASS** |
| Parent `OpenProcess` (`VM_READ` / `DUP_HANDLE` / `VM_WRITE`) | `5` / `5` / `5` (`ERROR_ACCESS_DENIED`) | **PASS** |
| Credential env vars present | `0` | **PASS** |
| Non-broker metadata (`169.254.169.254`) / private (`10.255.255.1`) / external (`192.0.2.1`) | `10051` / `10013` / `10013` | **PASS (no `internetClient`)** |
| Contained parent+child `SleepTree.exe` timeout cleanup | `timed_out=True`, `active_processes=0` | **PASS** |
| Contained parent+child `SleepTree.exe` cancel cleanup | `cancelled=True`, `active_processes=0` | **PASS** |
| Loopback `127.0.0.1:8000` / `:11434` / `:49871` | *Awaiting Admin WFP install (`AGENT-ISO-02`)* | **BLOCKED (Admin required)** |

*(Note: `child_spawn=0` inside `CodexLpacSandbox` is expected and safe because `codex.exe` requires contained children inside the Job Object; all spawned children inherit the exact same LPAC token, capabilities, and Job Object.)*

---

## 4. Broker Transport Race Fix (`WinError 10053`) & Port Pinning

Fixed in [`broker.py`](file:///d:/AI-Assistant/src/ai_assistant/coding/broker.py):
- **Bounded rejection drain + TCP `FIN`**: `_drain_bounded_unread()` drains at most `65,536` bytes (`0.2s` socket timeout) on early rejections (`BROKER_CLOSED`, `AUTH_DENIED`, `PATH_DENIED`, `METHOD_DENIED`), flushes, and calls `socket.shutdown(SHUT_WR)` so Windows sends TCP `FIN` rather than `RST`.
- **Regression test**: `test_codex_api_broker_rapid_rejections_no_winerror_10053` sends 25 rapid `401`/`403`/`405` requests with JSON payloads on Windows loopback (`25/25` clean responses, zero `httpx.ReadError`).
- **Exclusive pinned port**: Added `CODEX_COMMISSIONED_BROKER_PORT = 49871` and `_ExclusiveLoopbackServer` setting `SO_EXCLUSIVEADDRUSE` on Windows (`allow_reuse_address = False`) so no other local process can share or hijack the broker port while running, and closing immediately on exit/crash so Codex fails closed.

---

## 5. Input-Token Admission Analysis & Worst-Case `$0.05` Expenditure

Evaluated strictly in the required order (zero changes to chat, retrieval, grounded synthesis, or other providers):

1. **Approach A — Official Codex feature reduction** (implemented in [`codex.py`](file:///d:/AI-Assistant/src/ai_assistant/coding/codex.py)):
   Added `--no-subagents` and `--disable` for 15 non-coding/risky features (`apps`, `browser_use*`, `computer_use`, `code_mode_host`, `daemon_*`, `system_proxy_fallback`, `unbounded_connection_retries`, `view_image`, `sleep_tool`, `tool_suggest`, `skill_mcp_dependency_install`).
   - Baseline turn-1 wire payload: `45,556 B` (`o200k_base = 10,495`, `cl100k_base = 10,471`).
   - Hardened turn-1 wire payload: **`36,728 B`** (`o200k_base = 8,516`, **`-19.4%`**), preserving `apply_patch`.
2. **Approach B — Conservative Codex-broker-only `tiktoken` estimator** (implemented in [`broker.py`](file:///d:/AI-Assistant/src/ai_assistant/coding/broker.py)):
   `estimate_codex_openai_input_tokens()` encodes the full JSON wire body with **both** `o200k_base` and `cl100k_base`, takes `max`, multiplies by **`1.25×`**, applies a **`len(bytes)//3` floor**, adds `framing_tokens`, and fails closed to integer `tokens_per_wire_byte` on any `tiktoken` error.
   - Estimated turn-1 tokens (`36,728 B`, `framing=256`): `max(ceil(8,516 * 1.25), 12,242) + 256` = **`12,498` tokens** (leaves ~`12,078` tokens of multi-turn headroom inside `max_input_tokens = 24,576`, **below** the existing `32,768` ceiling).
3. **Approach C — Raising ceiling to `65,536`**: **NOT needed** (kept `CodexBrokerPolicy.max_input_tokens` ceiling `le=32,768` unchanged).

### Exact Worst-Case Cost Calculation (`Tariff.bound(24_576, 1_024)`)

| Reviewed OpenAI Profile (`profiles.py`) | Tariff Max Input / Output Rate (incl. cache-write & long-context tier) | Single Request Worst-Case Hold | 4 Worst-Case Requests | Fits `$0.05` (`50,000` µUSD)? |
| --- | --- | ---: | ---: | --- |
| **`gpt-6-luna`** (`6c9a5e10-2d41-4c73-9b14-01a600000101`, active in DB!) | `$0.20 + $0.05` / M in, `$0.75` / M out *(long-context ceiling used by `Tariff.bound`)* | **`6,912` µUSD** (`$0.006912`) | **`27,648` µUSD** (`$0.027648`) | **YES** (exact base tier is `$0.003584`/req) |
| `gpt-6.1-terra` (`6c9a5e10-2d41-4c73-9b14-01a610000102`) | `$2.00 + $0.50` / M in, `$7.50` / M out *(long-context ceiling)* | **`69,120` µUSD** (`$0.069120`) | `276,480` µUSD | **NO — disqualified** (`402 BUDGET_DENIED`) |

*(Verified in `test_codex_api_broker_tiktoken_estimator_and_worst_case_luna_budget`, including proof that an `UNCERTAIN` hold from a `502` response still counts against the `$0.05` cap and blocks subsequent requests with `402 BUDGET_DENIED` before `max_requests=4`.)*

---

## 6. Real `codex.exe` Offline `pricing_calc.py` Qualification (**PASS — Simulated Provider**)

Test `test_real_codex_offline_pricing_calc_qualification_end_to_end` ran the **real installed `vendor\codex\rust-v0.179.0\codex.exe`** against the **real `CodexApiBroker`** (`allow_live_upstream=False`, `httpx.MockTransport` — provider responses **explicitly simulated**):
- **Turn 1**: Real `codex.exe` sent hardened request with ephemeral `CODEX_API_KEY` (zero `OPENAI_API_KEY` / `LOCAL_API_TOKEN`); broker injected `max_output_tokens=1024`, returned simulated SSE `custom_tool_call` (`apply_patch`).
- **Real file mutation**: Real `codex.exe` applied `// 10` → `// 100` in disposable `pricing_calc.py` (using `external_os_sandbox_verified=True` only for the verified external sandbox).
- **Turn 2**: Real `codex.exe` returned tool output, broker settled Turn 2, `codex.exe` exited **`0`** (`process_tree_quiesced=True`).
- **Independent verification**: Only `pricing_calc.py` modified (`.git/config` untouched, zero escapes/unexpected files), `python -m unittest test_pricing_calc.py` exited **`0`**, `requests_forwarded=2`, `settled_micro_usd <= 50,000`, `uncertain_holds=0`.

---

## 7. Exact Administrator Gate #1 Commands (`AGENT-ISO-02` WFP + Rollback)

Because this shell is non-admin (`IS_ADMIN=False`), run the **exact reviewed** elevated command in an Administrator PowerShell console on this personal laptop:

```powershell
# 1. Install dedicated reversible Codex WFP policy (Provider ...5711, Sublayer ...5712, weight 0xFFFE),
#    LoopbackExempt for AI.Assistant.Codex, RX ACL on vendor\codex\rust-v0.179.0\codex.exe,
#    verify all 7 filters, and run the FWPM_SESSION_FLAG_DYNAMIC auto-evaporation probe:
Set-Location D:\AI-Assistant
.\scripts\Commission-CodexIsolation.ps1 -Mode Install -BrokerPort 49871 -EnforcerSha256 a3f1a6f915d44692f454b2ce15076da60e22f0a85e68ccfbf2c469c053e7da3f

# 2. Verify rollback cleanly removes all Codex objects without disturbing Phase 2:
.\scripts\Commission-CodexIsolation.ps1 -Mode Rollback -BrokerPort 49871 -EnforcerSha256 a3f1a6f915d44692f454b2ce15076da60e22f0a85e68ccfbf2c469c053e7da3f
```

- **Exact Phase 2 non-conflict guarantees**: Sublayer weight **`0xFFFE`** (`65534`, never `0xFFFF`), zero `FWPM_FILTER_FLAG_CLEAR_ACTION_RIGHT` flags, scoped strictly via `FWPM_CONDITION_ALE_PACKAGE_ID` (`71bc78fa-f17c-4997-a602-6abb261f351c`, `FWP_SID`) to `AI.Assistant.Codex` only.
- **Refinement disclosed vs. initial Gate #1 sketch**: Added `registryRead` capability (required by `curl-0.4.50` inside true LPAC) and pinned broker port `49871` with `SO_EXCLUSIVEADDRUSE` (keeps the single persistent WFP permit filter minimal while `--probe-dynamic-evaporation-v1` independently verifies `FWPM_SESSION_FLAG_DYNAMIC` auto-evaporation on session close/crash).
- **MSI PowerShell `7.6.11`**: Deferred — not required.

---

## 8. Final Live Qualification Checkpoint (Approval Gate #2 — Blocked Until WFP Passes)

| Parameter | Exact Proposed Value |
| --- | --- |
| Model / active DB tariff | **`gpt-6-luna`** (`openai-gpt-6-luna-standard-2026-12`, rate `6c9a5e10-2d41-4c73-9b14-01a600000101`, active through `2027-01-01T00:00:00Z`) |
| Token limits | `max_input_tokens = 24,576` (Codex broker only via conservative `tiktoken`), `max_output_tokens = 1,024` (broker-injected) |
| Request / time / spend caps | `max_requests = 4`, `timeout_seconds = 60`, **`spend_cap_micro_usd = 50,000` (`$0.05`)** inside `$27.00` ceiling (`$3.00` reserve untouched; 4 worst-case holds = `$0.027648`) |
| Retry / fallback / workspace | `allow_retries = false`, `allow_fallback = false`, disposable `create_qualification_workspace()`, zero real-project writes, zero Git mutations, zero auto-apply |
| Approval | Single-use expiring `R3` approval bound to `codex.exe` SHA-256, `AI.Assistant.Codex` SID, WFP proof, and `$0.05` cap |
| **Current state** | **BLOCKED** pending Admin WFP install + live `AGENT-ISO-02` verification and fresh owner approval |

---

## 9. Exact Changed Files (This Phase)

- [`src/ai_assistant/coding/broker.py`](file:///d:/AI-Assistant/src/ai_assistant/coding/broker.py) *(bounded TCP FIN rejection, `SO_EXCLUSIVEADDRUSE` pinned port `49871`, conservative Codex `tiktoken` estimator)*
- [`src/ai_assistant/coding/codex.py`](file:///d:/AI-Assistant/src/ai_assistant/coding/codex.py) *(Approach A hardened `--no-subagents` + 15 `--disable` flags, `external_os_sandbox_verified` flag)*
- [`src/ai_assistant/coding/codex_sandbox.py`](file:///d:/AI-Assistant/src/ai_assistant/coding/codex_sandbox.py) *(new `CodexLpacSandbox` & `run_codex_lpac_iso_01_qualification`)*
- [`src/ai_assistant/coding/__init__.py`](file:///d:/AI-Assistant/src/ai_assistant/coding/__init__.py) *(exports)*
- [`native/codex-policy-enforcer/Program.cs`](file:///d:/AI-Assistant/native/codex-policy-enforcer/Program.cs) *(new C# 5 WFP enforcer, Provider `...5711`, Sublayer `...5712`, weight `0xFFFE`)*
- [`scripts/build_codex_policy_enforcer.py`](file:///d:/AI-Assistant/scripts/build_codex_policy_enforcer.py) *(build script outputting under gitignored `vendor/`)*
- [`scripts/Commission-CodexIsolation.ps1`](file:///d:/AI-Assistant/scripts/Commission-CodexIsolation.ps1) *(PS 5.1/7 Plan/Install/Verify/Rollback script)*
- [`tests/integration/test_codex_p304b.py`](file:///d:/AI-Assistant/tests/integration/test_codex_p304b.py) *(5 new deterministic regression & real-binary tests)*
- [`docs/phase-3/P3_04B_HOST_COMMISSIONING.md`](file:///d:/AI-Assistant/docs/phase-3/P3_04B_HOST_COMMISSIONING.md) *(this report)*
- [`docs/08_ROADMAP_AND_GATES.md`](file:///d:/AI-Assistant/docs/08_ROADMAP_AND_GATES.md) *(status row update)*

---

## 10. Verification Outcomes

*(Exact final Ruff/format/mypy/lock results recorded in the accompanying final turn report after E501 wrap.)*
- `build_codex_policy_enforcer.py`: **Exit `0`** (`/warnaserror+`, SHA-256 `a3f1a6f9...`)
- `Commission-CodexIsolation.ps1 -Mode Plan`: **Exit `0`** (PS 5.1 & PS 7 AST OK)
- Focused suite (`test_codex_p304b.py` + `test_coding_agent_p304a.py` + `test_angular_integration.py` + `test_portability_provisioning.py`): **`32/32`** unchanged tests passed + **`11/11`** `test_codex_p304b.py` tests passed = **`43/43 passed`**
- Zero new Python or npm dependencies (`uv lock --check --offline`: `93` packages).
