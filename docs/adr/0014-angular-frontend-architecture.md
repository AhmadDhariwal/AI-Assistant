# ADR-0014: Angular 21 Frontend Workstation Architecture

- **Status**: Accepted for P3-UI-01 parallel implementation (pending post-P3-04B integration checkpoint before cutover)
- **Date**: 2026-12-21
- **Supersedes**: None (preserves legacy `src/ai_assistant/api/web/` until functional parity and acceptance)
- **Related**: [ADR-0001](0001-modular-monolith-local-first.md), [ADR-0006](0006-local-first-hybrid-intelligence-and-conversation.md), [ADR-0011](0011-hardened-central-hybrid.md), [ADR-0012](0012-phase3-public-search-and-readonly-browser-boundary.md), [ADR-0013](0013-phase3-coding-agent-integration-boundary.md)

## 1. Context

AI-Assistant has outgrown the single-file vanilla HTML/CSS/JS interface in `src/ai_assistant/api/web/`. It now needs a maintainable, strictly typed, accessible, tested workstation UI covering chat streaming, workspace retrieval, Tavily free-tier research with separate grounded synthesis consent, task execution timelines, single-use R3 approvals, specialist coding-agent discovery and fixture diff review, budget/credit monitoring, and system diagnostics — developed in parallel with the P3-04B coding-agent backend without modifying shared backend files or disrupting the legacy app.

Verified host environment:
- **Node.js**: `v24.19.0` (supported by Angular 21 LTS: `^20.19.0 || ^22.12.0 || >=24.0.0`)
- **npm**: `11.17.0`
- **Global Angular CLI**: `18.2.21` (incompatible with Node 24 — explicitly NOT used or modified)

## 2. Decision

1. **Framework & Toolchain**:
   - **Angular 21 LTS (`~21.2.x`)** installed locally inside `frontend/` with a reproducible `frontend/package-lock.json`.
   - **Standalone components** with lazy-loaded Angular Router feature routes (`chat`, `research`, `tasks`, `coding`, `approvals`, `workspace`, `settings`).
   - **Zoneless change detection** (`provideZonelessChangeDetection()`) paired with **Angular Signals** for synchronous UI/domain state and `ChangeDetectionStrategy.OnPush` across all components (smaller bundle, lower CPU/RAM overhead on Intel i5 / 16 GB RAM, zero `zone.js` dependency).
   - **RxJS (`~7.8.x`)** used where asynchronous streams and lifecycle teardown apply (HTTP/SSE orchestration, debounced search, polling cancellation).
   - **Strict TypeScript** (`strict: true`, `noImplicitOverride: true`, `noPropertyAccessFromIndexSignature: true`, `noImplicitReturns: true`, `strictTemplates: true`).
   - **Angular CDK (`@angular/cdk`)** selectively for accessible dialogs (`Dialog`), focus trapping (`A11y`), and overlay primitives — avoiding heavy full-component kits.
   - **Vitest via `@angular/build:unit-test`** for fast unit and component testing with `jsdom`.

2. **Explicit Exclusions**:
   - No NgRx or external state-management frameworks (Signal stores per domain are cohesive and zero-dependency).
   - No Angular Material, PrimeNG, Tailwind CSS, or third-party animation/charting bloat.
   - No Angular SSR, Next.js, Electron, second backend, or new database.
   - No remote CDN scripts, web fonts, icon packs, or telemetry SDKs.

3. **Strict Content-Security-Policy (CSP) Compatibility**:
   The existing FastAPI transport (`src/ai_assistant/api/transport.py`) enforces:
   ```
   default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self';
   img-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'
   ```
   To operate with **zero `'unsafe-inline'`** and **zero runtime `<style>` tag injection**:
   - `angular.json` disables inline critical CSS (`"optimization": { "scripts": true, "styles": { "minify": true, "inlineCritical": false }, "fonts": false }`).
   - All SCSS design tokens, primitives, layouts, and feature styles compile into a single external stylesheet bundle (`src/styles/styles.scss`).
   - Components use `ViewEncapsulation.None` with strict semantic `.ai-*` class prefixes so Angular never creates runtime `<style>` elements.
   - Icons render as inline SVG templates inside `UiIconComponent` (no `img-src data:` URLs or external font requests).
   - Animations use pure CSS transitions/keyframes (`transform`, `opacity`) honoring `@media (prefers-reduced-motion: reduce)` instead of `@angular/animations`.

4. **Security & Trust Boundaries**:
   - **In-memory-only bearer token**: `AuthService` stores the session token exclusively in an Angular Signal — never in `localStorage`, `sessionStorage`, IndexedDB, or cookies.
   - **Non-sensitive UI preferences only**: `PreferencesStore` persists theme, text size, sidebar/panel collapse, and reduced-motion preference under `ai_assistant_ui_prefs_v1`.
   - **Untrusted content rendering**: All Markdown, citations, research excerpts, filenames, diffs, and JSON arguments render strictly via Angular template text interpolation over a pure-TypeScript AST parser (`markdown.util.ts`). Zero `innerHTML`, zero `outerHTML`, zero `bypassSecurityTrust*`.
   - **Strict URL validation**: Only parsed `https:` URLs render as clickable external anchors (`target="_blank" rel="noopener noreferrer"`). `javascript:`, `data:`, `http:`, `file:`, and protocol-relative URLs render as inert text.
   - **Authoritative backend**: Every permission, consent digest, single-use R3 approval, budget limit (`$27` operational ceiling + `$3` protected reserve), Emergency Stop latch, and coding-agent block state is enforced and derived from FastAPI.

5. **Parallel Ownership & Portable Deployment**:
   - New frontend lives exclusively under `frontend/`, documentation under `docs/frontend/` and `docs/adr/0014-angular-frontend-architecture.md`.
   - Legacy UI (`src/ai_assistant/api/web/`) remains untouched and runnable until coordinated integration acceptance.
   - Production output builds to static assets (`frontend/dist/ai-assistant/browser/`) served same-origin by FastAPI — no persistent Node.js server required for daily use.

## 3. Dependency Evaluation

| Package | Category | Size / Risk | Rationale |
| --- | --- | --- | --- |
| `@angular/core`, `@angular/common`, `@angular/forms`, `@angular/platform-browser`, `@angular/router` (`~21.2.x`) | Runtime | First-party Google/Angular LTS | Core framework, standalone components, signals, typed forms, lazy routing |
| `@angular/cdk` (`~21.2.x`) | Runtime | First-party, tree-shakable | Accessible dialogs, focus traps, keyboard Escape & overlay handling |
| `rxjs` (`~7.8.2`) | Runtime | Required Angular peer | Async streams, SSE lifecycle, abort/teardown |
| `tslib` (`^2.8.1`) | Runtime | Minimal TS helpers | Required by Angular build output |
| `@angular/build`, `@angular/cli`, `@angular/compiler-cli` (`~21.2.x`) | Dev | First-party build & test toolchain | Production bundling, SCSS compilation, Vitest builder |
| `typescript` (`~5.9.x`) | Dev | First-party Microsoft | Strict type checking |
| `vitest`, `jsdom`, `@types/node` | Dev | Standard Angular 21 test runner | Fast offline unit & component tests without Karma/browser overhead |

No state management, charting, icon-font, CSS-framework, or animation packages were added.

## 4. Consequences & Tradeoffs
- **Pros**: Zero CSP weakening, minimal runtime bundle, zero `zone.js`, strict type safety, full offline self-contained build, clean parallel development with P3-04B.
- **Cons**: Global `.ai-*` class discipline replaces Angular emulated style encapsulation (mitigated by strict naming conventions and cohesive SCSS partials).
- **Follow-up**: Coordinated post-P3-04B FastAPI static asset mount + SPA fallback + optional `frontend` provisioning capability (see [FASTAPI_INTEGRATION_DESIGN.md](../frontend/FASTAPI_INTEGRATION_DESIGN.md)).
