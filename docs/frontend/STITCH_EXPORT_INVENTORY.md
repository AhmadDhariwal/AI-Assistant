# Stitch Export Inventory & Engineering Review

## Stitch Project Metadata
- **Project Name**: `AI Assistant — Agent Workstation`
- **Project ID**: `11360825470226531011` (`projects/11360825470226531011`)
- **Design System Asset**: `assets/11062135196413489836` (`AI Assistant Workstation System`)
- **Primary Palette**: Cobalt `#2F54EB`, Teal `#0D9488`, Slate neutrals `#64748B`, Crimson Stop `#BE123C`, Simulated Violet `#7C3AED`
- **Data Policy**: Synthetic example data only (zero secrets, keys, tokens, or real user data).
- **Usage Policy**: Screenshots are visual and token references only. **No generated Stitch HTML/CSS/JS was imported into Angular.** Every component is authored natively in Angular 21, strict TypeScript, and semantic SCSS.

## Generated Screen Prototypes (v1 Baseline + v2 Studio Refresh)

| # | Screen Title | Device | Theme | Stitch Screen ID | Local Reference Screenshot |
| --- | --- | --- | --- | --- | --- |
| 1 | Active AI Conversation (v1) | Desktop (2560×2048) | Light | `3d6d66b2fa5c4ac494d14753679c5ae3` | [01-chat-workstation-light.png](assets/stitch/01-chat-workstation-light.png) |
| 2 | Public Research & Grounded Synthesis (v1) | Desktop (2560×2048) | Light | `5bf481f3d1024b418ee19881952de017` | [02-research-synthesis-light.png](assets/stitch/02-research-synthesis-light.png) |
| 3 | Task Execution Timeline & Pending R3 Approval Dialog | Desktop (2560×2048) | Light | `22f933fc6119404a960685cd99334eaf` | [03-tasks-approval-light.png](assets/stitch/03-tasks-approval-light.png) |
| 4 | Coding-Agent Workspace (Fixture Preview) | Desktop (2560×2048) | Dark | `0f71de2115204fe38af1a8310d0ebc90` | [04-coding-agent-dark.png](assets/stitch/04-coding-agent-dark.png) |
| 5 | Settings, Model Discovery, Budget & Diagnostics | Desktop (2560×2048) | Light | `c11df23b62dc4b6c99ca818e2fc60a63` | [05-settings-budget-light.png](assets/stitch/05-settings-budget-light.png) |
| 6 | Responsive Mobile Chat | Mobile (780×1882) | Light | `0202581b2b8c4f849948e8551b6bfbe1` | [06-mobile-chat-light.png](assets/stitch/06-mobile-chat-light.png) |
| 7 | Active AI Conversation (Studio v2) | Desktop (2560×2048) | Light | `e92d5531ffdc466dad9063dbc2ab1870` | [01-chat-v2.png](assets/stitch/v2/01-chat-v2.png) |
| 8 | Public Research & Grounded Synthesis (Studio v2) | Desktop (2560×2048) | Light | `89c726c42b55431f91413811009dff66` | [02-research-v2.png](assets/stitch/v2/02-research-v2.png) |

> **Studio v2 Design System Update**: Updated `assets/11062135196413489836` to **AI Assistant Studio v2** (warm porcelain `#fafaf9`, alabaster sidebar `#f4f4f2`, refined indigo `#4f46e5`, grouped navigation, right inspector collapsed by default, editorial chat canvas with floating rounded composer card, compact voice mic button, sidebar footer segmented theme toggle). Also replaced runtime-style-injecting `@angular/cdk/dialog` with CSP-pure `UiDialogService` so strict `style-src 'self'` reports `0` violations.

## Studio v3 — Editorial Forest & Crisp Slate (Superseded by Studio v3.1)
- **Stitch Project Name**: `AI Assistant — Editorial Forest Studio v3`
- **Stitch Project ID**: `16724636075398191985` (`projects/16724636075398191985`)
- **Design System Asset**: `assets/6264638954461730020` (`Editorial Forest & Crisp Slate — Studio v3`)
- **Palette**: Deep Forest Emerald `#065f46`, Dark Forest Pine sidebar `#123528`, Bright Mint glyph `#5be2a7`, Crisp Slate `#f8fafc`, WCAG 3:1 control border `#74867c`
- **Typography**: Self-hosted `Source Serif 4` (editorial display) + `Manrope` (operational UI) via `font-src 'self'`

| # | Screen Title | Device | Theme | Stitch Screen ID | Local Reference Screenshot |
| --- | --- | --- | --- | --- | --- |
| 1 | AI Assistant Workstation | Desktop (2560×2048) | Light | `113cc2f56be5472b8770bca9ab224da4` | [01-chat-workstation-v3.png](assets/stitch/v3/01-chat-workstation-v3.png) |
| 2 | Public Research & Synthesis | Desktop (2560×2048) | Light | `70441b732fa0443bade0c38cfa06dd8f` | [02-operations-workbench-v3.png](assets/stitch/v3/02-operations-workbench-v3.png) |
| 3 | Owner Sign In | Desktop (2560×2048) | Light | `0d07d2ec27924ceea5fde5439a1a2f06` | [03-auth-pairing-v3.png](assets/stitch/v3/03-auth-pairing-v3.png) |
| 4 | Mobile Chat | Mobile (780×1768) | Light | `eb3a14e03a9e4fa5bcf13557f16e5707` | [04-mobile-chat-v3.png](assets/stitch/v3/04-mobile-chat-v3.png) |

## Studio v3.1 — Cloud Blue & Soft Iris (Active Design)
- **Stitch Project Name**: `AI Assistant — Studio v3.1 (Cloud Blue & Soft Iris)`
- **Stitch Project ID**: `6478322622990938162` (`projects/6478322622990938162`)
- **Design System Asset**: `assets/14465111083490514166` (`Cloud Blue & Soft Iris — Studio v3.1`)
- **Palette**: Cloud Blue canvas `#eef2fa`, Light Sidebar `#dfe7f6`, Selected Nav `#c7d4f1`, Cards & Composer `#f5f7fd`, Soft Iris accent `#5058ba` (hover `#41499f`), Main text `#24324a`, Secondary text `#526078`, Control border `#7a87a0` (refined from `#8793aa` for WCAG 3:1)
- **Dark Theme**: Dedicated **Midnight Iris** dark palette + `System` preference retained; `light` is the default for new installations.
- **Typography**: Self-hosted `Source Serif 4` (editorial display) + `Manrope` (operational UI) via `font-src 'self'`

| # | Screen Title | Device | Theme | Stitch Screen ID | Local Reference Screenshot |
| --- | --- | --- | --- | --- | --- |
| 1 | Chat & Review Dispatch Modal | Desktop (2560×2048) | Light | `fd7a21879e8f43e0ab9b917b3ef2a22f` | [01-chat-review-send-v3.1.png](assets/stitch/v3.1/01-chat-review-send-v3.1.png) |
| 2 | Coding Agent & Review | Desktop (2560×2048) | Light | `094f7a25c03b4adc91f5d7f805c53f87` | [02-coding-diff-v3.1.png](assets/stitch/v3.1/02-coding-diff-v3.1.png) |
| 3 | Owner Sign-In | Desktop (2560×2048) | Light | `56273901bee7431bb46ab8d331e5989a` | [03-owner-signin-v3.1.png](assets/stitch/v3.1/03-owner-signin-v3.1.png) |
| 4 | Mobile Chat | Mobile (780×1768) | Light | `e382e258f37e46deb169f2cafa49f7d6` | [04-mobile-chat-v3.1.png](assets/stitch/v3.1/04-mobile-chat-v3.1.png) |

## Engineering Review & Intentional Adjustments for Angular Implementation

1. **No invented runtime telemetry**: Stitch mocks show placeholder labels such as `v2.4.1-local`, `412 tokens`, or fixed provider limits. The Angular app displays only backend-derived values (`SystemStatus`, `LiveChatProfileView`, `LocalChatProfileView`, `TavilyUsageView`, `TaskDetail`) or explicit `Not available from backend` states.
2. **Strict consent gating**: Stitch Screen 1 showed a cloud consent checkbox while displaying a local fixture pill, and Screen 6 showed a checked consent box. In Angular, cloud consent is rendered **only** when a cloud provider is selected, is **always unchecked by default**, and automatically resets on any draft, provider, history, or source-selection edit.
3. **Real vs. simulated coding-agent separation**: Stitch Screen 4 illustrates the dark-theme review workbench. In Angular, `/coding` opens in **Real Runtime Mode** showing all real specialist agents (`codex`, `gemini_cli`, `claude_code`, `antigravity`) as `blocked` pending `AGENT-ISO-01`/`02`. The interactive diff/verification workbench appears only after opting into the clearly labeled `Development Fixture Preview (Simulated · Offline Only)` toggle.
4. **CSP & local fonts**: Stitch references `Inter` and `JetBrains Mono` from web fonts. To satisfy strict offline `Content-Security-Policy` (`default-src 'none'; style-src 'self'; font-src` blocked), the Angular build uses zero CDN fonts and binds crisp local system UI and monospace stacks with tabular numerals.
5. **Approval modal legibility**: Screen 3's modal dialog is implemented using `@angular/cdk/dialog` with focus trapping, `Escape` dismissal, keyboard navigation, and monospace wrapping for the full 64-character SHA-256 fingerprint.
