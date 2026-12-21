# AI Assistant — UI/UX Design System Specification (Studio v2)

Canonical token and component specification derived from the approved Stitch design system (`assets/11062135196413489836` — **AI Assistant Studio v2**) and implemented in `frontend/src/styles/`.

## 1. Visual Principles
- **Calm studio workstation aesthetic**: Warm porcelain light canvas (`#FAFAF9`), soft alabaster sidebar (`#F4F4F2`), deep carbon dark mode (`#0B0D12`), 1px hairline borders, refined indigo (`#4F46E5` light / `#818CF8` dark) and teal (`#0D9488`) accents, soft elevation on the floating composer card and dialogs.
- **Spacious editorial canvas**: Centered `780px` reading column; contextual right inspector **collapsed by default** so chat feels wide and unobstructed on desktop, tablet, and mobile.
- **Zero visual clutter**: No excessive gradients, no glassmorphism, no decorative background motion, no permanent spinning/pulsing indicators when idle.
- **Safety-first affordances**: Calm, high-contrast Emergency Stop pill consistently accessible in the top header. Cloud egress consent is visually distinct and never pre-checked. Blocked and simulated capabilities carry unmistakable semantic badges.
- **Offline & CSP-safe**: Zero remote fonts, zero icon font CDNs, zero inline `<style>` tags, zero `style=` runtime bindings (`UiDialogService` replaces `@angular/cdk/dialog` runtime style injection).

## 2. Color Tokens (Light / Dark / System)

| Token | Light | Dark | Usage |
| --- | --- | --- | --- |
| `--bg-canvas` | `#FAFAF9` | `#0B0D12` | Main routed workspace canvas |
| `--bg-sidebar` | `#F4F4F2` | `#080A0F` | Left navigation & conversation history |
| `--bg-surface` | `#FFFFFF` | `#121620` | Cards, composer card, tables |
| `--bg-surface-elevated` | `#FFFFFF` | `#171C28` | Dialogs, menus, toasts |
| `--bg-surface-subtle` | `#F3F3F0` | `#181E2B` | User bubbles, inline code chips, secondary pills |
| `--bg-code` | `#0F172A` | `#07090E` | Elevated dark fenced code blocks |
| `--border-subtle` | `#E7E5E4` | `#232938` | Standard hairline dividers & card borders |
| `--border-default` | `#D6D3D1` | `#2E374A` | Inputs, interactive outlines |
| `--text-primary` | `#111827` | `#F3F4F6` | Primary body & headings (≥ 12:1 contrast) |
| `--text-secondary` | `#4B5563` | `#9CA3AF` | Metadata, secondary labels (≥ 5.5:1) |
| `--text-muted` | `#6B7280` | `#717B8E` | Hints, placeholders, timestamps |
| `--accent-primary` | `#4F46E5` | `#818CF8` | Primary actions, active nav, focus ring |
| `--accent-primary-hover` | `#4338CA` | `#A5B4FC` | Hover state |
| `--accent-primary-soft` | `#EEF2FF` | `rgba(99,102,241,0.16)` | Active nav tint, citation pill bg |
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
