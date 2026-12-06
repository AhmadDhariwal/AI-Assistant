# Official Research Register

Check versions and prices again before production rollout or provider changes.

## Core Tooling & Local Verified Baseline (Retrieved & Verified 2026-12-06)
- **Python:** `3.12.16` (observed patch version; `.python-version` selects the 3.12 minor, `requires-python = ">=3.12,<3.14"`)
- **uv & `uv_build`:** `uv 0.13.13` (`uv_build>=0.13.13,<0.14`) — https://docs.astral.sh/uv/getting-started/installation/ , https://docs.astral.sh/uv/guides/projects/ , https://docs.astral.sh/uv/concepts/build-backend/
- **FastAPI:** `fastapi[standard]` `v0.165.2` — https://fastapi.tiangolo.com/tutorial/
- **Pydantic AI:** `pydantic-ai-slim[openai,google]` `v2.79.0` (verified `OpenAIChatModel`, `OpenAIResponsesModel`, `GoogleModel`, `DeferredToolRequests`, `UsageLimits`, `TestModel`, `FunctionModel`) — https://pydantic.dev/docs/ai/overview/install/ , https://pydantic.dev/docs/ai/core-concepts/agent/ , https://pydantic.dev/docs/ai/models/openai/ , https://pydantic.dev/docs/ai/models/google/
- **SQLite:** Bundled Python stdlib `sqlite3` `3.54.1` (WAL mode, `busy_timeout=5000`, `BEGIN IMMEDIATE`)
- **Tooling:** `pytest 9.2.0`, `pytest-asyncio 1.5.0`, `httpx 0.29.0`, `ruff 0.17.6`, `mypy 2.4.1` — https://docs.pytest.org/ , https://docs.astral.sh/ruff/

## Verified Provider Models & API Pricing (Retrieved 2026-12-06)

### OpenAI API (`https://platform.openai.com/docs/models`, `https://openai.com/api/pricing/`)
| Exact API Model ID | Context Window | Max Output | Input / 1M | Cached Input / 1M | Output / 1M | Notes & Limitations |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `gpt-6-luna` | ~1,050,000 | 128,000 | `$0.10` | `$0.01` | `$0.50` | Recommended default low-cost routing/triage candidate. |
| `gpt-6.1-terra` | ~1,050,000 | 128,000 | `$1.00` | `$0.05` | `$5.00` | Mid-tier general planning/execution candidate. |
| `gpt-6.2-sol` | ~1,050,000 | 128,000 | `$2.00` | `$0.10` | `$10.00` | Everyday coding and complex agent escalation tier. |
| `gpt-6.2-astra` | ~1,050,000 | 128,000 | `$8.00` | `$0.40` | `$40.00` | Heavy reasoning flagship; explicit opt-in only under USD 30/mo budget. |

- **OpenAI Limitations:** Standard rates apply up to ~272K input tokens; longer inputs trigger tiered multipliers (2x input/cache, 1.5x output). Batch API offers 50% discount for async jobs. Consumer ChatGPT UI labels are not assumed to be API IDs.

### Google Gemini API (`https://ai.google.dev/gemini-api/docs/models`, `https://ai.google.dev/gemini-api/docs/pricing`)
| Exact API Model ID | Context Window | Max Output | Input / 1M | Cached Input / 1M | Output / 1M | Notes & Limitations |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `gemini-3.5-flash-lite` | 1,048,576 | 65,536 | `$0.30` | `$0.03` | `$2.50` | Low-cost fast default candidate (cache storage `$1.00`/1M/hr). |
| `gemini-3.8-flash` | 1,048,576 | 65,536 | `$0.75` (thru 2026-12-31) / `$1.50` (from 2027-01-01) | `$0.075` / `$0.15` | `$3.75` (thru 2026-12-31) / `$7.50` (from 2027-01-01) | Explicit cache storage changes from $0.50 to $1.00 per 1M tokens/hour on 2027-01-01. |
| `gemini-4-hydrogen` | 1,048,576 (unified) | 65,536 sync (long-decode extendable) | `$1.50` | `$0.075` (implicit only) | `$7.50` | Mid-tier Gemini 4; implicit caching only (no explicit cache storage). |
| `gemini-4-neon` | 1,048,576 unified | 65,536 sync / up to 1,048,576 long decode | `$3.00` | `$0.15` | `$15.00` | Paid only; implicit caching only. |
| `gemini-4-carbon` | 1,048,576 unified | 65,536 sync / up to 1,048,576 long decode | `$4.00` | `$0.20` | `$20.00` | Paid only; implicit caching only; owner opt-in. |

- **Gemini Limitations:** Internal reasoning/thinking tokens are billed as output tokens. **Free Tier** permits Google product-improvement use of prompts/responses; **Paid Tier** is required for personal/private tasks.

## Alternatives & Later-Phase References
- OpenAI Agents SDK (`openai-agents[litellm]`): https://openai.github.io/openai-agents-python/ (evaluated & rejected as primary framework in `ADR-0002`)
- Google ADK (`google-adk` + `litellm`): https://github.com/google/adk-python (evaluated & rejected as primary framework in `ADR-0002`)
- WinApp CLI & UI Automation (Phase 2): https://learn.microsoft.com/en-us/windows/apps/dev-tools/winapp-cli/ , https://github.com/microsoft/winappCli/blob/main/docs/ui-automation.md
- Playwright Python (Phase 3): https://playwright.dev/python/docs/intro
- AGENTS.md & Copilot Instructions: https://agents.md/ , https://docs.github.com/en/copilot/concepts/prompting-and-context/custom-instructions
- OWASP LLM Top 10: https://owasp.org/www-project-top-10-for-large-language-model-applications/

## API restrictions relevant to Phase 1

OpenAI's four listed models have a 922,000-token input maximum and the stated combined context/output ceilings. Terra tool calling requires Responses. Luna Chat Completions function calls require reasoning effort none. Cache writes can be billed separately from cached reads; Standard price bounds must also include long-context multipliers. Sol/Astra Ultrafast prices have their own scheduled change and are outside the initial Standard profiles. [API model catalog](https://developers.openai.com/api/docs/models), [official pricing](https://developers.openai.com/api/docs/pricing), [Gemini pricing](https://aistudio.google.com/docs/pricing).

## Provider privacy profile review — 2026-12-06

- **OpenAI API:** API content is not used for training by default unless the account opts in. Abuse monitoring generally retains content and metadata up to 30 days with legal/safety exceptions. Responses can also retain application state by default. Use foreground Responses with `store=false`, disable optional data sharing, hosted tools and stateful features, and review caching/endpoint exceptions. ZDR and Modified Abuse Monitoring require eligibility and account configuration. Verify actual organization/project controls before enabling. [OpenAI data controls](https://developers.openai.com/api/docs/guides/your-data).
- **Gemini Developer API:** Require active billing and a reviewed project. Paid prompts/responses are generally excluded from product improvement under the Additional Terms, with limited abuse/security/legal retention and possible storage in other countries. Separate project AI Studio logging may be on by default (Interactions, and Generate Content projects created on or after October 26, 2026). Default maximum log retention is 55 days when enabled, with shorter options. Dataset retention differs. Disable discretionary request logging, data sharing/contribution, and grounding for this profile. Confirm actual project switches and regional terms. [Gemini Additional Terms](https://aistudio.google.com/docs/terms), [AI Studio logs policy](https://aistudio.google.com/docs/logs-policy).

The owner approved controlled development and agent testing for both providers and a shared USD 27 operational ceiling within USD 30/month. Account entitlements, profile pricing, controls and billed behavior were not reverified during documentation closeout. Validate exact profile prices and account switches before an opted-in live run. Use synthetic/public fixtures and collect actual response, planning, structured-output and tool-call evidence under LIVE-01–03. Sensitive transmission remains blocked by default. [Egress contract](06_TOOL_AND_API_CONTRACTS.md).

## ADR-0006 research — local inference, conversation and voice

Official sources reviewed on 2026-12-06. An import-only probe in the existing venv printed `2.79.0 OllamaModel OllamaProvider`. It did not start a runtime or send an inference request.

| Profile | Documented interface and project limits |
| --- | --- |
| Ollama local | Pydantic AI's OllamaModel/OllamaProvider uses OpenAI-compatible Chat Completions. Ollama supports a subset of the OpenAI API. Pin loopback, disable cloud, restrict loaded models/parallelism/queue and verify tool calls, streaming, JSON schema and effective context with the exact installed version and artifact. Native JSON schema availability in the runtime does not guarantee task accuracy or equivalent tools. [Pydantic Ollama](https://pydantic.dev/docs/ai/models/ollama/), [Ollama API](https://docs.ollama.com/api/openai-compatibility), [local-only and resource configuration](https://docs.ollama.com/faq), [context](https://docs.ollama.com/context-length). |
| OpenAI | Use verified per-model endpoint and capability. Terra tool use needs Responses; Luna Chat Completions tool use is restricted. Streaming, typed output and tool results need separate LIVE-01–03 coverage. [Model docs](https://developers.openai.com/api/docs/models). |
| Gemini | Use native adapter and verify candidate/version tool schemas, streaming events, structured output and usage counters separately. Thinking and cache accounting remain provider-specific. [Models](https://aistudio.google.com/docs/models), [Pydantic Gemini](https://pydantic.dev/docs/ai/models/google/). |
| Conversation | Use the framework streaming/history interface through server-owned neutral history adapters. Persist the application projection independently. Do not decode browser-uploaded history as trusted calls or system state. [Pydantic AI](https://ai.pydantic.dev/), [history](https://pydantic.dev/docs/ai/core-concepts/message-history/). |
| Windows voice | whisper.cpp documents CPU-only inference and quantization. SAPI exposes TTS through installed speech engines. Test native input capture, installed voices, stop and resource contention. [whisper.cpp](https://github.com/ggml-org/whisper.cpp), [Microsoft SAPI overview](https://learn.microsoft.com/en-us/previous-versions/windows/desktop/ee125077(v=vs.85)). |
| Specialists/browser | Review Codex and Gemini supported CLI interfaces, structured results, actual auth and billing, network constraints and permitted worktree scope. Treat approved browser workflows separately. [Codex CLI](https://learn.chatgpt.com/docs/codex/cli), [Gemini CLI headless](https://geminicli.com/docs/cli/headless/), [Playwright](https://playwright.dev/docs/intro). |

Reported deployment host: Windows 11 Pro, i5-8365U, 4 cores/8 logical, 16 GB RAM, UHD 620 integrated graphics, 512 GB SSD, C: 44 GB free, D: 70 GB free. No dedicated NVIDIA assumption. Qwen's published dense family includes near-2B (e.g. 1.7B) and 4B candidates. Compare small quantized artifacts locally without hardcoding IDs. For HW-01, record exact model/runtime/digest, quantization/context, single-model residency, peak RAM/CPU, first-token latency, token throughput, typed tool-selection accuracy, English/multilingual understanding, disk and responsiveness under concurrent ordinary applications. Results and operating thresholds are pending measured acceptance. [Qwen reference](https://qwenlm.github.io/blog/qwen3/), [test matrix](07_TEST_STRATEGY.md#hardware-and-later-phase-evidence).

## Phase 0B-5 review evidence

- Ollama's local-only flag disables documented cloud features. Effective network denial still requires verified OS enforcement. Provisioning and serving are separate identities or environments. [Ollama FAQ](https://docs.ollama.com/faq), [Windows Filtering Platform](https://learn.microsoft.com/en-us/windows/win32/fwp/about-windows-filtering-platform).
- Windows Job Objects can manage lifetime and descendants. They do not grant filesystem/network isolation; a disposable VM or equivalent must enforce those boundaries, with firmware/edition/configuration feasibility measured later. [Job Objects](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects), [Hyper-V](https://learn.microsoft.com/en-us/windows-server/virtualization/hyper-v/overview?pivots=windows), [Windows Sandbox configuration](https://learn.microsoft.com/en-us/windows/security/application-security/application-isolation/windows-sandbox/windows-sandbox-configure-using-wsb-file).
- For local chat use the owner-pairing and short-lived bearer contract. An HttpOnly cookie limits JS token access but still needs CSRF controls owing to ambient credentials; validate exact origin and use CSP for XSS. [Windows credential management](https://learn.microsoft.com/en-us/windows/win32/secauthn/credentials-management), [cookie attributes](https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/Set-Cookie), [OWASP CSRF](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html).
- [Playwright auth](https://playwright.dev/docs/auth) documents that saved browser state can carry sensitive credentials. This project separates search, public automation, enrolled authenticated websites and separately authorized ChatGPT browser interaction. No session state export or compatibility assumption. [Retrieval contract](06_TOOL_AND_API_CONTRACTS.md#external-research-and-retrieval-scope).
- No phone transport/provider selected and no hosting spend approved. Evaluate [transport options](03_ARCHITECTURE.md#phase-4-transport-decision-blocked) with an owner-accepted ADR before Phase 4. HW-01 methodology and selection are in [07](07_TEST_STRATEGY.md#hw-01-reproducibility-and-selection), with all model measurements pending.
