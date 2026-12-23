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

All five launchers default to the **Angular Studio v2** frontend on `http://127.0.0.1:8000/` with an ephemeral owner token and one-use browser pairing code. No permanently running Node.js dev server is required.

- **Offline mode** (mock chat, approved workspace document retrieval, health task, Emergency Stop; no cloud keys required):
  ```powershell
  .\scripts\Start-LocalAssistant.ps1
  ```
- **Live mode** (cloud providers + Tavily Researcher Free Tier web research from owner-protected `.env`):
  ```powershell
  .\scripts\Start-LiveAssistant.ps1 -EnvFile "$PWD\.env"
  ```
- **Hybrid mode** (ADR-0011 central process with isolated workers):
  ```powershell
  .\scripts\Start-UnifiedAssistant.ps1 -EnvFile "$PWD\.env"
  ```
- **Local Ollama / Direct evaluation modes**:
  ```powershell
  .\scripts\Start-OllamaAssistant.ps1
  .\scripts\Start-DirectAssistant.ps1
  ```

### Short commands

Load the module once per PowerShell session. It works in PowerShell 5.1 and 7.

```powershell
Import-Module .\scripts\Studio.psm1 -DisableNameChecking
```

| Command | Purpose |
| --- | --- |
| `ap-mp`, `ap-clp`, `ap-hp`, `ap-lp` | Start in mock, cloud, hybrid or local mode |
| `ap-status`, `ap-doctor` | Show state and check configuration without changing it |
| `ap-setup`, `ap-stop` | Set up, or stop gracefully |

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
- Hardware detection does **not** grant production commissioning: Direct (`llama.cpp`), legacy Ollama isolation, public Chromium browsing, and local voice (`ALLOW_LOCAL_VOICE=false`) retain their existing security and commissioning gates.

## Documentation

- [Roadmap & gates](docs/08_ROADMAP_AND_GATES.md)
- [Assistant orchestration acceptance (P3-05E)](docs/phase-3/P3_05E_ACCEPTANCE.md) and [workflow API](docs/06_TOOL_AND_API_CONTRACTS.md#workflow-api-p3-05e)
- [Architecture](docs/03_ARCHITECTURE.md) and [threat model](docs/04_SECURITY_AND_THREAT_MODEL.md)
- [Angular cutover acceptance (P3-UI-03)](docs/frontend/P3_UI_03_ACCEPTANCE.md) and [portable frontend build guide](docs/frontend/PORTABLE_BUILD_AND_DEV.md)
- [P3-04B Codex readiness & commissioning plan](docs/phase-3/P3_04B_READINESS.md)
- [P3-03B-UI acceptance report](docs/phase-3/P3_03B_UI_ACCEPTANCE.md)
- [Personal-laptop acceptance runbook](docs/phase-2/PERSONAL_LAPTOP_ACCEPTANCE_RUNBOOK.md)
