# AI-Assistant — Personal Laptop Runtime Completion and Acceptance Handoff

> Current behavior: [Priority 2 remediation](../reports/PRIORITY_2_SECURITY_REMEDIATION.md) fixes the master cloud gate: false/missing stays disabled in live/unified launch modes. It also replaces unqualified removal success with checked partial/failed/unknown outcomes. Historical audit/launcher descriptions below describe the earlier implementation. WFP installation and runtime isolation admission remain blocked.

> **Corrective audit, 2026-12-16:** The [WFP precommissioning security audit](../reports/WFP_PRECOMMISSIONING_SECURITY_AUDIT.md) supersedes this handoff's WFP coverage/installation/rollback claims and the suggestion that live/unified launchers are diagnostic-only. The installed `llama-server.exe` runner lacks coverage; loopback ranges authorize unrelated services; legacy persistence/action flags were wrong; BFE ACL changes cannot occur in an explicit transaction. Installation and verifier admission are now unconditionally blocked. Live/unified launchers override `ENABLE_LIVE_CHAT=false` and can send paid requests after their normal consent/budget gates. Do not commission this policy or use those launchers for offline preparation.

**Date:** 2026-12-16
**Target Host:** Owner personal Windows 11 Pro x64 laptop (Build `26300`, `10.0.26300`, CPU `i5-8365U` 4C/8T, `16,190 MiB` RAM, Balanced power plan, AC power connected)
**Checkout:** `D:\AI-Assistant` · **Branch:** `feature/P2` · **HEAD:** `2368f21` (`origin/feature/P2`)
**Runtime Integrity Used for Tests:** Medium integrity (`S-1-16-8192`), standard-user interactive desktop session (`session_id=4`, `elevated=false`)

---

## Executive Verdicts

| Scope | Verdict | Summary |
| --- | --- | --- |
| **Phase 1 Acceptance** | **`BLOCKED`** | Software/offline baseline passes (`668 passed, 1 skipped`), locked Python `3.12.16` env & all 5 Ollama models verified, but `LOCAL-NET-01` awaits elevated WFP installation + live control-sink proof, `LOCAL-NET-02` (live) & `HW-01` depend on OS isolation, billing reconciliation is `NOT VERIFIED`, and ADR-0006 native `/api/chat` amendment awaits approval. |
| **Phase 2 Personal-Laptop Acceptance** | **`BLOCKED`** | Medium-integrity named-pipe IPC, Startup Emergency Stop, `WindowsJob` cleanup, and read-only Indicator Fixture pass live on this laptop; Chromium E2E and JS tests pass. Real UIA mutation (`ALLOW_DESKTOP_ACTIONS`), local voice (`VOICE-02` / `ALLOW_LOCAL_VOICE`), and `%ProgramData%\AI-Assistant\Policy` commissioning remain `BLOCKED` pending owner approvals. |
| **Working-Tree Merge into `feature/P2`** | **Split 3 Tiers (Hold Tier 2)** | Company commits (`3f05c8b`, `0c4ba09`, `9e07d49`, `2368f21`) are already synchronized in `feature/P2`. Only **Tier 1** stabilization fixes (`chat.js`, `ollama_inventory.py`, `test_local_screening.py`, `gemma3` manifest validation) are ready for `feature/P2`; **Tier 2** (`PolicyEnforcer`, `SapiHost`, removing `EFFECTIVE_ISOLATION_UNPROVEN` in `Program.cs`) should remain off `feature/P2` until live Admin commissioning + `LOCAL-NET-01`/`02` pass; **Tier 3** (7 staged `docs/reports/*.md` from `b34f49d`) should be unstaged and discarded/replaced. |

All production capability flags remain default-disabled (`ALLOW_DESKTOP_ACTIONS=false`, `ALLOW_LOCAL_VOICE=false`, `ENABLE_DESKTOP_IPC_PROBE=false`, `ENABLE_LOCAL_INFERENCE=false`, `ENABLE_LIVE_CHAT=false`, `ALLOW_CLOUD_FALLBACK=false`).

---

## 1. Exact Source Revision and Git Synchronization State

- **Active branch & remote tracking:** `feature/P2` at `2368f21`, fast-forward synchronized with `origin/feature/P2` (`2368f21`).
- **Company-laptop commits verified present in `HEAD`:** `3f05c8b`, `0c4ba09`, `9e07d49`, `2368f21`.
- **Clean tracked baseline files:** `.gitignore`, `pyproject.toml`, and `uv.lock` match `2368f21`.
- **Environment & toolchain verified:**
  - OS: Windows 11 Pro `10.0.26300` x64; .NET Framework `4.8.10008` (`Release=534296`, `csc.exe` `14.8.10001.0`)
  - Python: `.venv` Python `3.12.16`; `uv 0.13.13` (`uv sync --frozen --extra desktop-uia --extra voice-win` exit `0`; `93` locked packages verified offline)
  - Shells & runtimes: PowerShell `5.1.26100.10248` & `7.7.1`, Git `2.48.1.windows.1`, Chrome `v158.0.8127.109`, Node `v24.19.0`
  - Storage & power at initial baseline: `C:` `26.28–26.39 GiB` free, `D:` `74.78 GiB` free, `2,935–2,973 MiB` free RAM at idle check, AC power (`BatteryStatus=2`, `100%`), Balanced power plan (`381b4222-f694-41f0-9685-ff5bb260df2e`).
- **Pre-existing Git index entries preserved untouched:** 7 stale pre-sync staged files under `docs/reports/*.md` (created at `b34f49d` baseline; contain trailing whitespace reported by `git diff --cached --check`).

---

## 2. Downloaded Model & Voice Artifact Inventory and Verification

### 2.1 Ollama Candidate Inventory (`Ollama v0.40.22`, Listener PID `1284` on `127.0.0.1:11434`)

All 3 newly authorized models (`qwen3:0.6b-q4_K_M`, `qwen2.5:0.5b-instruct-q4_K_M`, `gemma3:1b-it-q4_K_M`) were pulled via official Ollama registry while retaining `qwen2.5:1.5b-instruct-q4_K_M` and `qwen2.5:3b-instruct-q4_K_M`. Zero `:cloud` tags exist. Every model passed `inspect_inventory(..., hash_blobs=True)` and `POST /api/show`.

| Model Tag | Family / Params | Quant | Capabilities | Installed Manifest SHA-256 | Upstream Manifest SHA-256 | Model GGUF Layer SHA-256 (Size Bytes) | License (`SHA-256`) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `qwen3:0.6b-q4_K_M` | `qwen3` / `751.63M` | `Q4_K_M` | `completion`, `tools`, `thinking` | `6f76d4346c34ba89df6e137fb661b4bb4daf322c1151b6ef0dfda981070a851f` | `7df6b6e09427a769808717c0a93cadc4ae99ed4eb8bf5ca557c90846becea435` | `7f4030143c1c477224c5434f8272c662a8b042079a0a584f0a27a1684fe2e1fa` (`522,640,096`) | Apache License (`d18a5cc71b84bc4af394a31116bd3932b42241de70c77d2b76d69a314ec8aa12`) |
| `qwen2.5:0.5b-instruct-q4_K_M` | `qwen2` / `494.03M` | `Q4_K_M` | `completion`, `tools` | `6467b5fd1dd41b31569d53f7286b0db4250515449471171370b38a96ba2216fc` | `a8b0c51577010a279d933d14c2a8ab4b268079d44c5c8830c0a93900f1827c67` | `c5396e06af294bd101b30dce59131a76d2b773e76950acc870eda801d3ab0515` (`397,807,936`) | `832dd9e00a68dd83b3c3fb9f5588dad7dcf337a0db50f7d9483f310cd292e92e` |
| `gemma3:1b-it-q4_K_M` | `gemma3` / `999.89M` | `Q4_K_M` | `completion` | `313f48e331f7326ce703657512ab64022d8813bbaa512e06d0ace43cb026cf16` | `97558784bdc9175075a72655bf360b15da17df6b3b9e5182af9f8c0c8e58ba7c` | `2f8c3d137f2496dcb4019e17a50f2974b89c1be1a742db3c80cc86f91cafeeef` (`806,058,400`) | Gemma Terms of Use (`dd084c7d92a3c1c14cc09ae77153b903fd2024b64a100a0cc8ec9316063d2dbc`) |
| `qwen2.5:1.5b-instruct-q4_K_M` | `qwen2` / `1.5B` | `Q4_K_M` | `completion`, `tools` | `f2b0a490f661d58f20c4b98e5797ecf55e6e96293a88b71e96e7cc389f658f7e` | `65ec06548149b04c096a120e4a6da9d4017ea809c91734ea5631e89f96ddc57b` | `183715c435899236895da3869489cc30ac241476b4971a20285b1a462818a5b4` (`986,048,512`) | `832dd9e00a68dd83b3c3fb9f5588dad7dcf337a0db50f7d9483f310cd292e92e` |
| `qwen2.5:3b-instruct-q4_K_M` | `qwen2` / `3.1B` | `Q4_K_M` | `completion`, `tools` | `cd232a7a8d590449a99eb8fe29b614ef9bf3624d2d17faa496e1135ba4188be0` | `357c53fb659c5076de1d65ccb0b397446227b71a42be9d1603d46168015c9e4b` | `5ee4f07cdb9beadbbb293e85803c569b01bd37ed059d2715faa7bb405f31caa6` (`1,929,903,008`) | Qwen RESEARCH LICENSE (`b5c0e5cf74cf51af1ecbc4af597cfcd13fd9925611838884a681070838a14a50`) |

<details>
<summary>Complete ordered layer SHA-256s and byte sizes for all 5 models</summary>

- **`qwen3:0.6b-q4_K_M`:**
  1. `application/vnd.docker.container.image.v1+json` — `b0830f4ff6a0220cfd995455206353b0ed23c0aee865218b154b7a75087b4e55` (`490` B)
  2. `application/vnd.ollama.image.model` — `7f4030143c1c477224c5434f8272c662a8b042079a0a584f0a27a1684fe2e1fa` (`522,640,096` B)
  3. `application/vnd.ollama.image.template` — `ae370d884f108d16e7cc8fd5259ebc5773a0afa6e078b11f4ed7e39a27e0dfc4` (`1,723` B)
  4. `application/vnd.ollama.image.license` — `d18a5cc71b84bc4af394a31116bd3932b42241de70c77d2b76d69a314ec8aa12` (`11,338` B)
  5. `application/vnd.ollama.image.params` — `cff3f395ef3756ab63e58b0ad1b32bb6f802905cae1472e6a12034e4246fbbdb` (`120` B)
  6. `application/vnd.docker.distribution.manifest.v2+json` — `7df6b6e09427a769808717c0a93cadc4ae99ed4eb8bf5ca557c90846becea435` (`858` B)
- **`qwen2.5:0.5b-instruct-q4_K_M`:**
  1. `application/vnd.docker.container.image.v1+json` — `005f95c7475154a17e84b85cd497949d6dd2a4f9d77c096e3c66e4d9c32acaf5` (`490` B)
  2. `application/vnd.ollama.image.model` — `c5396e06af294bd101b30dce59131a76d2b773e76950acc870eda801d3ab0515` (`397,807,936` B)
  3. `application/vnd.ollama.image.system` — `66b9ea09bd5b7099cbb4fc820f31b575c0366fa439b08245566692c6784e281e` (`68` B)
  4. `application/vnd.ollama.image.template` — `eb4402837c7829a690fa845de4d7f3fd842c2adee476d5341da8a46ea9255175` (`1,482` B)
  5. `application/vnd.ollama.image.license` — `832dd9e00a68dd83b3c3fb9f5588dad7dcf337a0db50f7d9483f310cd292e92e` (`11,343` B)
  6. `application/vnd.docker.distribution.manifest.v2+json` — `a8b0c51577010a279d933d14c2a8ab4b268079d44c5c8830c0a93900f1827c67` (`857` B)
- **`gemma3:1b-it-q4_K_M`:**
  1. `application/vnd.docker.container.image.v1+json` — `76a6b777faea7a8fda1d339bfc81ea919ed429c64ed0d7c1b0617bc14afc76b6` (`140` B)
  2. `application/vnd.ollama.image.model` — `2f8c3d137f2496dcb4019e17a50f2974b89c1be1a742db3c80cc86f91cafeeef` (`806,058,400` B)
  3. `application/vnd.ollama.image.template` — `e0a42594d802e5d31cdc786deb4823edb8adff66094d49de8fffe976d753e348` (`358` B)
  4. `application/vnd.ollama.image.license` — `dd084c7d92a3c1c14cc09ae77153b903fd2024b64a100a0cc8ec9316063d2dbc` (`8,432` B)
  5. `application/vnd.ollama.image.params` — `3116c52250752e00dd06b16382e952bd33c34fd79fc4fe3a5d2c77cf7de1b14b` (`77` B)
  6. `application/vnd.docker.distribution.manifest.v2+json` — `97558784bdc9175075a72655bf360b15da17df6b3b9e5182af9f8c0c8e58ba7c` (`1,079` B)
- **`qwen2.5:1.5b-instruct-q4_K_M`:**
  1. `application/vnd.docker.container.image.v1+json` — `377ac4d7aeefd5b870c9fccff9a6d4df36901d99fe3277c2f755bc401601ba1c` (`487` B)
  2. `application/vnd.ollama.image.model` — `183715c435899236895da3869489cc30ac241476b4971a20285b1a462818a5b4` (`986,048,512` B)
  3. `application/vnd.ollama.image.system` — `66b9ea09bd5b7099cbb4fc820f31b575c0366fa439b08245566692c6784e281e` (`68` B)
  4. `application/vnd.ollama.image.template` — `eb4402837c7829a690fa845de4d7f3fd842c2adee476d5341da8a46ea9255175` (`1,482` B)
  5. `application/vnd.ollama.image.license` — `832dd9e00a68dd83b3c3fb9f5588dad7dcf337a0db50f7d9483f310cd292e92e` (`11,343` B)
  6. `application/vnd.docker.distribution.manifest.v2+json` — `65ec06548149b04c096a120e4a6da9d4017ea809c91734ea5631e89f96ddc57b` (`857` B)
- **`qwen2.5:3b-instruct-q4_K_M`:**
  1. `application/vnd.docker.container.image.v1+json` — `161ddde4c9cd07c9f1ccb4e0167c434bce72caeb3fc1844262fa66bc877b0426` (`487` B)
  2. `application/vnd.ollama.image.model` — `5ee4f07cdb9beadbbb293e85803c569b01bd37ed059d2715faa7bb405f31caa6` (`1,929,903,008` B)
  3. `application/vnd.ollama.image.system` — `66b9ea09bd5b7099cbb4fc820f31b575c0366fa439b08245566692c6784e281e` (`68` B)
  4. `application/vnd.ollama.image.template` — `eb4402837c7829a690fa845de4d7f3fd842c2adee476d5341da8a46ea9255175` (`1,482` B)
  5. `application/vnd.ollama.image.license` — `b5c0e5cf74cf51af1ecbc4af597cfcd13fd9925611838884a681070838a14a50` (`7,387` B)
  6. `application/vnd.docker.distribution.manifest.v2+json` — `357c53fb659c5076de1d65ccb0b397446227b71a42be9d1603d46168015c9e4b` (`857` B)

</details>

### 2.2 Existing Voice Artifacts (`D:\AI-Assistant\vendor\whisper-cpp-v1.8.4\`)

All 8 files passed `WhisperArtifacts.validate()` and in-memory `SAPI.SpMemoryStream` -> `Whisper.transcribe()` binary stdin validation (`tiny.en`: `'Check get status in the demo project.'`, `base.en`: `'Check Git status in the demo project.'`, all-zero silence rejected with `VoiceError: No speech recognized.`):

| File | Size (Bytes) | Verified SHA-256 |
| --- | --- | --- |
| `whisper-cli.exe` | `485,888` | `d4c598cf7de103f888d1a53b8abddc85bf27ab752f785ca69318cedc8a2cf64` |
| `ggml.dll` | `67,072` | `9f2b124cbe1d002dc25de9a5ff9813c4fec7ef9f3bb9f41035fc6b46fb77bfa0` |
| `ggml-base.dll` | `549,376` | `138a2b1a03b7dd757d764f60b39a8b32a08137e21fce4d3d78fbac6c5e716f9d` |
| `ggml-cpu.dll` | `774,144` | `9a74d977527dbac38d96900fd7ce422aebbf96001aff5be6a05d7c547dcb9bcb` |
| `SDL2.dll` | `2,500,096` | `de23db1694a3c7a4a735e7ecd3d214b2023cc2267922c6c35d30c7fc7370d677` |
| `whisper.dll` | `483,840` | `ce1958796ebd9d03aafc56cdc2f04c21f214a9c7623889a0a23bc6c162976e87` |
| `ggml-tiny.en.bin` | `77,704,715` | `921e4cf8686fdd993dcd081a5da5b6c365bfde1162e72b08d75ac75289920b1f` |
| `ggml-base.en.bin` | `147,964,211` | `a03779c86df3323075f5e796cb2ce5029f00ec8869eee3fdfb897afe36c6d002` |

---

## 3. Actual Local Implementation Changes (Uncommitted in `D:\AI-Assistant`)

Two sets of uncommitted changes are present in the working tree on top of `2368f21`:

### 3.1 Session Defect Fixes & Compatibility Corrections (Tier 1)
1. **`src/ai_assistant/api/web/chat.js`** — Fixed `0c4ba09` regression in `updateModelHeader()` so active cloud selection preserves the vendor display (`OpenAI` / `Gemini`) alongside `profile.model` (fixing `test_live_chat_real_chromium_provider_select_consent_switch_stop_and_security`).
2. **`src/ai_assistant/llm/ollama_inventory.py`**, **`tests/unit/test_local_screening.py`**, and **`native/policy-verifier/Qualification.cs` (`VerifyInventory`)** — Updated official OCI manifest schema validation to permit optional `runner`/`format` top-level metadata and optional `from` layer metadata required by official `gemma3:1b-it-q4_K_M`, while strictly rejecting `urls`, URL/traversal patterns, and arbitrary extra keys.
3. **`native/policy-verifier/WindowsInspection.cs` (`ObserveProcess`)** — Uses `QueryFullProcessImageName` instead of `Process.MainModule.FileName` so `.venv\Scripts\python.exe` (backed by a `uv` toolchain junction `cpython-3.12-windows-x86_64-none`) resolves to its canonical non-junction path for pinned `HashFile`.
4. **`tests/integration/test_policy_verifier_executable.py`** & Python formatting — Organized imports (`I001`), wrapped lines (`E501`), and ran `ruff format` on all 4 modified Python files.

### 3.2 Candidate Windows OS Isolation & Isolated SAPI Boundary (Tier 2 — Uninstalled)
1. **`native/policy-enforcer/Program.cs`** + **`scripts/build_policy_enforcer.py`** + **`scripts/Install-LocalIsolationPolicy.ps1`** / **`scripts/Remove-LocalIsolationPolicy.ps1`** — C# WFP policy manager defining a persistent maximum-weight sublayer (`0xFFFF`) with 23 ALE filters (`18` explicit `FWP_ACTION_BLOCK` filters across IPv4/IPv6 `CONNECT`/`RECV_ACCEPT`/`LISTEN` for `ollama.exe`, `whisper-cli.exe`, `SapiHost.exe` + `5` narrow IPv4 loopback TCP permits for `ollama.exe` port `11434` and ephemeral runner ports `49152–65535`) plus non-admin `--describe-plan-v1`.
2. **`native/sapi-host/Program.cs`** + **`scripts/build_sapi_host.py`** + **`src/ai_assistant/voice/{enrollment,jobs,sapi}.py`** — Dedicated compiled x64 `SapiHost.exe` child boundary (`SAPI.SpVoice`, stdin JSON validation, `SvsFlagsAsync | SvsfIsNotXml` + purge) paired with `WindowsJob(..., restrict_children=True)` (`JOB_OBJECT_LIMIT_ACTIVE_PROCESS=1` and `PROC_THREAD_ATTRIBUTE_CHILD_PROCESS_POLICY=1`).
3. **`native/policy-verifier/{Program,Qualification,WindowsInspection}.cs`** — Replaced unconditional `throw new Denied("EFFECTIVE_ISOLATION_UNPROVEN")` with live `VerifyEffectiveWfpIsolation` (BFE provider install timestamp, exclusive `0xFFFF` sublayer check, filter fingerprinting, check for competing permit-override filters) and `VerifyProcessSockets` (`GetExtendedTcpTable`/`GetExtendedUdpTable` inspection).

---

## 4. PolicyVerifier, PolicyEnforcer, and SapiHost Build Results

All three C# 5 x64 native tools built cleanly with `.NET Framework64 v4.0.30319\csc.exe` (`/platform:x64 /langversion:5 /optimize+ /debug- /warnaserror+`):

| Artifact | Output Path | SHA-256 | Size | Live Verification Summary |
| --- | --- | --- | --- | --- |
| `PolicyVerifier.exe` | `.pytest_cache\policy-verifier-build\PolicyVerifier.exe` | `01ed040643bb7d17e220017ed45272dde72382ea5c9f7c6e72c8f073fed7cb3e` | `41,984` B | `--host-id-v1` (`7efb32f8...`), `--hash-file-v1`, `--inspect-process-v1` on Ollama (`1284`, `image_sha256` `617acbf6...`), `--command-digest-v1` (`5aec71b7...`), and `.venv` Python (`rc=0`) all passed. |
| `PolicyEnforcer.exe` | `.pytest_cache\policy-enforcer-build\PolicyEnforcer.exe` | `d566de1f8ef4775cb26baa3e932f6a2c4f8236938c6d79348ad12f7e6cbaf608` | — | `--describe-plan-v1` verified (`sublayer_weight=65535`, `filter_count=23`, `5` permits); `--install-policy-v1` non-admin fails closed with `ADMINISTRATOR_REQUIRED`. |
| `SapiHost.exe` | `.pytest_cache\sapi-host-build\SapiHost.exe` | `56d10f6070611dbc3a023222780af4962e665d3381ecec33b8988c5a65ba0215` | — | Rejects malformed stdin JSON with exit `1`; child-process spawn inside `WindowsJob(restrict_children=True)` fails non-zero. |

- **`pytest` PolicyVerifier + Enforcer + SapiHost suite (`test_policy_verifier_executable.py` + `test_runtime_policy_verifier.py`):** **`23 passed in 4.74s`** (exit `0`).
- **Commissioning status:** Not yet commissioned under `%ProgramData%\AI-Assistant\Policy` (requires elevated approval). `python -m ai_assistant.voice.enrollment --check-qualification` and `python -m ai_assistant.llm.screening ... --check-admission` fail closed (`VOICE_ENROLLMENT_UNAVAILABLE` / `RUNTIME_VERIFIER_UNAVAILABLE`).

---

## 5. Effective OS Isolation Verdict (`LOCAL-NET-01` & `LOCAL-NET-02`) & Section 6/7 Proposal

- **`LOCAL-NET-01` Verdict:** **`BLOCKED`** (WFP policy not installed; live control-sink reachability + block test not executed).
- **`LOCAL-NET-02` Verdict (Live Host):** **`NOT VERIFIED`** on live isolated Ollama/Whisper/SAPI (offline unit/integration checks pass inside `pytest`).
- **LPAC Probe Result on Whisper:** Executing `whisper-cli.exe --help` inside `WindowsLpac._run_streams()` failed with `LpacUnavailable: LPAC_CREATE_PROCESS_000000CB`. Visual C++/OpenMP binary loading inside AppContainer without explicit readable/executable package ACLs is brittle, so dedicated WFP sublayer enforcement + `WindowsJob` `restrict_children=True` + binary hash/socket audit is the practical primary confinement path on this host.

### Owner-Approval Proposal — Sections 6 & 7 OS Enforcement Boundary (NOT APPLIED)
1. **Exact Proposed Privileged Changes:**
   - Build and sign/pin `PolicyVerifier.exe`, `PolicyEnforcer.exe`, and `SapiHost.exe`.
   - From an explicitly authorized Administrator PowerShell console, run `scripts\Install-LocalIsolationPolicy.ps1` with the reviewed `PolicyEnforcer.exe` SHA-256, `ollama.exe` path, `whisper-cli.exe` path, `SapiHost.exe` path, and `<OWNER_SID>`.
   - Provision `%ProgramData%\AI-Assistant\Policy` per `POLICY_VERIFIER_COMMISSIONING.md` (Administrators/SYSTEM write ACL, `<OWNER_SID>` read-only, owner-signed CMS receipt, private key kept outside repo and standard runtime).
2. **Security Rationale & Runtime Coverage:**
   - Places `PolicyEnforcer.exe`'s persistent WFP provider (`8a7e4f10-3c52-4b9a-9f12-00a1a5515701`) and maximum-weight sublayer (`0xFFFF`, `8a7e4f10-3c52-4b9a-9f12-00a1a5515702`) above lower-weight firewall sublayers.
   - Blocks IPv4 and IPv6 `ALE_AUTH_CONNECT`, `ALE_AUTH_RECV_ACCEPT`, and `ALE_AUTH_LISTEN` (covering TCP, UDP/DNS, LAN, proxy, relay, and internet endpoints) for `ollama.exe`, `whisper-cli.exe`, and `SapiHost.exe`, permitting only IPv4 `127.0.0.1` TCP on port `11434` and ephemeral `49152–65535` runner ports for `ollama.exe`.
   - `VerifyOllama` enforces `process.created > installFileTime` (rejecting pre-existing connections), parent/child runner tree + command digest + SHA-256 match, and live `GetExtendedTcpTable`/`GetExtendedUdpTable` socket table audit.
   - `WindowsSpeechRunner` confines `whisper-cli.exe` and `SapiHost.exe` with `JOB_OBJECT_LIMIT_ACTIVE_PROCESS=1` and `PROC_THREAD_ATTRIBUTE_CHILD_PROCESS_POLICY=1` so neither speech process can spawn child helpers.
3. **Impact on Existing Windows Networking:**
   - Scoped strictly by AppId to those 3 executables; browsers, Git, `uv`, IDE, Windows Update, and other host networking are unaffected. `FwpmEngineSetSecurityInfo0` adds a read-only (`FwpmGenericRead`) ACE on the local BFE engine handle ACL for `<OWNER_SID>` so the standard-user `PolicyVerifier.exe` can enumerate sublayers and filters.
4. **Honest Technical Caveats Requiring Owner Sign-Off Before Commission:**
   - *(a) BFE Read Visibility:* If another process installs an Admin/SYSTEM-only DACL on a competing sublayer/filter that denies `FwpmGenericRead` to `<OWNER_SID>`, verify whether `FwpmSubLayerEnum0`/`FwpmFilterEnum0` fail or silently omit unreadable objects on Windows 11 Build `26300`. Note also that `FwpmSubLayerData` weights lower than `0xFFFF` with hard `FWPM_FILTER_FLAG_CLEAR_ACTION_RIGHT` behave differently across callout layers (`FWP_ACTION_CALLOUT_*` vs `FWP_ACTION_PERMIT`), and currently `VerifyEffectiveWfpIsolation` checks `(f.Flags & 0x10) != 0 && f.Action.Type == 0x1002` across `AleLayers` only.
   - *(b) Loopback Dynamic Port Window (`49152–65535`):* Any localhost TCP service listening in `49152–65535` on the same machine shares that loopback ephemeral range; an authorized Ollama binary could reach a local TCP proxy in `49152–65535` if one exists concurrently, so `LOCAL-NET-01` must test against a loopback proxy trap outside and inside normal service bounds.
   - *(c) Future Child Identity:* `PolicyEnforcer` filters bind to the 3 enrolled executable paths; unknown child executables remain unauthorized under `VerifyOllama` (`RUNNER_TREE_CHANGED`) and prevented from launching under `WindowsJob(restrict_children=True)` for speech workers.
5. **Rollback Procedure:**
   - Run elevated `scripts\Remove-LocalIsolationPolicy.ps1 -Enforcer <path> -EnforcerSha256 d566de1f8ef4775cb26baa3e932f6a2c4f8236938c6d79348ad12f7e6cbaf608 -OwnerSid <OWNER_SID>` (deletes all 23 filters, sublayer, provider, and `<OWNER_SID>` BFE read ACE inside a single BFE transaction) and remove `%ProgramData%\AI-Assistant\Policy` receipts.

---

## 6. ADR-0006 Native Ollama Transport Proposal and Status

- **Implementation Status:** **`NOT YET IMPLEMENTED / AWAITING OWNER APPROVAL`** (`profile_digest()` and adapters remain on `"adapter": "ollama-openai-chat-v1"`, `ENABLE_LOCAL_INFERENCE=false`).
- **Proposed Narrow ADR-0006 Amendment (per `docs/adr/0006-proposed-native-ollama-transport.md`):**
  1. Switch local Ollama transport from `/v1/chat/completions` to `POST http://127.0.0.1:11434/api/chat` inside `ModelGateway`, keeping OpenAI and Gemini adapters untouched.
  2. Enforce typed, profile-validated request fields: `num_ctx`, `num_thread`, `num_gpu` (`0` for CPU-only profiles), `num_predict`, `temperature`, `top_p`, `think` (explicit `false` where supported on non-thinking profiles), and `keep_alive`.
  3. Reject undeclared `tools`, `images`, or unexpected `thinking` output fields when the enrolled profile capability list excludes them.
  4. Verify terminal stream completion, enrolled model digest provenance, deterministic cancellation, explicit unload (`keep_alive: 0` or `/api/generate` unload check), and empty `ollama ps` quiescence before completing the turn/teardown.

---

## 7. Model Performance & Intelligence Comparison (Priority 2B)

- **Status:** **`NOT VERIFIED` / `BLOCKED`** (requires OS isolation commissioning and owner approval to freeze screening rubric).
- **Screening Preflight Verified:** `python -m ai_assistant.llm.screening tests/fixtures/local_model_screening_v1.json --model qwen3:0.6b-q4_K_M --cpu-threads 3 --context 4096` exited `0` (`workload_sha256`: `8d00a0cffb7ca7d8b41ebd760ebbd14273911467a61dd085602f5cbd2e583ef5`, `approval_digest`: `fc4fe3acfef177c1d17a532d8445932c168b893d5d4c491564ff99ba0f3b482c`), and `--check-admission` cleanly denied (`RUNTIME_VERIFIER_UNAVAILABLE`, exit `1`).
- **Owner-Approval Proposal for Priority 2B:** Expand `tests/fixtures/local_model_screening_v1.json` beyond the existing 8 cases to add the prior Claude Opus hallucination test case and unavailable-information/abstention questions BEFORE freezing the fixture digest; then run isolated single-model sweeps (`num_ctx` `2048`/`4096`, `num_thread` `2`/`3`/`4`, `num_gpu=0`, `max_loaded_models=1`, `num_parallel=1`, `think=false` where supported) on AC power without concurrent `pytest` or Chrome.

## 8. Recommended Qualified Model and Resource Configuration

- **Recommendation:** **None qualified yet (`NOT VERIFIED`).** No model may be promoted to `ENABLE_LOCAL_INFERENCE=true` until Priority 2B shortlisting and full `HW-01` pass after `LOCAL-NET-01`/`02`. If none passes general-assistant `HW-01` thresholds on this `4C/8T` host (`~2.9 GiB` free baseline RAM observed when IDE/OS services are open), propose a restricted local-lite conversation profile with zero tool execution.

## 9. HW-01 Verdict

- **Verdict:** **`BLOCKED`** (depends on `LOCAL-NET-01`/`LOCAL-NET-02` and Priority 2B shortlist). Host note: baseline free RAM was `2,935–2,973 MiB`; close unnecessary background apps before running `HW-01` (`qwen2.5:1.5b` / `qwen2.5:3b` need >= 4 GiB headroom per runbook). Also record that hardcoded `D:` references remain in `src/ai_assistant/config.py:39` and `src/ai_assistant/llm/hw_benchmark.py:358`.

## 10. Cloud Billing Reconciliation Verdict

- **Verdict:** **`NOT VERIFIED`** (authoritative OpenAI and Google billing CSV/JSON exports are not present in the workspace).
- **Read-only SQLite Ledger State (`D:\AI-Assistant\data\assistant.db`, period `2026-12`):**
  - OpenAI settled usage: `108` micro-USD (`5` rows)
  - Gemini settled usage: `331` micro-USD (`4` rows)
  - Combined spend: `439` micro-USD (`$0.000439`), active holds: `0`, available under `$27` ceiling: `26,999,561` micro-USD, `$3.00` protected reserve untouched. Zero paid API requests were made during provisioning or testing. Offline consent/reservation/no-fallback checks passed in `pytest`.

## 11. Native Windows IPC Verdict

- **Verdict:** **`PASS`** (Phase 2 offline + live Medium-integrity host IPC and Emergency Stop startup abort).
- **Direct Live Observations (`scratch\run_phase2_live_windows.py` & IPC pytest suite):**
  - `pytest tests\integration\test_desktop_ipc.py tests\integration\test_desktop_execution.py`: **`108 passed in 11.93s`**.
  - Live `com_mta_lifecycle`: `PASS` (`hr=0`).
  - Live `DesktopSupervisor.probe()` under `S-1-16-8192` (`session_id=4`, `elevated=false`): `PASS` (`1.078 s`, `duplicate_pipe_rejected=true`, mutual HMAC auth, PID/creation time/image verified).
  - Live Emergency Stop during `WindowsAgentEndpoint` startup: aborted in `0.015 s` (`CancelledError`, `latched=True`, `quarantined=False`, subsequent `probe()` blocked cleanly).
  - `WindowsJob` verified `0.0 s` child tree cleanup on normal/stop exit and enforced `restrict_children=True` against subprocess creation.

## 12. Physical VOICE-02 Verdict & Owner-Approval Proposal

- **Verdict:** **`BLOCKED`** (requires protected enrollment in `%ProgramData%\AI-Assistant\Policy\voice-enrollment.json`, OS isolation commissioning, and explicit owner authorization for physical microphone recording & speaker playback).
- **Verified Without Physical Audio Devices:** `WhisperArtifacts.validate()` across all 8 files, in-memory `SAPI.SpMemoryStream` speech transcription via `whisper-cli.exe` binary stdin (`tiny.en` & `base.en`) with zero temp audio files created, silence gate rejection (`VoiceError: No speech recognized.`), `--check-qualification` fail-closed (`VOICE_ENROLLMENT_UNAVAILABLE`), `SapiHost.exe` stdin validation, and Chromium synthetic push-to-talk + spoken-reply simulation in E2E tests.
- **Owner Action Requested:** Approve physical device enrollment (one local eCapture mic + one local SAPI voice & eRender output kept private inside `%ProgramData%\AI-Assistant\Policy`), freeze `VOICE_02_ACCEPTANCE.md` thresholds, and authorize `tiny.en` vs `base.en` 20+ utterance physical comparison on an otherwise idle host.

## 13. Desktop Execution Security Verdict & ADR-0007 Decision

- **Read-Only Observation Verdict:** **`PASS`** (`live_indicator_fixture_readonly` verified live hwnd/control identity `1101`/`Off`, `1102`/`Set On`, lookalike window rejection, stale HWND rejection, `0.0 s` job cleanup).
- **Native Mutation Verdict:** **`BLOCKED`** (`ALLOW_DESKTOP_ACTIONS=false`, `ENABLE_DESKTOP_IPC_PROBE=false`).
- **Architectural Decision Required from Owner (`docs/adr/0007-windows-interactive-execution-and-local-voice.md`):**
  - **Alternative A (Cooperative fixture-enforced single-use invocation token — Recommended first for Indicator Fixture):** Core issues a single-use stop-revoked invocation token checked synchronously inside the Indicator Fixture's **Set On** handler before toggling state. Preserves strong pre-effect stop semantics for the fixture, though it does not generalize to arbitrary unmodified Windows apps.
  - **Alternative B (Bounded post-claim `STARTED`/`LAUNCHED` interlock + Job termination):** Amend ADR-0005/ADR-0007 to accept that once a native worker passes `commit_invoke_boundary()`, a concurrent emergency stop cannot atomically prevent `IUIAutomationInvokePattern::Invoke()` if OS descheduling occurs in the instruction gap; escalation relies on immediate `WindowsJob` termination and verifier-only reconciliation (`UNKNOWN_OUTCOME`).

## 14. Final Regression, Static Checks, and Launcher Smoke Results

Every run is reported honestly without omitting initial failures:

1. **Strict `pytest` Runs (`P104_RUN_BROWSER_FIXTURE=1`, `P106_REQUIRE_LPAC=1`, `P106_REQUIRE_SYMLINKS=1`, offline env):**
   - *Initial run:* `665 passed, 1 failed, 1 skipped` — `test_live_chat_real_chromium_provider_select_consent_switch_stop_and_security` failed (`#model` header omitted `OpenAI` after commit `0c4ba09`).
   - *Targeted verification after `chat.js` fix:* `1 passed, 31 deselected in 16.31s` (`test_live_browser_chat.py`) + `7 passed` JS unit tests.
   - *Second full run:* `666 passed, 2 failed, 1 skipped` — `test_real_local_launcher_pairs_and_stops_with_redirected_stdin[powershell5,pwsh7]` failed with `[WinError 10048]` due to residual `TIME_WAIT` sockets on port `8000`; standalone `test_local_launcher.py` passed **`16 passed in 72.77s`** once `TIME_WAIT` drained.
   - *PolicyVerifier/Enforcer/SapiHost build suite (after `Qualification.cs` fix):* **`23 passed in 4.74s`**.
   - *Final clean post-edit full strict run (exit `0`, port `8000` free before start):* **`668 passed, 1 skipped in 288.19s (0:04:48)`**. The single skip (`tests/integration/test_real_git_broker.py:42`) is mutually exclusive because System Git for Windows is legitimately installed under `Program Files`.
2. **Static & Packaging Checks (Post-Final-Edit):**
   - `node --check src\ai_assistant\api\web\chat.js`: exit `0`
   - `node --test tests\unit\voice_browser.test.cjs`: `7/7` pass, exit `0`
   - `ruff check --no-cache src tests`: exit `0` (`0` errors; fixed `5` pre-existing lint errors in uncommitted files)
   - `ruff format --check --no-cache src tests`: exit `0` (`115 files already formatted`)
   - `mypy src`: exit `0` (`80 source files`, zero issues)
   - `uv --no-cache lock --check --offline --python .venv\Scripts\python.exe`: exit `0` (`93 packages`)
   - `git diff --check`: exit `0`
   - `git diff --cached --check`: exit `2` (trailing whitespace inside the 7 untouched staged pre-sync `docs/reports/*.md` files)
3. **Port `8000` Launcher Smoke Verification (Sequential, Clean Shutdown Each, `stderr=""`, Disposable DB Cleaned Up):**
   - `Start-LocalAssistant.ps1`: exit `0`, `mock=true`, `voice.mode="disabled"`
   - `Start-LocalAssistant.ps1 -SyntheticVoice`: exit `0`, `voice.mode="synthetic"`, `voice.state="ready_synthetic"`
   - `Start-OllamaAssistant.ps1`: exit `0`, `ollama=true`, `local_chat_enabled=false`, all 5 local models shown as `installed_unqualified`
   - `Start-LiveAssistant.ps1`: exit `0`, `live_chat_enabled=true`, OpenAI/Gemini profiles shown, `0` paid calls
   - `Start-UnifiedAssistant.ps1`: exit `0`, separates `live_chat_profiles` vs `local_models`, `explicit_model_selection=true`, `local_service="reachable"`, `0` paid calls

## 15. Phase 1 & Phase 2 Separate Verdicts

- **Phase 1 Verdict:** **`BLOCKED`**
- **Phase 2 Verdict:** **`BLOCKED`**

## 16. Exact Remaining Engineering and Host-Specific Blockers

1. Elevated commissioning of `%ProgramData%\AI-Assistant\Policy` + `Install-LocalIsolationPolicy.ps1` + live `LOCAL-NET-01` / `LOCAL-NET-02` verification with reachable sinks (also resolving the `FwpmFilterEnum0` DACL readability & dynamic runner-port caveats).
2. Owner approval + implementation of narrow ADR-0006 `POST /api/chat` native Ollama transport.
3. Expansion & freeze of `tests/fixtures/local_model_screening_v1.json`, idle AC-power Priority 2B comparison, and shortlisted `HW-01` runs (`~2.9 GiB` free baseline RAM requires closing background apps first).
4. OpenAI and Google billing export files for authoritative ledger reconciliation.
5. Protected `voice-enrollment.json` provisioning + owner authorization for physical `VOICE-02` mic/speaker runs.
6. Owner decision between ADR-0007 Alternative A and Alternative B before any real UIA mutation route is enabled.
7. Non-portable `D:` drive assumptions in `src/ai_assistant/config.py:39` (`PROJECT_ROOT = PureWindowsPath("D:/AI-Assistant")`) and `src/ai_assistant/llm/hw_benchmark.py:358` (`shutil.disk_usage("D:\\")`).
8. LPAC incompatibility with `whisper-cli.exe` (`LPAC_CREATE_PROCESS_000000CB`) — handled by using `PolicyEnforcer` WFP + `WindowsJob(restrict_children=True)` instead of LPAC for `whisper-cli.exe`.
9. `tests/integration/test_real_git_broker.py:42` skips on hosts where Git for Windows is installed under `Program Files`.

## 17. Normal Startup Commands for Currently Qualified Capabilities

Keep all production capability flags `false`. Only the following offline / read-only diagnostic launchers are currently qualified to run safely on this laptop:

```powershell
# Offline mock local assistant (UI, pairing, tasks, safety controls)
.\scripts\Start-LocalAssistant.ps1

# Offline mock assistant with synthetic voice demo (no physical mic/speaker use)
.\scripts\Start-LocalAssistant.ps1 -SyntheticVoice

# Read-only diagnostics for local Ollama inventory (local chat remains disabled until qualified)
.\scripts\Start-OllamaAssistant.ps1
```

## 18. Recommended Git Synchronization Selection & Branch Merge Verdict

**Are the local changes properly integrated with company-laptop changes (`2368f21`) and ready to merge into `feature/P2`?**

1. **Company commits already integrated:** `feature/P2` (`2368f21`) matches `origin/feature/P2` cleanly; no merge of external commits is needed.
2. **Recommend committing/merging into `feature/P2` NOW (Tier 1 only):**
   - `src/ai_assistant/api/web/chat.js` (restores provider name in `#model` header)
   - `src/ai_assistant/llm/ollama_inventory.py` and `tests/unit/test_local_screening.py` (official `gemma3:1b-it-q4_K_M` manifest compatibility, cleanly formatted)
   - This report (`docs/phase-2/PERSONAL_LAPTOP_RUNTIME_ACCEPTANCE_HANDOFF.md`)
3. **DO NOT merge into `feature/P2` yet (Tier 2 — keep on a separate local topic/commissioning branch until live proof passes):**
   - `native/policy-enforcer/`, `native/sapi-host/`, `scripts/build_policy_enforcer.py`, `scripts/build_sapi_host.py`, `scripts/Install-LocalIsolationPolicy.ps1`, `scripts/Remove-LocalIsolationPolicy.ps1`, `native/policy-verifier/{Program,Qualification,WindowsInspection}.cs`, `src/ai_assistant/runtime/windows_job.py`, `src/ai_assistant/voice/{enrollment,jobs,sapi}.py`, and the new enforcer/SAPI integration tests in `tests/integration/test_policy_verifier_executable.py`.
   - *Reason:* `native/policy-verifier/Program.cs` removes the unconditional fail-closed `EFFECTIVE_ISOLATION_UNPROVEN` guard in favor of `VerifyEffectiveWfpIsolation()`, which has **not** yet been run against an Admin-installed WFP policy or live `LOCAL-NET-01`/`LOCAL-NET-02` traffic (and had a missed `gemma3` manifest check in `Qualification.cs` that had to be fixed here, plus the BFE read-DACL and `49152–65535` dynamic-port nuances noted in Section 5). Note: if you want the `ObserveProcess` `QueryFullProcessImageName` junction fix and `gemma3` manifest fix (`Qualification.cs`) on `feature/P2` immediately, cherry-pick only those two functions into `feature/P2` while keeping `Program.cs` fail-closed (`EFFECTIVE_ISOLATION_UNPROVEN`) until commissioning passes.
4. **Discard/unstage before committing (Tier 3):**
   - Unstage the 7 stale pre-sync staged files under `docs/reports/*.md` from `b34f49d` (`git restore --staged docs/reports`), which otherwise introduce obsolete verdicts and trailing-whitespace errors.
