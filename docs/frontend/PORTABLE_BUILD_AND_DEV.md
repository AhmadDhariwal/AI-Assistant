# Portable Build & Development Instructions (Angular 21 Frontend)

## Prerequisites
- **Node.js**: `^20.19.0 || ^22.12.0 || >=24.0.0` (verified host: `v24.19.0`)
- **npm**: `>=10.0.0` (verified host: `11.17.0`)
- **Do NOT install global `@angular/cli`**. All CLI tools are installed locally inside `frontend/node_modules/`.
- **Legacy fallback**: Python 3.12 + `uv` backend runs the legacy UI without Node.js.

## Default Production Launch & Legacy Rollback
Angular Studio v2 is the **default frontend** across `config.py` (`UI_FRONTEND=angular`) and all five `Start-*Assistant.ps1` launchers. Production uses static assets in `frontend/dist/ai-assistant/browser/` served directly by FastAPI with **no persistent Node.js server**.

```powershell
# Default (Angular Studio v2)
.\scripts\Start-LocalAssistant.ps1

# Explicit rollback to legacy UI
.\scripts\Start-LocalAssistant.ps1 -UiFrontend legacy

# Permission-gated frontend provisioning plan
.\scripts\Setup-AIAssistant.ps1 -Mode Plan -Capabilities core,frontend
```

If `frontend/dist/ai-assistant/browser/` is missing or incomplete, FastAPI automatically falls back to the legacy UI (`src/ai_assistant/api/web/`).

## Reproducible Setup (Windows PowerShell)
```powershell
Set-Location .\frontend
npm ci
```

## Local Development Server (with FastAPI Dev Proxy)
1. Start the offline FastAPI backend in terminal 1:
   ```powershell
   .\scripts\Start-LocalAssistant.ps1 -ProjectRoot . -DatabaseUrl sqlite:///./data/assistant.db
   ```
2. Start the Angular dev server in terminal 2 (proxies `/api` and `/health` to `http://127.0.0.1:8000` with matching `Origin` and `Sec-Fetch-Site` headers):
   ```powershell
   Set-Location .\frontend
   npm start
   ```
   Open the local URL printed by Vite/Angular CLI (`http://127.0.0.1:4200`).

## Unit & Component Tests (Vitest, Offline)
```powershell
Set-Location .\frontend
npm test
```

## Production Build (Static Self-Contained Assets)
```powershell
Set-Location .\frontend
npm run build
```
Output is written to `frontend/dist/ai-assistant/browser/`. Verify zero external CDN references, zero inline `<style>` tags, and zero `zone.js` in the bundle.

## Offline Chromium Integration Harness
With port `8000` free and the production bundle built:
```powershell
# Terminal 1 — temporary SQLite DB, mock provider, strict CSP from transport.py
.\.venv\Scripts\python.exe frontend\e2e\offline_fastapi_harness.py

# Terminal 2 — run automated checks & screenshot capture (or inspect interactively)
node frontend\e2e\verify_browser.mjs
```
The harness shuts down cleanly on `Ctrl+C` or `SIGTERM` and removes its temporary SQLite database.

## Type-Check Only
```powershell
Set-Location .\frontend
npm run typecheck
```
