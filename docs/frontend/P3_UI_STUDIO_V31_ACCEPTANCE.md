# Studio v3.1 Acceptance Report — Cloud Blue & Soft Iris

## Summary
Refined the AI Assistant Angular 21 frontend (`frontend/`) from Editorial Forest (Studio v3) to **Cloud Blue & Soft Iris (Studio v3.1)** with a dedicated **Midnight Iris** dark theme and preserved `System` preference. Light mode is now the default for new installations (`frontend/src/index.html` and `PreferencesStore`), while existing `localStorage` preferences (`ai_assistant_ui_prefs_v1`) are preserved untouched.

All existing Angular architecture, self-hosted fonts (`Manrope` + `Source Serif 4`), responsive 3-mode shell, shared components, DOM IDs/selectors, backend business logic, and strict CSP guarantees were preserved. Zero dependencies, migrations, paid requests, or Git commits were introduced.

## Google Stitch v3.1 References
- **Project**: `AI Assistant — Studio v3.1 (Cloud Blue & Soft Iris)` (`projects/6478322622990938162`)
- **Design System**: `assets/14465111083490514166`
- **Screens**: [STITCH_EXPORT_INVENTORY.md](STITCH_EXPORT_INVENTORY.md) (`docs/frontend/assets/stitch/v3.1/`)
  1. `01-chat-review-send-v3.1.png` (`fd7a21879e8f43e0ab9b917b3ef2a22f`)
  2. `02-coding-diff-v3.1.png` (`094f7a25c03b4adc91f5d7f805c53f87`)
  3. `03-owner-signin-v3.1.png` (`56273901bee7431bb46ab8d331e5989a`)
  4. `04-mobile-chat-v3.1.png` (`e382e258f37e46deb169f2cafa49f7d6`)

## Key Changes & WCAG Refinements
- **Palette & Tokens (`_tokens.scss`)**: Applied Cloud Blue & Soft Iris light palette (`#eef2fa` canvas, `#dfe7f6` sidebar, `#f5f7fd` cards/composer, `#f8faff` elevated, `#c7d4f1` selected nav, `#5058ba`/`#41499f` primary iris, `#24324a` primary text, `#526078` secondary, `#ced7ea` decorative borders) and Midnight Iris dark theme (`#0c101b` canvas, `#080c15` sidebar, `#131929` surfaces, `#263254` active nav, `#8b95f6`/`#a5aefa` iris).
- **WCAG 2.2 AA Adjustments**:
  - `--border-control` refined from `#8793aa` (`2.89:1` on `#f5f7fd`) to `#7a87a0` (`3.38:1` on `#f5f7fd`); `#8793aa` kept as `--border-strong`.
  - `--sidebar-input-border` set to `#727f98` (`3.25:1` on `#dfe7f6`).
  - `--text-muted` set to `#5a6880` (`>= 4.55:1` on `#dfe7f6`).
  - `.ai-composer-pill` updated from `--border-default` (`1.65:1`) to `--border-control` (`3.38:1`) after real Chromium caught it.
- **Hardcoded Forest Green Removed**: Updated `favicon.svg`, `.ai-pair-card__logo`, and `.ai-chat__avatar` to use Soft Iris / semantic CSS tokens.
- **Review & Send Flow**:
  - Added `.ai-composer-send--labeled` (`width: auto; padding: 0 14px; gap: 6px; white-space: nowrap;`) on `#ai-send-btn` when `conversations.requiresCloudConsent()` is true so `"Review & Send"` renders legibly (`147×36px`) instead of clipping inside the square send icon button.
  - Styled `UiConfirmDialogComponent`'s `<details open>` context panel with `.ai-dialog__context*` classes (scrollable `max-height: 210px`, bordered item cards, uppercase role badge) while preserving one `<strong>{{ entry.role }}</strong>` per entry.
- **Light-Mode Diff Viewer**: Introduced `--diff-bg`, `--diff-fg`, and `--diff-num` tokens so light mode renders a crisp `#f5f7fd` diff viewer while dark mode keeps `#0d121f`.
- **Responsive Topbar**: Added `overflow: hidden` on `.ai-topbar__left` and hid `.ai-topbar__left > ai-badge` and `.ai-topbar__left > .ai-row` below `1024px` to prevent overlap at `768px` tablet width.
- **Default Light Theme**: Changed `frontend/src/index.html` from `data-theme="system"` to `data-theme="light"`; added `preferences.store.spec.ts` covering fresh default and saved `dark`/`system` preservation.

## Verification Results
| Check | Command / Suite | Result |
| --- | --- | --- |
| Angular Typecheck | `npm run typecheck` | Pass (0 errors) |
| Angular Unit Tests | `npm test` (Vitest) | Pass — 18/18 files, 47/47 tests |
| Production Build | `npm run build` | Pass — 0 warnings/errors (`styles-K6L5E6S2.css`: `71.85 kB` raw / `10.08 kB` transfer) |
| Static CSP & Palette Scan | PowerShell `Select-String` over `frontend/src/` | `INLINE_STYLE_HITS=0`, `OLD_GREEN_HITS=0`, `DATA_URI_HITS=1` (negative test in `markdown.util.spec.ts`) |
| Focused Backend Tests | `pytest tests/integration/test_chat_admission.py tests/integration/test_angular_integration.py` | Pass — 4/4 in 22.27s |
| Chat Admission (Browser) | `P104_RUN_BROWSER_FIXTURE=1 pytest tests/integration/test_chat_admission_browser.py` | `hybrid` & `mock` passed; `cloud` passed on immediate rerun (26.48s) after initial 12s wait flake on `saved reply` |
| Studio Workflows (Browser) | `P104_RUN_BROWSER_FIXTURE=1 pytest tests/integration/test_studio_workflows.py` | Pass — 1/1 in 36.44s |
| Real Chromium v3.1 UI Audit | `verify_studio_v31_ui.py` (ephemeral port, mock cloud profiles, 0 provider calls) | **Pass (`exit 0`)** — `initial_theme=light`, `dark`/`system` persistence, `Manrope` + `Source Serif 4` loaded, `0` CSP violations, `0` console errors, `0` overflow across 6 viewports × 7 routes, `0` text & `0` border contrast failures across Light Chat, Light Modal, Light Coding, and Dark Chat, keyboard shortcuts (`skip_link`, `Ctrl+B`, `Ctrl+.`, `Ctrl+K`, modal `Escape` + draft preserved) |

## Captured Screenshots (`docs/frontend/assets/screenshots/studio-v3.1/`)
- `01-pairing-light-desktop.png`
- `02-chat-welcome-light-desktop.png`
- `03-chat-review-send-modal-light.png`
- `04-chat-dark-desktop.png`
- `05-tasks-progress-light-desktop.png`
- `06-coding-diff-light-desktop.png`
- `07-research-light-desktop.png`
- `08-chat-tablet-768.png`
- `09-chat-mobile-390.png`
- `10-mobile-drawer-390.png`

## Limitations & Follow-Up
- `test_submission[cloud]` timed out once waiting for `.ai-chat__msg--assistant` length === 3 despite all 3 `"Synthetic hello."` replies and `"Response complete."` rendering in the DOM; rerun passed cleanly (`1 passed in 26.48s`).
- `06-coding-diff-light-desktop.png` captures the top of the enabled fixture preview (specialist agents + 7-stage pipeline). The diff table itself is below the fold inside the fixture preview card and was covered by the DOM contrast scan (`0` failures).
- No Git commit was made per instructions; owner review & commit is the next step.
