# AI-Assistant

Local-first, permission-controlled personal assistant for Windows 11 x64 (PowerShell 5.1 or PowerShell 7). Works from any canonical local fixed-drive checkout directory (including paths containing spaces) without modifying source code.

> **Supported platform**: Windows 11 x64 (build `22000+`, `AMD64`). macOS, Linux, and Windows ARM are **not** supported or verified.

## Quick Start — Portable Setup

1. **Inspect your hardware and installation plan (read-only, zero changes):**
   ```powershell
   .\scripts\Setup-AIAssistant.ps1 -Mode Plan
   ```
   Optional capabilities (comma-separated): `core`, `cloud`, `local`, `voice`, `browser`, `coding-agent` (future, deferred).
   ```powershell
   .\scripts\Setup-AIAssistant.ps1 -Mode Plan -Capabilities core,cloud,browser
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

All modes bind strictly to `http://127.0.0.1:8000/` with an ephemeral owner token and one-use browser pairing code.

- **Offline mode** (mock chat, approved workspace document retrieval, health task, Emergency Stop; no cloud keys required):
  ```powershell
  .\scripts\Start-LocalAssistant.ps1 -ProjectRoot "$PWD" -DatabaseUrl sqlite:///./data/assistant.db
  ```
- **Live mode** (cloud providers + Tavily Researcher Free Tier web research from owner-protected `.env`):
  ```powershell
  .\scripts\Start-LiveAssistant.ps1 -EnvFile "$PWD\.env"
  ```
- **Hybrid mode** (ADR-0011 central process with isolated workers):
  ```powershell
  .\scripts\Start-UnifiedAssistant.ps1 -EnvFile "$PWD\.env"
  ```

Type `pair` in the launcher terminal for a fresh pairing code, or `stop` for graceful shutdown.

## Configuration & Security

- Use `.env.example` as the settings reference. Never commit `.env` or API keys to Git.
- `ALLOWLISTED_WORKSPACE_ROOT` and `ISOLATED_TEST_REPOSITORY` resolve dynamically to `<project-root>\workspace` and `<project-root>\workspace\demo-project` by default (no hardcoded drive letters required).
- API keys (`OPENAI_API_KEY`, `GEMINI_API_KEY`, `DEEPSEEK_API_KEY`, `TAVILY_API_KEY`) must be entered privately by the user inside an owner-ACL protected `.env` file.
- Hardware detection does **not** grant production commissioning: Direct (`llama.cpp`), legacy Ollama isolation, public Chromium browsing, and local voice (`ALLOW_LOCAL_VOICE=false`) retain their existing security and commissioning gates.

## Documentation

- [Roadmap & gates](docs/08_ROADMAP_AND_GATES.md)
- [Architecture](docs/03_ARCHITECTURE.md) and [threat model](docs/04_SECURITY_AND_THREAT_MODEL.md)
- [P3-03B-UI acceptance report](docs/phase-3/P3_03B_UI_ACCEPTANCE.md)
- [Personal-laptop acceptance runbook](docs/phase-2/PERSONAL_LAPTOP_ACCEPTANCE_RUNBOOK.md)
