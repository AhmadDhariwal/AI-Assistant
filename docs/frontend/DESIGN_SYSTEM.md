# AI Assistant — UI/UX Design System Specification

Canonical token and component specification derived from the approved Stitch design system (`assets/11062135196413489836`) and implemented in `frontend/src/styles/`.

## 1. Visual Principles
- **Precision workstation aesthetic**: Neutral layered surfaces, 1px hairline borders, restrained cobalt (`#2F54EB`) and teal (`#0D9488`) accents, subtle shadows only on floating overlays/dialogs.
- **Zero visual clutter**: No excessive gradients, no glassmorphism, no decorative background motion, no permanent spinning/pulsing indicators when idle.
- **Safety-first affordances**: Emergency Stop is consistently accessible in the top header in crimson (`#BE123C`). Cloud egress consent is visually distinct and never pre-checked. Blocked and simulated capabilities carry unmistakable semantic badges.
- **Offline & CSP-safe**: Zero remote fonts, zero icon font CDNs, zero inline `<style>` tags, zero `style=` runtime bindings.

## 2. Color Tokens (Light / Dark / System)

| Token | Light | Dark | Usage |
| --- | --- | --- | --- |
| `--bg-canvas` | `#F6F7F9` | `#0D1117` | Main routed workspace canvas |
| `--bg-sidebar` | `#F0F2F5` | `#090C11` | Left navigation & conversation history |
| `--bg-surface` | `#FFFFFF` | `#151B23` | Cards, message panels, composer, tables |
| `--bg-surface-elevated` | `#FFFFFF` | `#1B2330` | Dialogs, menus, toasts |
| `--bg-surface-subtle` | `#EEF1F6` | `#1C2430` | Previews, hover states, secondary pills |
| `--bg-code` | `#F1F4F9` | `#0A0E14` | Fenced code blocks, JSON args, diffs |
| `--border-subtle` | `#E2E6ED` | `#263040` | Standard hairline dividers & card borders |
| `--border-strong` | `#C3CCD9` | `#3B475C` | Inputs, interactive outlines |
| `--text-primary` | `#111827` | `#F0F4F8` | Primary body & headings (≥ 12:1 contrast) |
| `--text-secondary` | `#475569` | `#A8B3C5` | Metadata, secondary labels (≥ 5.5:1) |
| `--text-muted` | `#64748B` | `#7F8DA3` | Hints, placeholders, timestamps |
| `--accent-primary` | `#2F54EB` | `#6382FF` | Primary actions, active nav, focus ring |
| `--accent-primary-hover` | `#2140C4` | `#7C96FF` | Hover state |
| `--accent-primary-soft` | `#EBF0FF` | `#162347` | Active nav tint, citation pill bg |
| `--accent-secondary` | `#0D9488` | `#2DD4BF` | Local / verified / Tavily eligible |
| `--status-success-fg` / `-bg` | `#15803D` / `#DCFCE7` | `#4ADE80` / `#0F2D1C` | Completed, verified, PASS |
| `--status-warning-fg` / `-bg` | `#B45309` / `#FEF3C7` | `#FBBF24` / `#332208` | Pending approval, advisory, budget warning |
| `--status-danger-fg` / `-bg` | `#BE123C` / `#FFE4E6` | `#FB7185` / `#36101B` | Emergency Stop, failed, blocked error |
| `--status-blocked-fg` / `-bg` | `#475569` / `#E9EEF5` | `#94A3B8` / `#1E293B` | Uncommissioned / blocked / offline |
| `--status-simulated-fg` / `-bg` | `#6D28D9` / `#F3E8FF` | `#C4B5FD` / `#23143D` | Development fixture preview (SIMULATED) |

Theme switching uses `document.documentElement.dataset.theme` (`light`, `dark`, or `system` which resolves via `@media (prefers-color-scheme: dark)`).

## 3. Typography & Tabular Numerals
- `--font-sans`: `system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif`
- `--font-mono`: `"Cascadia Code", "JetBrains Mono", Consolas, "SFMono-Regular", Menlo, Monaco, monospace`
- Text scale modes: `regular` (`14px / 22px` body) and `large` (`16px / 26px` body), toggled in Settings and persisted as a non-sensitive UI preference.
- `font-variant-numeric: tabular-nums` is enforced on all monetary budgets, micro-USD values, Tavily credits, line numbers, durations, and timestamps.

## 4. Spacing, Sizing & Layout Breakpoints
- Spacing scale: `4px` base grid (`--space-1` = `4px`, `--space-2` = `8px`, `--space-3` = `12px`, `--space-4` = `16px`, `--space-5` = `20px`, `--space-6` = `24px`, `--space-8` = `32px`).
- Radii: `--radius-sm: 6px`, `--radius-md: 8px`, `--radius-lg: 12px`, `--radius-pill: 9999px`.
- Shell dimensions:
  - Left sidebar: `264px` expanded, `64px` icon rail collapsed (desktop `≥ 1024px`).
  - Top bar: `56px` fixed height.
  - Right contextual panel: `320px` collapsible (`≥ 1280px` inline, narrower screens overlay drawer).
  - Mobile (`< 1024px`): slide-over navigation drawer with backdrop, minimum `40–44px` touch targets, zero horizontal overflow down to `360px`.

## 5. Component Inventory (`frontend/src/app/shared/components/`)
- `UiIconComponent`: crisp inline SVG icons (`16px`/`18px`/`20px`), `aria-hidden="true"` when decorative.
- `UiBadgeComponent`: semantic status badges (`neutral`, `local`, `cloud`, `offline`, `simulated`, `blocked`, `unavailable`, `success`, `warning`, `danger`, `info`).
- `UiBudgetMeterComponent`: segmented horizontal bar representing the `$27.00` operational ceiling (settled + held + remaining) and striped `$3.00` protected safety reserve (`$30.00` monthly total).
- `UiMarkdownComponent`: safe AST-based Markdown renderer (headings, lists, blockquotes, fenced code blocks with copy button, inline code, bold/italic, `[src-n]` citation buttons, strictly validated `https://` links). Zero `innerHTML`.
- `UiConfirmDialogComponent` / `ApprovalDialogComponent`: accessible `@angular/cdk/dialog` modals with focus trap, `aria-modal="true"`, and `Escape` dismissal.
- `UiSkeletonComponent`, `UiEmptyStateComponent`, `UiToastContainerComponent`: loading, empty, and toast notification primitives.

## 6. Focus, States & Motion Tokens
- Focus ring: `outline: 2px solid var(--accent-primary); outline-offset: 2px;` on `:focus-visible`.
- States explicitly styled across all screens: `empty`, `loading` (skeleton/shimmer), `success`, `warning`, `error`, `cancelled`, `blocked`, `simulated`, `disconnected`, and `stop_active`.
- Motion tokens:
  - `--duration-fast: 120ms` (button/hover/focus)
  - `--duration-normal: 200ms` (fade, source expansion, toast, route transition)
  - `--duration-slow: 260ms` (sidebar collapse, mobile drawer slide)
  - `--ease-standard: cubic-bezier(0.2, 0, 0, 1)`
- Only `transform` and `opacity` (plus lightweight `max-height`/grid transitions where needed) are animated to stay responsive on an Intel i5 / 16 GB RAM laptop.
- `@media (prefers-reduced-motion: reduce)` and `[data-reduced-motion='true']` collapse durations to `0.01ms` and disable non-essential transitions.
