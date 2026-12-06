# ADR-0002: Pydantic AI and Multi-Provider Architecture

- **Status:** Accepted
- **Date:** 2026-12-06

## Context & Evidence
The assistant must support both **OpenAI** and **Google Gemini** behind an application-owned boundary (`AGENTS.md`), maintain strict Pydantic v2 typing aligned with FastAPI, support deterministic mocked testing without live API calls, track token/cost usage accurately under a USD 30/month budget, and integrate human-in-the-loop approvals.

Local environment verification (`2026-12-06`) confirmed `pydantic-ai-slim[openai,google]` (`v2.79.0`) installs natively in Python `3.12.16` and exposes:
- `OpenAIChatModel` and `OpenAIResponsesModel` (native OpenAI integration)
- `GoogleModel` (native Google Gemini integration via `google-genai`)
- `DeferredToolRequests` / `DeferredToolResults` (pausing runs for external human approval)
- `UsageLimits` (per-run request/token ceilings)
- `TestModel` and `FunctionModel` (deterministic offline contract testing)

## Decision
Adopt **Pydantic AI (`pydantic-ai-slim[openai,google]`)** as the **single primary agent framework**, wrapped behind an application-owned `ModelGateway` abstraction (`src/ai_assistant/llm/gateway.py`). Do not install overlapping agent frameworks (such as OpenAI Agents SDK, Google ADK, or LangGraph).

## Multi-Provider & `ModelGateway` Design
- **ModelGateway Abstraction:** All orchestrator/planning calls interact with an internal `ModelGateway` interface accepting provider-neutral task context, tool schemas, and `UsageLimits`, and returning structured proposals plus normalized token usage metadata.
- **Provider-Specific Configuration:** Providers and model IDs are loaded strictly from `pydantic-settings` / `.env` (`DEFAULT_MODEL_PROVIDER`, `DEFAULT_MODEL_NAME`, `OPENAI_API_KEY`, `GEMINI_API_KEY`). Business logic, policy rules, and tests must never hardcode provider-specific model strings.
- **Model Selection & Fallback Rules:**
  - Support routing tiers via config: `low_cost` (default triage/routine), `standard` (coding/complex planning), and `flagship` (explicit opt-in escalation only).
  - Fallback occurs only with explicit recipient/scope authorization, rechecked egress and a new durable reservation. Never silently switch provider or upgrade tier.
- **Token Usage Tracking & `UsageLimits`:** Every `ModelGateway` call extracts input, cached-input, output (including reasoning/thinking tokens), and total tokens, converts them to estimated USD using configurable rate tables, settles the prior reservation in the persistent ledger, and enforces `UsageLimits` per request and per task. See [cost policy](../09_COST_AND_DEPENDENCY_POLICY.md).
- **Approval Integration:** Tools requiring R3 approval return or trigger Pydantic AI `DeferredToolRequests`. The orchestrator persists an approval record (`ADR-0005`), pauses the task in `AWAITING_APPROVAL`, and resumes only after explicit human approval supplies `DeferredToolResults`. The model is never the authorization authority.
- **Mocked Provider Testing:** Ordinary unit, security, and CI integration tests run against `TestModel`, `FunctionModel`, or `ModelGateway` fakes with zero live API calls or API keys. The owner approved controlled development and agent tests for OpenAI and Gemini. Real planning, structured outputs and tool behavior are verified in explicitly enabled tests with [live test controls](../07_TEST_STRATEGY.md). ADR-0006 keeps ordinary tests and CI offline; controlled provider API tests run separately.
- **Error Handling & Retries:** Classify retry eligibility from transport and billing evidence. Only proven safe transient failures use bounded exponential backoff (`max_retries <= 2`), with a fresh reservation per attempt. An ambiguous timeout retains its reservation. Non-transient schema/auth/budget errors fail fast and record an audit event.

## Provider-Specific Capabilities & Limitations (Verified 2026-12-06)
Provider feature parity is **not** assumed and must be contract-tested per provider:
- **OpenAI:** Supports Chat Completions and Responses APIs; prompt caching discounts repeated prefixes (~5–10% of input rate); input prompts exceeding ~272K tokens trigger long-context pricing multipliers (2x input/cache, 1.5x output). Consumer ChatGPT UI labels are not guaranteed API model IDs.
- **Google Gemini:** Thinking/reasoning tokens count toward output token billing; context caching differs between implicit-only (`gemini-4-hydrogen`) and explicit cache storage; **Free Tier** permits Google product-improvement use of prompts/responses, so **Paid Tier** billing is mandatory for private personal data.

## Framework Comparison

| Framework | OpenAI + Gemini Support | Typing & FastAPI Fit | HITL Approval & Offline Tests | Decision |
| :--- | :--- | :--- | :--- | :--- |
| **Pydantic AI** | Native first-party adapters for both OpenAI and Google `google-genai` (no LiteLLM needed) | Native Pydantic v2 schemas matching FastAPI | Native `DeferredToolRequests`, `UsageLimits`, `TestModel` / `FunctionModel` | **Selected** |
| **OpenAI Agents SDK** | Native OpenAI; has custom and third-party providers including Any-LLM and LiteLLM | OpenAI-centric abstractions | Good for OpenAI; couples non-OpenAI behavior to LiteLLM parity | Rejected |
| **Google ADK** | Native Gemini/Vertex; supports external connectors including LiteLLM for OpenAI | ADK runner/session abstractions | Optimized for Google Cloud / Vertex workflows | Rejected |

Installing one primary framework prevents conflicting retry loops, duplicate telemetry pipelines, dependency bloat, and fragmented testing harnesses.

## Consequences & Trade-offs
- **Pros:** Lean dependency tree (`pydantic-ai-slim`), zero LiteLLM proxy requirement, unified Pydantic v2 validation, deterministic `TestModel`/`FunctionModel` test coverage, clean provider swap boundary.
- **Cons:** Provider-specific edge cases (thinking token extraction, strict JSON schema nuances, streaming error shapes) must be normalized inside `ModelGateway` and verified with per-provider contract tests.

Keep provider-neutral proposals and usage records at the gateway boundary. Deferred tool results are framework continuations only. Authorization and consumption are owned by [ADR-0005](0005-policy-approval-and-safe-execution.md). Egress is checked on every actual send under [06](../06_TOOL_AND_API_CONTRACTS.md). For verification use offline TestModel/FunctionModel and transport fixtures for each provider, including Responses-only capability restrictions and provider-specific structured output and usage normalization.

[ADR-0006](0006-local-first-hybrid-intelligence-and-conversation.md) proposes adding Pydantic AI's Ollama adapter and server-owned provider-neutral message history without changing the one-framework decision. Verify capabilities per exact runtime/model and route all provider/tool requests through the same policy; no automatic paid fallback.
