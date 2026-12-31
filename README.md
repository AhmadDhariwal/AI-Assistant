# AI-Assistant

Local-first, permission-controlled personal assistant for Windows 11 x64 (PowerShell 5.1 or PowerShell 7). Works from any canonical local fixed-drive checkout directory (including paths containing spaces) without modifying source code.

> **Supported platform**: Windows 11 x64 (build `22000+`, `AMD64`). macOS, Linux, and Windows ARM are **not** supported or verified.

## Quick Start — Portable Setup

1. **Inspect your hardware and installation plan (read-only, zero changes):**
   ```powershell
   .\scripts\Setup-AIAssistant.ps1 -Mode Plan
   ```
   Optional capabilities (comma-separated): `core`, `cloud`, `local`, `voice`, `browser`, `frontend`, `coding-agent` (commissioning pending).
   ```powershell
   .\scripts\Setup-AIAssistant.ps1 -Mode Plan -Capabilities core,cloud,browser,frontend
   ```

2. **Provision missing dependencies with explicit permission (zero-cost default):**
   ```powershell
   .\scripts\Setup-AIAssistant.ps1 -Mode Install
   ```
   - Uses `uv sync --locked` against the checked-in `uv.lock` (pass `-Offline` for offline caches).
   - Never silently installs, upgrades, elevates privileges, modifies `.env`, or overwrites `data\assistant.db`.
   - Skips compatible dependencies already installed (idempotent).
   - Runs a disposable readiness smoke test (`python -m ai_assistant`) using an ephemeral random `LOCAL_API_TOKEN`.

3. **Hardware capability check (read-only, advisory only — never commissions):**
   ```powershell
   .\.venv\Scripts\python.exe -m ai_assistant.runtime.hardware
   ```

## Launch Modes

All five launchers default to the **Angular Studio v3.1** frontend (Cloud Blue & Soft Iris / Midnight Iris dark theme) on `http://127.0.0.1:8000/`. No permanently running Node.js dev server is required.

- **Offline mock mode** (`ap-mp` / `Start-LocalAssistant.ps1` — simulated chat, approved workspace document retrieval, health task, Emergency Stop; isolated `data\studio-mock.db`; no cloud keys required):
  ```powershell
  .\scripts\Start-LocalAssistant.ps1
  ```
- **Cloud mode** (`ap-clp` / `Start-LiveAssistant.ps1` — cloud providers + Tavily Researcher Free Tier web research from owner-protected `.env`; requires **`ENABLE_LIVE_CHAT=true`** in `.env` and per-turn destination/cost consent):
  ```powershell
  .\scripts\Start-LiveAssistant.ps1 -EnvFile "$PWD\.env"
  ```
- **Hybrid mode** (`ap-hp` / `Start-UnifiedAssistant.ps1` — ADR-0011 central process with isolated workers; requires an explicit `HYBRID_PROFILE` in `.env` and explicit model selection):
  ```powershell
  .\scripts\Start-UnifiedAssistant.ps1 -EnvFile "$PWD\.env"
  ```
- **Commissioned local modes** (`ap-lp` / `Start-DirectAssistant.ps1` and `Start-OllamaAssistant.ps1` — Direct `llama.cpp` and local Ollama evaluation; **host-specific commissioning required**, never enabled automatically by hardware detection):
  ```powershell
  .\scripts\Start-OllamaAssistant.ps1
  .\scripts\Start-DirectAssistant.ps1
  ```

### Owner Sign-In, Enrollment & Recovery

Studio v3.1 uses a single-owner password vault (`data\<db>.owner.db`) with PBKDF2-HMAC-SHA256 verification, an HttpOnly `__Host-studio` session cookie, and a CSRF binding header:

- **Initial enrollment (`Create owner account`)**: Type `pair` in the launcher terminal to print a one-time 22-character pairing code (60 s TTL). Enter that code and choose a password (15–256 characters) on `http://127.0.0.1:8000/`.
- **Ordinary sign-in (`Sign in`)**: Unlock with your owner password. Check **Remember this device for 7 days** for a remembered browser session across restarts (per-device revocation is available in **Settings**).
- **Recovery (`Recover account`)**: Type `pair` in the launcher terminal, enter the one-time recovery code, and set a new password. Recovery signs out every previously remembered device.

### Short commands

Load the module once per PowerShell session. It works in PowerShell 5.1 and 7.

```powershell
Import-Module .\scripts\Studio.psm1 -DisableNameChecking
```

| Command | Purpose |
| --- | --- |
| `ap-mp` | Offline **mock** mode (`data\studio-mock.db`) |
| `ap-clp` | **Cloud** mode (`ENABLE_LIVE_CHAT=true` + per-turn consent) |
| `ap-hp` | **Hybrid** mode (explicit `HYBRID_PROFILE` + explicit selection) |
| `ap-lp` | **Commissioned local** Direct mode (gated; host commissioning required) |
| `ap-status`, `ap-doctor` | Show state and check configuration without changing it |
| `ap-setup`, `ap-stop` | Read-only setup plan, or graceful shutdown |

### Rollback & Automatic Fallback to Legacy UI

- Pass `-UiFrontend legacy` to any launcher to open the preserved legacy interface explicitly (or set `UI_FRONTEND=legacy`):
  ```powershell
  .\scripts\Start-LocalAssistant.ps1 -UiFrontend legacy
  ```
- If Angular production assets under `frontend\dist\ai-assistant\browser\` are missing or incomplete, FastAPI automatically falls back to the legacy UI with a structured warning log.

Type `pair` in the launcher terminal for a fresh pairing code, or `stop` for graceful shutdown.

## Using the assistant

Choose **Auto** in Chat and describe what you need. Ordinary questions are answered as conversation.
Requests such as "Check system health" or "Find the authentication code, research it and fix it"
show a plan first.

1. Review the plan. Edit its steps if needed, or choose **Cancel**.
2. Optionally ask a model for a better plan. You see the exact text, destination and maximum cost
   before one request is sent.
3. Start the plan. Local steps run, then it stops at each step that needs your decision.
4. Approve research, synthesis, coding execution and patch application separately.

To pick up earlier work, use phrases such as "Continue the previous task" or "What tasks are still
pending?". Restarting the application never resumes work or reuses an approval. After updating the
code, restart the application so the server and the built frontend match.

## Configuration & Security

- Use `.env.example` as the settings reference. Never commit `.env` or API keys to Git.
- `ALLOWLISTED_WORKSPACE_ROOT` and `ISOLATED_TEST_REPOSITORY` resolve dynamically to `<project-root>\workspace` and `<project-root>\workspace\demo-project` by default (no hardcoded drive letters required).
- API keys (`OPENAI_API_KEY`, `GEMINI_API_KEY`, `DEEPSEEK_API_KEY`, `TAVILY_API_KEY`) must be entered privately by the user inside an owner-ACL protected `.env` file.
- Hardware detection does **not** grant production commissioning: Direct (`llama.cpp`), legacy Ollama isolation, public Chromium browsing, local voice (`ALLOW_LOCAL_VOICE=false`), and specialist coding agents (e.g., Codex LPAC/WFP isolation) retain host-specific commissioning gates. Attestations are bound to the individual machine and cannot be copied between hosts.

## Documentation

- [Product plan (Computer Control & voice)](docs/11_PRODUCT_PLAN.md)
- [Roadmap & gates](docs/08_ROADMAP_AND_GATES.md)
- [Assistant orchestration acceptance (P3-05E offline)](docs/phase-3/P3_05E_ACCEPTANCE.md), [P3-05E live acceptance](docs/phase-3/P3_05E_LIVE_ACCEPTANCE.md), and [workflow API](docs/06_TOOL_AND_API_CONTRACTS.md#workflow-api-p3-05e)
- [Studio v3.1 design acceptance](docs/frontend/P3_UI_STUDIO_V31_ACCEPTANCE.md) and [portable frontend build guide](docs/frontend/PORTABLE_BUILD_AND_DEV.md)
- [Architecture](docs/03_ARCHITECTURE.md) and [threat model](docs/04_SECURITY_AND_THREAT_MODEL.md)
- [P3-04B Codex readiness & commissioning plan](docs/phase-3/P3_04B_READINESS.md)
- [P3-04C coding workflow acceptance](docs/phase-3/P3_04C_ACCEPTANCE.md)
- [P3-03B-UI acceptance report](docs/phase-3/P3_03B_UI_ACCEPTANCE.md)
- [Personal-laptop acceptance runbook](docs/phase-2/PERSONAL_LAPTOP_ACCEPTANCE_RUNBOOK.md)
