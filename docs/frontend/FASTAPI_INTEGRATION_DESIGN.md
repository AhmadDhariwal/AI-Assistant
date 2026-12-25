# FastAPI Static Integration & Portable Deployment Design

> **Coordination note**: No files under `src/ai_assistant/` or `scripts/` were edited during parallel P3-UI-01 development. This document specifies the exact coordinated integration step to execute **after** P3-04B and P3-UI-01 are reconciled.

## 1. Production Build Output Layout
```
frontend/dist/ai-assistant/browser/
├── index.html                  # Cache-Control: no-store
├── main-<hash>.js              # Cache-Control: public, max-age=31536000, immutable
├── chunk-<hash>.js             # Lazy feature route chunks (immutable)
└── styles-<hash>.css           # Single external stylesheet (immutable; style-src 'self')
```
Production usage requires **zero Node.js processes** — FastAPI serves these compiled static files directly on `http://127.0.0.1:8000/`.

## 2. Portable Path Resolution & Safe Feature Flag
1. Resolve the Angular build directory dynamically via `resolve_project_paths()` (never hardcoded drive letters or user paths):
   ```python
   angular_dir = paths.project_root / "frontend" / "dist" / "ai-assistant" / "browser"
   ```
2. Introduce a configuration setting (defaulting to legacy until owner cutover):
   ```
   UI_FRONTEND=legacy   # options: "legacy" (default) | "angular"
   ```
3. Automatic safe fallback: if `UI_FRONTEND=angular` but `angular_dir / "index.html"` does not exist, log a clear warning and serve the legacy `src/ai_assistant/api/web/` frontend so the application stays runnable even on machines without Node.js or a built frontend.

## 3. Transport & Route Fallback (Never Intercepts `/api/*`)
In `src/ai_assistant/api/transport.py`:
- Keep all existing security headers intact — especially `Content-Security-Policy: default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'`.
- Allow only `GET`/`HEAD` requests to:
  - `/`
  - Explicit Angular SPA routes: `{"/chat", "/research", "/tasks", "/coding", "/approvals", "/workspace", "/settings"}`
  - Safe hashed asset filenames matching `^/[a-zA-Z0-9._-]+\.(js|css)$` resolved strictly inside `angular_dir` via canonical `Path.resolve().is_relative_to(angular_dir)`.
- **Never** add a catch-all wildcard that swallows `/api/*`, `/health`, or `/assets/*`. Unknown `/api/v1/*` routes must continue returning JSON `404`.
- Return `Cache-Control: no-store` for `index.html`, `/api/*`, and `/health`; return `Cache-Control: public, max-age=31536000, immutable` only for content-hashed `.js`/`.css` assets.
- Preserve existing pairing (`POST /api/v1/auth/session`), bearer auth, `X-Assistant-Client: local-chat`, `Origin` / `Sec-Fetch-Site` enforcement, and `HOST` allowlist (`127.0.0.1:8000`, `localhost:8000`).

## 4. Launcher Behavior
Existing launchers (`Start-LocalAssistant.ps1`, `Start-LiveAssistant.ps1`, `Start-UnifiedAssistant.ps1`) require zero Node.js runtime at launch time. Add an optional `-UiFrontend legacy|angular` parameter defaulting to `legacy` until formal cutover approval.

## 5. Permission-Gated Provisioning (`provisioning.py`)
Add an optional `"frontend"` capability to `ALL_CAPABILITIES`:
- Detect existing `node` (`>=20.19.0 || >=22.12.0 || >=24.0.0`) and `npm` (`>=10.0.0`) on `PATH` and standard install locations via dynamic discovery.
- Reuse compatible installations (`action="skip_compatible"`).
- Never download Node.js or execute `npm ci` without explicit user approval in `Plan` → `Apply` mode.
- Never install global `@angular/cli` — invoke project-local dependencies via `npm ci` and `npm run build` inside `frontend/`.
- Keep `"core"` capability independent so the legacy UI always runs without Node.js.

## 6. Local Verification Harness Used in P3-UI-01
Until the coordinated integration step is approved, `frontend/e2e/offline_fastapi_harness.py` wraps the real `create_app()` in-process (zero edits to `src/ai_assistant/`) to serve `frontend/dist/ai-assistant/browser/` with the exact FastAPI CSP and security headers for full Chromium verification.
