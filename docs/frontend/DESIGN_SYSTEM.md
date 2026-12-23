# AI Assistant — UI/UX Design System Specification (Studio v3)

Canonical token and component specification derived from the approved Stitch **Studio v3** design system (`assets/6264638954461730020` — **Editorial Forest & Crisp Slate**) and implemented natively in `frontend/src/styles/` using Angular 21, strict TypeScript, and modular SCSS.

## 1. Visual Identity & Principles
- **Editorial Forest & Crisp Slate**: Deep forest emerald primary (`#065f46`), dark forest pine sidebar (`#123528`) with bright mint brand glyph (`#5be2a7`), crisp slate canvas (`#f8fafc`), elevated pure white cards (`#ffffff`), delicate hairline borders (`#e2e8f0`), and WCAG 2.2 AA 3:1 control borders (`#74867c`).
- **Editorial × Operational Typography**: `Source Serif 4` (self-hosted `.woff2`, weights 600–700) for brand wordmarks, chat welcome hero, owner sign-in/pairing headings, and consequential alert dialog titles; `Manrope` (self-hosted `.woff2`, weights 400–700) for all operational UI chrome, forms, KPIs, tables, badges, and buttons.
- **Dark Forest Carbon Theme**: Cohesive dark palette (`#091410` canvas, `#06100c` midnight pine sidebar, `#0f1f19` surfaces, `#34d399` / `#5be2a7` emerald accents, `#6f8f82` control borders) selectable via `Light`, `Dark`, or `System`.
- **Zero visual clutter**: No excessive gradients, no decorative noise, subtle layered shadows, `font-variant-numeric: tabular-nums` on every financial value, credit count, SHA-256 digest, and timestamp.
- **Strict CSP & Offline Safety**: Self-hosted `.woff2` fonts under `frontend/public/fonts/` served with `font-src 'self'` and immutable caching; zero remote CDNs, zero inline `<style>` tags, zero `style=` runtime attributes, zero `data:` URIs. Body scroll locking toggles the `.ai-scroll-locked` CSS class via reference-counted `body-scroll-lock.ts`.

## 2. Core Color Tokens

| Token | Light (Editorial Forest) | Dark (Forest Carbon) | Usage |
| --- | --- | --- | --- |
| `--bg-canvas` | `#f8fafc` | `#091410` | Main routed workspace canvas |
| `--bg-accent` | `#f1f5f9` | `#0f201a` | Accent wells, tracks, hover fills |
| `--bg-sidebar` / `--sidebar-bg` | `#123528` | `#06100c` | 3-mode dark pine navigation sidebar |
| `--sidebar-accent` | `#5be2a7` | `#5be2a7` | Brand emblem glyph on dark sidebar |
| `--bg-surface` | `#ffffff` | `#0f1f19` | Cards, inputs, composer, tables |
| `--bg-surface-elevated` | `#ffffff` | `#152a22` | Dialogs, toasts, popovers |
| `--border-subtle` | `#e2e8f0` | `#1f3b30` | Hairline card/table dividers |
| `--border-default` | `#cbd5e1` | `#294c3e` | Secondary buttons & outlines |
| `--border-control` | `#74867c` | `#6f8f82` | WCAG 2.2 AA 3:1 input/select borders |
| `--text-primary` | `#0f172a` | `#f0faf5` | Headings, values, primary ink |
| `--text-secondary` | `#475569` | `#b1c9bd` | Labels, metadata, table headers |
| `--text-muted` | `#64748b` | `#8ca698` | Subtitles, hints, placeholders (`opacity: 1`) |
| `--accent-primary` | `#065f46` | `#34d399` | Primary CTAs, focus halo, active states |
| `--accent-primary-hover` | `#047857` | `#5be2a7` | Hover state for primary actions |
| `--accent-primary-muted` | `#ecfdf5` | `rgba(52,211,153,0.14)` | Tinted icon wells, selected rows |
| `--status-success-fg` / `-bg` | `#1f7a45` / `#e8f6ee` | `#6ee7b7` / `#0d2b1f` | Completed, verified, eligible |
| `--status-warning-fg` / `-bg` | `#9a6700` / `#fff6e5` | `#fcd34d` / `#2f2107` | Pending approval, holds, warnings |
| `--status-danger-fg` / `-bg` | `#b42318` / `#fef3f2` | `#fca5a5` / `#361013` | Emergency Stop, errors, rejections |
| `--status-info-fg` / `-bg` | `#175cd3` / `#eff6ff` | `#93c5fd` / `#102444` | Active streaming, informational |
| `--status-blocked-fg` / `-bg` | `#475569` / `#f1f5f9` | `#cbd5e1` / `#182522` | Uncommissioned / blocked |
| `--status-simulated-fg` / `-bg` | `#6d28d9` / `#faf5ff` | `#c4b5fd` / `#23143d` | Offline development fixture preview |

## 3. Self-Hosted Font System (`_fonts.scss`)
12 discrete `.woff2` subset files copied into `frontend/public/fonts/` and emitted to `dist/ai-assistant/browser/fonts/`:
- **Manrope** (`400`, `500`, `600`, `700`): `cyrillic-ext`, `cyrillic`, `greek`, `vietnamese`, `latin-ext`, `latin`.
- **Source Serif 4** (`600`, `700`): `cyrillic-ext`, `cyrillic`, `greek`, `vietnamese`, `latin-ext`, `latin`.

Served by FastAPI at `/fonts/{font_name}` with `Content-Type: font/woff2`, `Cache-Control: public, max-age=31536000, immutable`, symlink/reparse rejection, and strict regex allowlisting (`^/fonts/[a-z0-9-]+\.woff2$`).

The production `styles` bundle budget in `frontend/angular.json` is set to `75kB` warning / `96kB` error to accommodate the single CSP-pure external stylesheet including ~9.6 kB of 36 discrete `@font-face` Unicode subset declarations (`9.73 kB` compressed transfer size).

## 4. Layout, Responsive Shell & Accessibility
- **Viewport-locked grid shell** (`body:has(.ai-shell) { overflow: hidden; height: 100%; }`) with independent `overscroll-behavior: contain` scroll containers.
- **3-mode sidebar**:
  - Expanded desktop (`16.5rem` / `264px`): wordmark, `+ New conversation`, grouped nav, filterable chat history with clear button, segmented theme switch, shortcuts, Sign Out outline button.
  - Collapsed icon-rail (`4.5rem` / `72px`, `>= 768px`): auto-default on tablet landscape (`768–991px`) when no saved preference exists; centered `44×44px` icon tiles with `#111e17` hover/focus tooltips.
  - Mobile off-canvas drawer (`< 768px`): `min(85vw, 20rem)`, safe-area padding, `44×44px` close button, reference-counted body scroll lock, `Tab`/`Shift+Tab` focus trap, `Escape` dismissal, and focus restoration to the hamburger trigger.
- **Sticky frosted-glass topbar** (`3.5rem` / `56px`): `color-mix(in srgb, var(--bg-surface) 94%, transparent)` + `backdrop-filter: blur(8px)`.
- **Contextual right inspector** (`400px` inline on `>= 1280px`, overlay drawer with blurred backdrop on `< 1280px`, `100vw` on `< 768px`).
- **Focus & Motion**: Double-ring `:focus-visible` halo (`0 0 0 2px var(--bg-surface), 0 0 0 4px var(--accent-primary)`), `44px` minimum touch targets on `< 768px`, reduced-motion overrides via `@media (prefers-reduced-motion: reduce)` and `[data-reduced-motion="true"]`.
- **Overflow Contract**: `scrollWidth - clientWidth <= 2px` across `1440×900`, `1366×768`, `768×1024`, `390×844`, `360×800`, and `320×800`.

## 5. Component Primitives (`frontend/src/app/shared/components/`)
- `UiIconComponent`: monoline stroke-2 SVG icons (`aria-hidden="true"` when decorative).
- `UiBadgeComponent`: semantic status pills.
- `UiModuleInfoComponent`: collapsible operational guidance card with `aria-expanded` toggle.
- `UiLoadingStateComponent`: dashed loading box with spinning emerald indicator (`role="status"`).
- `UiBudgetMeterComponent`: `$27.00` operational ceiling + `$3.00` hatched protected reserve meter.
- `UiMarkdownComponent`: safe AST-based Markdown renderer (zero `innerHTML`, strictly validated `https:` links).
- `UiConfirmDialogComponent` / `ApprovalDialogComponent` / `UiDialogService`: CSP-pure modals with blurred forest backdrop, reference-counted body scroll lock, `Source Serif 4` confirm title, and optional mandatory audit reason.
- `UiSkeletonComponent`, `UiEmptyStateComponent`, `UiToastContainerComponent`.
