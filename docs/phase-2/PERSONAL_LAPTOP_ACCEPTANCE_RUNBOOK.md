# Personal-Laptop Setup and Acceptance Runbook

**Document ID:** P2-05-RUNBOOK · **Target Host:** Owner personal Windows laptop (`D:\AI-Assistant`) · **Repository Branch:** `feature/P2` (via clean reviewed source/doc synchronization)

> [!IMPORTANT]
> **Mandatory operating invariants.** Do **not** run scored hardware benchmarks, live desktop interactions, microphone recording, speaker playback, package installs, binary/model downloads, or runtime enablement on the company laptop. Every provisioning, hardware, device, native mutation, and enablement step below requires explicit separate owner approval before execution on the personal laptop. Preserve the USD 30 monthly budget cap, USD 27 operational ceiling, USD 3 protected safety reserve, zero automatic cloud fallback, and default-disabled capability settings (`ALLOW_DESKTOP_ACTIONS=false`, `ALLOW_LOCAL_VOICE=false`, `ENABLE_DESKTOP_IPC_PROBE=false`).

---

## Pre-flight Checklist

- Confirm standard-user interactive console desktop logon (no administrator elevation, no RDP/Session 0).
- Confirm existing `.env` contains valid `LOCAL_API_TOKEN` and is protected outside Git; never print or commit `.env`, `data/*.db*`, raw billing exports, or company reports.
- Confirm Windows PowerShell 5.1 (or PowerShell 7+) and Python 3.12+ with `uv` installed.
- Never run Chromium E2E suites or `pytest` concurrently with scored HW-01 or VOICE-02 latency/resource measurements.

---

## Step 1 · Secure Git Synchronization and Locked Environment Verification

- **Prerequisites:** Reviewed clean transfer from company development checkout excluding `.env`, `data/`, binaries/models, raw billing exports, and company-host reports (`hw01-*-company-laptop-*.json`, `p1-08-company-laptop-*.md`, `p1-07-office-verification-*.md`).
- **Owner approval gate:** Owner approves target checkout state on personal laptop (`D:\AI-Assistant`).
- **Exact PowerShell commands:**

```powershell
Set-Location D:\AI-Assistant
git status --short
$env:UV_OFFLINE = '1'
$env:UV_NO_ENV_FILE = '1'
uv --no-cache lock --check --offline --python .venv\Scripts\python.exe
.\.venv\Scripts\python.exe -I -B -m pytest -q -ra --tb=short -p no:cacheprovider -o asyncio_default_fixture_loop_scope=function
```

- **Expected results:**
  - `git status --short` shows clean expected checkout with zero tracked `.env` or `data/*.db*` files.
  - `uv --no-cache lock --check --offline` exits `0` (`92` base packages locked before optional UIA/voice installs).
  - Offline test suite passes on personal host without unexpected path/privilege failures (per-user Git vs `Program Files\Git` and `SeCreateSymbolicLinkPrivilege` skips are verified against personal-laptop privileges before workspace/Git tool decisions).
  - Launchers accept explicit `-ProjectRoot` for a canonical checkout on a fixed NTFS volume, including a path with spaces. The file-backed listener stores its relative SQLite database under that checkout's protected `data` directory. Confirm the existing personal database still resolves under `D:\AI-Assistant\data` and that the ADR workspace and Git repository allowlists still point to their enrolled paths.
- **Failure / rollback handling:** Stop immediately if `lock --check` fails, unexpected files exist in working tree, or Phase 1 safety tests fail; do not proceed to runtime qualification until source and lockfile integrity match.

---

## Step 2 · Existing Ollama Installation and Model Inventory Verification

- **Prerequisites:** Local Ollama installation present on the personal laptop; no cloud proxy or cloud tags configured.
- **Owner approval gate:** Owner approval for local Ollama registry/inventory inspection (`offline` loopback check only).
- **Exact PowerShell commands:**

```powershell
$ollamaExe = (Get-Command ollama -ErrorAction Stop).Source
Get-AuthenticodeSignature $ollamaExe | Format-List Status, SignerCertificate
(Get-FileHash $ollamaExe -Algorithm SHA256).Hash
$env:OLLAMA_HOST = '127.0.0.1:11434'
$env:OLLAMA_NO_CLOUD = '1'
$env:OLLAMA_MAX_LOADED_MODELS = '1'
$env:OLLAMA_NUM_PARALLEL = '1'
$env:NO_PROXY = '*'
$env:HTTP_PROXY = ''
$env:HTTPS_PROXY = ''
$env:ALL_PROXY = ''
ollama --version
ollama list
ollama ps
Get-NetTCPConnection -LocalPort 11434,8000 -ErrorAction SilentlyContinue | Format-Table LocalAddress,LocalPort,State,OwningProcess
```

- **Expected results:**
  - Valid Authenticode signature on `ollama.exe` and recorded SHA-256.
  - Only `127.0.0.1:11434` listener (never `0.0.0.0` or LAN address).
  - Exact candidate tags present: `qwen2.5:1.5b-instruct-q4_K_M` and `qwen2.5:3b-instruct-q4_K_M`, zero `:cloud` tags, and their GGUF blob SHA-256 digests match `src/ai_assistant/llm/profiles.py`.
- **Failure / rollback handling:** If `0.0.0.0:11434` is bound or proxies are set, stop `ollama`, clear conflicting user/system env vars, restart scoped loopback process only, and re-verify before testing.

---

## Step 3 · Phase 1 LOCAL-NET-01 / LOCAL-NET-02 Actual-Runtime Qualification

- **Prerequisites:** Step 2 complete; Windows Firewall / Packet Monitor (`pktmon`) or Sysinternals/NetMon inspection authorized by owner without weakening host security controls.
- **Owner approval gate:** Explicit owner authorization for LOCAL-NET-01 control sink verification and actual `ollama.exe` OS-isolation run.
- **Exact PowerShell commands:**

```powershell
$env:UV_OFFLINE = '1'
$env:UV_NO_ENV_FILE = '1'
.\.venv\Scripts\python.exe -I -B -m pytest -q -ra --tb=short -p no:cacheprovider tests\integration\test_local_network_isolation.py
# Capture packet/connection evidence for the live Ollama runner process during a synthetic loopback prompt
.\.venv\Scripts\python.exe -I -B -m ai_assistant.llm.hw_benchmark --inspect-host
```

- **Expected results:**
  - Control probe confirms synthetic LAN/DNS sinks are reachable from an unconfined process while OS isolation (`LOCAL-NET-01`) blocks all non-loopback IPv4/IPv6/DNS traffic and proxy/redirect egress from the enrolled `ollama.exe` runtime and its runner child.
  - Application boundary checks (`LOCAL-NET-02`) reject `:cloud` tags, tampered SHA-256 digests, LAN hosts, HTTP redirects, env proxies, and unknown runner identities cleanly with zero cloud fallback.
- **Failure / rollback handling:** If OS-level egress isolation cannot be proved for `ollama.exe`, record `LOCAL-NET-01 = BLOCKED/FAIL` and keep `ENABLE_LOCAL_INFERENCE=false`.

---

## Step 4 · HW-01 Using Corrected Collector and Approved Thresholds

- **Prerequisites:** Step 3 (`LOCAL-NET-01` and `LOCAL-NET-02`) passed, idle host on AC power with >= 4 GiB free RAM, no concurrent browsers or pytest runs, and owner-approved threshold profile loaded in `hw_benchmark.py`.
- **Owner approval gate:** Separate owner approval for threshold freeze and each model's scored acceptance run (`qwen2.5:1.5b-instruct-q4_K_M`, then `qwen2.5:3b-instruct-q4_K_M`).
- **Exact PowerShell commands:**

```powershell
# Run one model at a time on an otherwise idle personal laptop (DO NOT run concurrently with pytest/Chrome)
.\.venv\Scripts\python.exe -I -B -m ai_assistant.llm.hw_benchmark `
  --run-acceptance `
  --model qwen2.5:1.5b-instruct-q4_K_M `
  --local-net-01-passed `
  --local-net-02-passed `
  --output docs\reports\hw01-1.5b-personal-acceptance.json

.\.venv\Scripts\python.exe -I -B -m ai_assistant.llm.hw_benchmark `
  --run-acceptance `
  --model qwen2.5:3b-instruct-q4_K_M `
  --local-net-01-passed `
  --local-net-02-passed `
  --output docs\reports\hw01-3b-personal-acceptance.json
```

- **Expected results:**
  - `5` cold + `20` warm runs per workload with continuous CPU/RAM tracking, monotonic TTFT p95, prompt/decode throughput, direct-skill latency, English & multilingual accuracy, tool JSON validity, cancellation quiescence, `ollama ps` unload proof, and foreground latency ratio measured with zero placeholder constants.
  - Command exits `0` and verdict `status == "PASS"` for the selected candidate model.
- **Failure / rollback handling:** If either model misses any frozen threshold or shows missing measurements (`verdict != "PASS"`), do **not** weaken thresholds silently; keep `ENABLE_LOCAL_INFERENCE=false` or obtain explicit owner approval before recalibrating thresholds.

---

## Step 5 · Cloud Billing Reconciliation (No Unnecessary Paid Calls)

- **Prerequisites:** Existing local SQLite ledger (`D:\AI-Assistant\data\assistant.db` or test ledger) and downloaded official OpenAI & Google Cloud CSV/JSON billing exports for the active month (`YYYY-MM`, e.g. `2026-12`).
- **Owner approval gate:** Owner provides sanitized exported billing reports locally; zero paid model requests sent.
- **Exact PowerShell commands:**

```powershell
$env:UV_OFFLINE = '1'
$env:UV_NO_ENV_FILE = '1'
.\.venv\Scripts\python.exe -I -B -m pytest -q -ra --tb=short -p no:cacheprovider tests\integration\test_billing_reconciliation.py

# Reconcile OpenAI ledger (substitute actual local export path and month)
.\.venv\Scripts\python.exe -I -B -m ai_assistant.llm.reconciliation `
  --database D:\AI-Assistant\data\assistant.db `
  --provider openai `
  --month 2026-12 `
  --export-file D:\AI-Assistant\tmp\openai-usage-2026-12.csv `
  --archive D:\AI-Assistant\data\reconciliation-archive.json

# Reconcile Gemini ledger
.\.venv\Scripts\python.exe -I -B -m ai_assistant.llm.reconciliation `
  --database D:\AI-Assistant\data\assistant.db `
  --provider gemini `
  --month 2026-12 `
  --export-file D:\AI-Assistant\tmp\gemini-usage-2026-12.csv
```

*(Note: omit `--output` if unsupported and redirect stdout only after confirming credential redaction; CLI prints sanitized JSON summary via `print(report.model_dump_json(indent=2))` and accepts `--archive <path>` for provenance.)*
- **Exact supported `reconciliation` CLI flags:** `--database`, `--provider`, `--month`, `--export-file`, `--format`, `--account-id`, `--archive`.
- **Expected results:** `status` is `VERIFIED_REQUEST_LEVEL` or `VERIFIED_AGGREGATE`, `delta_micro_usd == 0` (or explained rounding tolerance), total settled + active holds <= USD 27.00, USD 3.00 reserve untouched, zero unresolved unexpected holds.
- **Failure / rollback handling:** On `DISCREPANCY` or `UNRESOLVED_LEDGER_HOLD`, keep live cloud providers disabled until resolved and archive discrepancy findings cleanly.

---

## Step 6 · Approved Optional Dependency Installation (`comtypes 1.5.0`)

- **Prerequisites:** Explicit owner review of proposed `pyproject.toml` extras (`desktop-uia` / `voice-win` specifying `comtypes>=1.5.0,<1.6; sys_platform == 'win32'`).
- **Owner approval gate:** Mandatory explicit owner approval before editing `pyproject.toml`, resolving `uv.lock`, or installing wheels.
- **Exact PowerShell commands:**

```powershell
# Run ONLY after owner approves updating pyproject.toml and resolving uv.lock:
uv lock
uv sync --frozen --extra desktop-uia --extra voice-win

# Provision reviewed UIA type library cache once in the dedicated COM MTA worker:
.\.venv\Scripts\python.exe -I -B -c "import comtypes, comtypes.client as cc; uia = cc.GetModule('UIAutomationCore.dll'); print(comtypes.__version__, uia.__name__)"
```

- **Expected results:**
  - `comtypes` version `1.5.0` resolves with verified PyPI SHA-256 hashes and Windows-only marker (`sys_platform == 'win32'`).
  - `ComtypesControls.from_provisioned_mta()` loads pre-generated `comtypes.gen.UIAutomationClient` without runtime compilation errors on Python 3.12 (and Python 3.13 if targeted).
- **Failure / rollback handling:** Revert `pyproject.toml` and `uv.lock` via Git (`git restore pyproject.toml uv.lock`) and run `uv sync --frozen` if any version conflict, unexpected transitive dependency, or COM MTA wrapper fault occurs.

---

## Step 7 · Native Windows IPC and Job Object Qualification

- **Prerequisites:** Unlocked interactive console logon, standard non-admin user token, Step 6 optional dependency approved (or baseline without UIA for pure probe tests).
- **Owner approval gate:** Owner approves running disposable local Windows named-pipe & Job Object qualification tests (`test_desktop_ipc.py` plus live `WindowsAgentEndpoint` smoke).
- **Exact PowerShell commands:**

```powershell
$env:UV_OFFLINE = '1'
$env:UV_NO_ENV_FILE = '1'
.\.venv\Scripts\python.exe -I -B -m pytest -q -ra --tb=short -p no:cacheprovider -o asyncio_default_fixture_loop_scope=function tests\integration\test_desktop_ipc.py tests\integration\test_p2_integration.py
```

- **Expected results:**
  - `WindowsPipe.server` enforces explicit logon-SID DACL `D:P(A;;0x00100083;;;S-1-5-5-...)` and `FILE_FLAG_FIRST_PIPE_INSTANCE`.
  - Unauthorized second instance or foreign session fails closed; `WindowsIdentity` verifies pinned PID, creation timestamp, normalized executable path, console logon, and standard integrity (`S-1-16-8192`).
  - The monotonic 10-second startup budget includes a 3-second launch allowance, up to 8 seconds of pipe connection, mutual authentication, and an authenticated readiness response. Ordinary IPC retains the 2-second default per-frame deadline. Exercise early child exit, Emergency Stop before readiness, late readiness rejection, and cleanup independently.
  - The child joins the Job Object while suspended. Cleanup confirms that the full job is empty within its separate 3-second supervision budget and quarantines unconfirmed cleanup.
- **Failure / rollback handling:** Keep `ENABLE_DESKTOP_IPC_PROBE=false` and `ALLOW_DESKTOP_ACTIONS=false`; fail closed on any handle leak or unconfirmed job quiescence.

---

## Step 8 · Desktop Observation and Native Invocation / Stop Proof (Owner Decision Required)

- **Prerequisites:** Step 6 & Step 7 passed; ADR-0005 / ADR-0007 review of the P2-05 native UIA invocation gap completed.
- **Owner approval gate:** Owner must explicitly select and sign off on **Architectural Alternative A** (cooperative fixture-enforced single-use invocation token/event) OR **Architectural Alternative B** (explicit ADR-0005/ADR-0007 boundary amendment marking post-claim calls `UNKNOWN_OUTCOME` + immediate Job termination + verifier-only reconciliation) before any real `Invoke()` wrapper is ever introduced.
- **Exact PowerShell commands (Read-only `WindowsIndicatorReader` live window check):**

```powershell
# Launch isolated disposable Indicator Fixture window manually or under controlled harness:
.\.venv\Scripts\python.exe -I -B tests\fixtures\windows_indicator.py
# In separate interactive console terminal under same user logon, inspect COM/Win32 identity read-only:
.\.venv\Scripts\python.exe -I -B -c "from ai_assistant.desktop.target import WINDOW_CLASS; print('Fixture target class:', WINDOW_CLASS)"
```

- **Expected results:**
  - Read-only `WindowsIndicatorReader` identifies `AIAssistant.P2.Indicator.v1` top-level window, child IDs `1101` (`Off`) and `1102` (`Set On` with `Invoke` pattern), and rejects lookalike windows, stale HWNDs, wrong PIDs, desktop locks, and non-console sessions.
  - Real UIA mutation remains disabled (`native_mutation_enabled=False`) unless/until Alternative A or B is approved and proven with barrier tests on real UIA COM execution.
- **Failure / rollback handling:** Keep real desktop mutation permanently disabled (`ALLOW_DESKTOP_ACTIONS=false`) if the chosen stop-ordering proof fails or shows delayed post-quiescence UIA invocation without detection.

---

## Step 9 · Controlled Indicator Fixture Qualification

- **Prerequisites:** Step 8 approved for disposable harmless Indicator Fixture testing on the personal laptop.
- **Owner approval gate:** Owner explicitly authorizes isolated Indicator Fixture qualification run (`R1` observe and approved `R3` transition only if Alternative A/B approved).
- **Exact PowerShell commands:**

```powershell
$env:UV_OFFLINE = '1'
$env:UV_NO_ENV_FILE = '1'
.\.venv\Scripts\python.exe -I -B -m pytest -q -ra --tb=short -p no:cacheprovider -o asyncio_default_fixture_loop_scope=function tests\integration\test_desktop_execution.py
```

- **Expected results:**
  - `fixture.observe_indicator` succeeds scoped without approval prompt and verifies read-only state.
  - Lookalike window injection, target drift, expired/mismatched approvals, emergency stop, cancel, disconnect, and restart all fail closed (`NOT_EXECUTED` pre-claim or `UNKNOWN_OUTCOME` post-launch with zero automatic replay).
- **Failure / rollback handling:** Close fixture process cleanly (`0` remaining processes in job), preserve `ALLOW_DESKTOP_ACTIONS=false`, and resolve any target-resolution instability before proceeding.

---

## Step 10 · `whisper.cpp v1.8.4` Executable and Model Provisioning

- **Prerequisites:** Dedicated protected local asset folder outside repository history (e.g., `D:\AI-Assistant\vendor\whisper-cpp-v1.8.4\`); Step 6 optional COM packages approved if testing full audio stack together.
- **Owner approval gate:** Owner downloads/verifies `whisper.cpp v1.8.4` CPU release and `ggml-tiny.en.bin` / `ggml-base.en.bin` models offline before any execution.
- **Exact PowerShell commands:**

```powershell
$whisperDir = 'D:\AI-Assistant\vendor\whisper-cpp-v1.8.4'
Get-ChildItem $whisperDir | ForEach-Object {
    [PSCustomObject]@{
        File = $_.Name
        Bytes = $_.Length
        SHA256 = (Get-FileHash $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
    }
} | Format-Table -AutoSize

# Verify the fixed arguments offline on synthetic mono 16 kHz WAV generated in memory.
# -m <absolute-enrolled-model> -f - -of unused -l en -t 2 -ng -nt -np
# Run with explicit firewall/offline isolation active once enrolled digests are recorded.
```

- **Expected results:**
  - Verified immutable SHA-256 digests for `whisper-cli.exe`, companion DLLs, `ggml-tiny.en.bin` (~75 MiB), and `ggml-base.en.bin` (~142 MiB).
  - `WhisperArtifacts.validate()` succeeds strictly and fails closed whenever digest/symlink/size differs.
  - With v1.8.4, the explicit `-of unused` preserves stdout segment callbacks for stdin input. Keep every file-output flag off and check that the working directory, artifact directory, and temp area gain no audio or transcript files. Verify a bounded UTF-8 transcript for the speech fixture, a separate silence result, and a distinct error for child failure, including a zero exit with the CLI's stdin-read error. [Tagged v1.8.4 CLI source](https://github.com/ggml-org/whisper.cpp/blob/v1.8.4/examples/cli/cli.cpp)
- **Failure / rollback handling:** Remove unverified binaries immediately; if `whisper-cli.exe` requires an intermediate file or external network DLL resolution, keep local STT disabled.

---

## Step 11 · VOICE-02 Microphone, Transcription, and Speech Qualification

- **Prerequisites:** Step 6 (`comtypes 1.5.0`), Step 7 (authenticated per-user IPC), and Step 10 (`whisper.cpp v1.8.4` + models) completed; enrolled physical microphone and speaker/headphone IDs plus local SAPI voice token recorded privately.
- **Owner approval gate:** Owner authorizes VOICE-02 hardware test matrix (`tiny.en` and `base.en`) under frozen `VOICE_02_ACCEPTANCE.md` thresholds.
- **Exact PowerShell commands:**

```powershell
# Enumerate local SAPI voices and output tokens read-only without persisting private device IDs to Git:
.\.venv\Scripts\python.exe -I -B -c "import comtypes.client as cc; v = cc.CreateObject('SAPI.SpVoice'); print('Voices:', [t.GetDescription() for t in v.GetVoices()]); print('Outputs:', [t.GetDescription() for t in v.GetAudioOutputs()])"

# Run full offline audio bridge and synthetic WASAPI/Whisper/SAPI lifecycle tests first:
.\.venv\Scripts\python.exe -I -B -m pytest -q -ra --tb=short -p no:cacheprovider tests\integration\test_voice_conversation.py tests\integration\test_p2_integration.py
```

- **Expected results (per [VOICE_02_ACCEPTANCE.md](VOICE_02_ACCEPTANCE.md)):**
  - English WER <= 15% quiet / <= 25% room noise; indicator ready latency p95 <= 500 ms; 10 s clip STT latency p95 <= 8 s; 30 s hard limit <= 20 s; speech child peak <= 768 MiB; SAPI intelligibility >= 18/20; capture cancel & stop-speaking p95 <= 500 ms with job quiescence <= 2 s.
  - Zero raw `.wav`/`.pcm` files on disk, zero raw PCM frames over IPC, zero outbound network packets, and `local_slot` serialization with Ollama confirmed.
- **Failure / rollback handling:** Keep `ALLOW_LOCAL_VOICE=false` on any WER, latency, stop-speaking, retention, or OS egress failure.

---

## Step 12 · Real Chromium End-to-End Verification

- **Prerequisites:** Steps 1–11 clean on personal laptop; Chrome/Edge closed from unnecessary background memory pressure (`>= 4 GiB` free RAM recommended).
- **Owner approval gate:** Owner authorizes isolated loopback Chromium E2E test execution.
- **Exact PowerShell commands:**

```powershell
$env:UV_OFFLINE = '1'
$env:UV_NO_ENV_FILE = '1'
$env:P104_RUN_BROWSER_FIXTURE = '1'
.\.venv\Scripts\python.exe -I -B -m pytest -q -ra --tb=short -p no:cacheprovider -o asyncio_default_fixture_loop_scope=function `
  tests\integration\test_browser_chat.py tests\integration\test_live_browser_chat.py tests\integration\test_local_ollama_chat.py `
  -k "browser or chromium or voice_synthetic"

node --test tests\unit\voice_browser.test.cjs
node --check src\ai_assistant\api\web\chat.js
```

- **Expected results:** All headless Chromium tests pass (`38+` tests, exit `0`) including pairing, CSP/XSS safety, session expiry, synthetic push-to-talk/preview/confirm/spoken-reply with `navigator.mediaDevices` disabled, plus passing Node JS harness checks.
- **Failure / rollback handling:** Inspect `chromium-stderr.log` on early exit; never pass `--no-sandbox` in production/acceptance configs or add retry loops.

---

## Step 13 · Final Integrated Application Testing

- **Prerequisites:** All previous steps passing and documented with sanitized evidence under `docs/reports/` or `docs/phase-2/`.
- **Owner approval gate:** Owner authorizes integrated offline + controlled qualification suite verification.
- **Exact PowerShell commands:**

```powershell
$env:UV_OFFLINE = '1'
$env:UV_NO_ENV_FILE = '1'
$env:P104_RUN_BROWSER_FIXTURE = '0'
.\.venv\Scripts\python.exe -I -B -m pytest -q -ra --tb=short -p no:cacheprovider -o asyncio_default_fixture_loop_scope=function
.\.venv\Scripts\ruff.exe check --no-cache src tests
.\.venv\Scripts\ruff.exe format --check --no-cache src tests
$mypyCache = Join-Path $env:TEMP "mypy-cache-$([guid]::NewGuid())"
.\.venv\Scripts\python.exe -I -B -m mypy --cache-dir $mypyCache
Remove-Item -Recurse -Force $mypyCache -ErrorAction SilentlyContinue
git diff --check
```

- **Expected results:** Zero failures across all tests applicable on the personal laptop, clean Ruff lint/format, clean strict mypy, clean `git diff --check`, and offline lockfile verified.
- **Failure / rollback handling:** Remediate any regression before presenting the final Phase 2 acceptance evidence package.

---

## Step 14 · Separate Capability Enablement Decisions

Each capability requires its **own** explicit owner sign-off and configuration update after verifying its dependencies and acceptance report; enabling one does **not** enable any other:

1. **Local Ollama Inference (`ENABLE_LOCAL_INFERENCE=true`):** Requires Step 2 + Step 3 (`LOCAL-NET-01/02`) + Step 4 (`HW-01 PASS` for chosen model digest) + launcher verification via `scripts\Start-OllamaAssistant.ps1`.
2. **Live OpenAI / Gemini Browser Chat (`ENABLE_LIVE_CHAT=true`, optionally `ENABLE_UNIFIED_CHAT=true`):** Requires valid `.env` API keys + Step 5 billing reconciliation (`<= USD 27.00` operational ceiling, `USD 3.00` reserve intact) + `scripts\Start-LiveAssistant.ps1` / `scripts\Start-UnifiedAssistant.ps1`. Keep `ALLOW_CLOUD_FALLBACK=false`.
3. **Scoped Desktop UIA Fixture Execution (`ALLOW_DESKTOP_ACTIONS=true`):** **Blocked pending** Step 6 + Step 7 + Step 8 (explicit owner selection of Alternative A or B + real UIA stop proof) + Step 9 (`Indicator Fixture PASS`). Even once approved, remains scoped strictly to allowlisted fixture targets.
4. **Local Push-to-Talk Voice (`ALLOW_LOCAL_VOICE=true`):** **Blocked pending** Step 6 + Step 7 + Step 10 (`whisper.cpp v1.8.4` & model SHA-256) + Step 11 (`VOICE-02 PASS`) + OS egress check (`LOCAL-NET-01` for `whisper-cli.exe`).
