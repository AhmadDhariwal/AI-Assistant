# AI Assistant — UI/UX Design System Specification (Studio v3.1)

Canonical token and component specification derived from the approved Stitch **Studio v3.1** design system (`assets/14465111083490514166` — **Cloud Blue & Soft Iris**) and implemented natively in `frontend/src/styles/` using Angular 21, strict TypeScript, and modular SCSS.

## 1. Visual Identity & Principles
- **Cloud Blue & Soft Iris (Light Default)**: Soft blue-lavender canvas (`#eef2fa`), light cloud-blue sidebar (`#dfe7f6`) with selected pill (`#c7d4f1`) and `3px` left accent bar (`#5058ba`), lavender-tinted cards and composer (`#f5f7fd` / elevated `#f8faff`), soft iris primary accent (`#5058ba` / hover `#41499f`), deep slate-navy ink (`#24324a`), decorative hairline borders (`#ced7ea`), and WCAG 2.2 AA 3:1 control borders (`#7a87a0` refined from initial `#8793aa`, sidebar input `#727f98`). Zero pure-white dominance, zero dark sidebars in light mode, zero forest-green branding, and zero excessive gradients.
- **Midnight Iris Dark Theme & System Preference**: Dedicated dark palette (`#0c101b` canvas, `#080c15` sidebar, `#131929` surfaces, `#182034` elevated, `#263254` selected nav, `#8b95f6` / `#a5aefa` iris accents, `#7986a8` control borders) and `System` preference retained. New installations default to **`light`** (`index.html` and `PreferencesStore`), while existing `localStorage` preferences (`ai_assistant_ui_prefs_v1`) are preserved unchanged.
- **Editorial × Operational Typography**: `Source Serif 4` (self-hosted `.woff2`, weights 600–700) for brand wordmarks, chat welcome hero, owner sign-in/pairing headings, and consequential alert dialog titles; `Manrope` (self-hosted `.woff2`, weights 400–700) for all operational UI chrome, forms, KPIs, tables, badges, and buttons.
- **Zero visual clutter**: Restrained cool-indigo shadows, subtle transitions, `font-variant-numeric: tabular-nums` on every financial value, credit count, line number, SHA-256 digest, and timestamp.
- **Strict CSP & Offline Safety**: Self-hosted `.woff2` fonts under `frontend/public/fonts/` served with `font-src 'self'` and immutable caching; zero remote CDNs, zero inline `<style>` tags, zero `style=` runtime attributes, zero `data:` URIs. Body scroll locking toggles the `.ai-scroll-locked` CSS class via reference-counted `body-scroll-lock.ts`.

## 2. Core Color Tokens

| Token | Light (Cloud Blue & Soft Iris) | Dark (Midnight Iris) | Usage |
| --- | --- | --- | --- |
| `--bg-canvas` | `#eef2fa` | `#0c101b` | Main routed workspace canvas |
| `--bg-accent` | `#e7eef9` | `#141b2c` | Accent wells, tracks, hover fills |
| `--bg-sidebar` / `--sidebar-bg` | `#dfe7f6` | `#080c15` | 3-mode navigation sidebar |
| `--sidebar-active` | `#c7d4f1` | `#263254` | Selected nav pill (`3px` `--sidebar-active-bar` left edge) |
| `--sidebar-accent` | `#41499f` | `#a5aefa` | Active nav icon |
| `--bg-surface` | `#f5f7fd` | `#131929` | Cards, inputs, composer, tables |
| `--bg-surface-elevated` | `#f8faff` | `#182034` | Dialogs, toasts, frosted topbar |
| `--border-subtle` | `#ced7ea` | `#242f48` | Hairline card/table dividers |
| `--border-default` | `#b6c3de` | `#303f5f` | Secondary buttons & outlines |
| `--border-strong` | `#8793aa` | `#42547a` | Hover/emphasis structural borders |
| `--border-control` | `#7a87a0` | `#7986a8` | WCAG 2.2 AA 3:1 input/select borders (3.38:1 on `#f5f7fd`) |
| `--text-primary` | `#24324a` | `#e8eefa` | Headings, values, primary ink (12.03:1 on `#f5f7fd`) |
| `--text-secondary` | `#526078` | `#a6b4ce` | Labels, metadata, table headers (5.94:1 on `#f5f7fd`) |
| `--text-muted` | `#5a6880` | `#8c9bb8` | Subtitles, hints, placeholders (`>= 4.55:1` on `#dfe7f6`) |
| `--accent-primary` | `#5058ba` | `#8b95f6` | Primary CTAs, focus halo, active states (5.69:1 on `#f5f7fd`) |
| `--accent-primary-hover` | `#41499f` | `#a5aefa` | Hover state for primary actions |
| `--accent-primary-muted` | `#e6ebfa` | `rgba(139,149,246,0.16)` | Tinted icon wells, selected rows, user message bubble |
| `--status-success-fg` / `-bg` | `#186a42` / `#e4f4ec` | `#7de2b2` / `#0f2920` | Completed, verified, eligible (5.80:1) |
| `--status-warning-fg` / `-bg` | `#825100` / `#fbf2dc` | `#fcd37d` / `#2c200b` | Pending approval, holds, warnings (`>= 5.3:1`) |
| `--status-danger-fg` / `-bg` | `#a81e2b` / `#fdecef` | `#fca5ae` / `#351319` | Emergency Stop, errors, rejections (solid `#b4232c`) |
| `--status-info-fg` / `-bg` | `#2952b3` / `#e5eefc` | `#a3c2fb` / `#132344` | Active streaming, informational (6.10:1) |
| `--status-blocked-fg` / `-bg` | `#425068` / `#e5ecf7` | `#c2cce0` / `#1a2236` | Uncommissioned / blocked (6.85:1) |
| `--status-simulated-fg` / `-bg` | `#6135b0` / `#efeafd` | `#cbb8fc` / `#22183f` | Offline development fixture preview (6.76:1) |
| `--diff-bg` / `--diff-fg` | `#f5f7fd` / `#24324a` | `#0d121f` / `#e4ebfa` | Unified diff viewer surface & base text |
| `--diff-add-bg` / `--diff-add-fg` | `#e4f4ec` / `#145b38` | `#0f2920` / `#7de2b2` | Diff added lines |
| `--diff-del-bg` / `--diff-del-fg` | `#fdecef` / `#9e1c28` | `#351319` / `#fca5ae` | Diff removed lines |
| `--diff-hunk-bg` / `--diff-hunk-fg` | `#e6ebfa` / `#3c4499` | `#162244` / `#aeb8fa` | Diff hunk headers |

> **WCAG Contrast Refinement**: The owner's initial control border value `#8793aa` measures `2.89:1` on `#f5f7fd` and `2.76:1` on `#eef2fa`, just below WCAG 2.2 AA `3.0:1` non-text contrast. `--border-control` is refined to `#7a87a0` (`3.38:1` on `#f5f7fd`), `--sidebar-input-border` to `#727f98` (`3.25:1` on `#dfe7f6`), and `--text-muted` to `#5a6880` (`>= 4.55:1` on `#dfe7f6`). `#8793aa` is retained as `--border-strong`.

## 3. Self-Hosted Font System (`_fonts.scss`)
12 discrete `.woff2` subset files copied into `frontend/public/fonts/` and emitted to `dist/ai-assistant/browser/fonts/`:
- **Manrope** (`400`, `500`, `600`, `700`): `cyrillic-ext`, `cyrillic`, `greek`, `vietnamese`, `latin-ext`, `latin`.
- **Source Serif 4** (`600`, `700`): `cyrillic-ext`, `cyrillic`, `greek`, `vietnamese`, `latin-ext`, `latin`.

Served by FastAPI at `/fonts/{font_name}` with `Content-Type: font/woff2`, `Cache-Control: public, max-age=31536000, immutable`, symlink/reparse rejection, and strict regex allowlisting (`^/fonts/[a-z0-9-]+\.woff2$`).

## 4. Review & Send Flow, Diff Viewer & Key Signatures
- **Review & Send button** (`#ai-send-btn`): When `conversations.requiresCloudConsent()` is true, applies `.ai-composer-send--labeled` (`width: auto; padding: 0 14px; gap: 6px; white-space: nowrap;`) so the icon and `"Review & Send"` label never clip inside the square icon button.
- **Review & Send Confirmation Modal** (`UiConfirmDialogComponent`): Renders `role="alertdialog"` with `Source Serif 4` title, shield icon well, and `.ai-dialog__context` containing a scrollable `.ai-dialog__context-list` (`max-height: 210px; overscroll-behavior: contain;`) and `.ai-dialog__context-item` cards with uppercase `.ai-dialog__context-role` (`<strong>{{ entry.role }}</strong>`).
- **Light-mode Unified Diff Viewer** (`.ai-diff`): Uses dedicated `--diff-bg`, `--diff-fg`, and `--diff-num` tokens so light mode renders a crisp `#f5f7fd` diff surface with `#24324a` text, `#e4f4ec`/`#145b38` additions, `#fdecef`/`#9e1c28` deletions, and `#e6ebfa`/`#3c4499` hunks, while dark mode renders `#0d121f`.
- **Consequential confirmations** (UI-01): Deleting a chat and applying a patch use `UiConfirmDialogComponent` with `focusCancel`, so Cancel has the initial focus. The dialog names the chat, or the workspace and files. Reject Patch stays one click and sits at the opposite end from Approve & Apply.
- **Coding workbench** (`.ai-coding-workbench`, UI-01): Changed files with run details, a wider diff, then full-width verification cards (`.ai-check-grid`, at most five per row, failed checks first). `.ai-stepper` is the execution timeline: horizontal and wrapping, vertical at `720px` and below. `.ai-pipeline` shows seven stages as `7`, `4 + 3`, `2 + 2 + 3` or one per row.
- **Emergency Stop**: Calm crimson pill (`--status-danger-bg` / `--status-danger-border` / `--status-danger-fg`) in topbar; never neon red.

## 5. Layout, Responsive Shell & Accessibility
- **Viewport-locked grid shell** (`body:has(.ai-shell) { overflow: hidden; height: 100%; }`) with independent `overscroll-behavior: contain` scroll containers.
- **3-mode sidebar**:
  - Expanded desktop (`16.5rem` / `264px`): Soft Iris emblem badge, wordmark, `+ New conversation`, grouped nav with `3px` active left bar, filterable chat history with clear button, and a one-row footer with the theme switch and shortcuts. The menu and chats share one scrolling area (`.ai-sidebar__scroll`). The logo, `+ New conversation` and footer never scroll. Each chat is one `32px` row with a separate delete button, shown on hover, focus and the open chat. Sign out is in the top bar.
  - Short screens (`max-height: 760px`, `>= 768px`): tighter menu without group labels, so chats stay visible.
  - Collapsed icon-rail (`4.5rem` / `72px`, `>= 768px`): auto-default on tablet landscape (`768–991px`) when no saved preference exists; centered `44×44px` icon tiles with `#24324a` / `#f5f7fd` hover/focus tooltips.
  - Mobile off-canvas drawer (`< 768px`): `min(85vw, 20rem)`, safe-area padding, `44×44px` close button, `44px` chat rows with visible delete buttons, Sign out in the footer, reference-counted body scroll lock, `Tab`/`Shift+Tab` focus trap, `Escape` dismissal, and focus restoration to the hamburger trigger.
- **Sticky frosted-glass topbar** (`3.5rem` / `56px`): `color-mix(in srgb, var(--bg-surface-elevated) 94%, transparent)` + `backdrop-filter: blur(8px)`.
- **Contextual right inspector** (`400px` inline on `>= 1280px`, overlay drawer with blurred backdrop on `< 1280px`, `100vw` on `< 768px`).
- **Focus & Motion**: Double-ring `:focus-visible` halo (`0 0 0 2px var(--bg-surface), 0 0 0 4px var(--accent-primary)`), `44px` minimum touch targets on `< 768px`, reduced-motion overrides via `@media (prefers-reduced-motion: reduce)` and `[data-reduced-motion="true"]`.
- **Overflow Contract**: `scrollWidth - clientWidth <= 2px` across `1440×900`, `1366×768`, `768×1024`, `390×844`, `360×800`, and `320×800`.

## 6. Component Primitives (`frontend/src/app/shared/components/`)
- `UiIconComponent`: monoline stroke-2 SVG icons (`aria-hidden="true"` when decorative).
- `UiBadgeComponent`: semantic status pills.
- `UiModuleInfoComponent`: collapsible operational guidance card with `aria-expanded` toggle.
- `UiLoadingStateComponent`: dashed loading box with spinning iris indicator (`role="status"`).
- `UiBudgetMeterComponent`: `$27.00` operational ceiling + `$3.00` hatched protected reserve meter.
- `UiMarkdownComponent`: safe AST-based Markdown renderer (zero `innerHTML`, strictly validated `https:` links).
- `UiConfirmDialogComponent` / `ApprovalDialogComponent` / `UiDialogService`: CSP-pure modals with blurred slate-indigo backdrop, reference-counted body scroll lock, `Source Serif 4` confirm title, scrollable Review & Send context panel, and optional mandatory audit reason.
- `UiSkeletonComponent`, `UiEmptyStateComponent`, `UiToastContainerComponent`.
