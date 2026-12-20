# ADR-0010: Phase 3 DeepSeek provider integration

- Status: Implemented within the owner's 2026-12-20 Phase 3 work-package scope.
- Scope: provider engineering and deterministic offline verification. No paid-run,
  credential modification, production Direct/voice enrollment or deployment authority.

Use the locked Pydantic AI `OpenAIChatModel` with its existing `DeepSeekProvider`
and the application's guarded OpenAI SDK HTTP client. No dependency changes.
The application provider ID is `deepseek`; pin the endpoint to
`https://api.deepseek.com`. The initial reviewed profile uses `deepseek-flash`,
`max_tokens`, `thinking: {type: disabled}`, streamed usage and zero SDK retries.
Reject altered thinking/token settings at the wire boundary. Native tools remain
unavailable; function calls are only validated proposals under existing policy.

DeepSeek's native `prompt_cache_hit_tokens`/`prompt_cache_miss_tokens` require an
application usage normalization because the locked framework preserves these in
usage details but does not map them to cache reads. Validate their sum before
settlement; bill reasoning within output without adding it twice. Malformed or
missing usage and interrupted/failed sends retain uncertain reservations. Prices
are conservative peak estimates, not invoice reconciliation. Keep the shared
USD 27 operational ceiling, USD 3 protected reserve and existing audit/stop gates.

The separate `deepseek-v4-pro-nonthinking-future` configuration is deliberately
absent from both dispatch registries. It requires fresh review and authorization;
there is no alias, upgrade, or fallback from Flash.

SQLite migration 0003 adds DeepSeek to the rate-provider CHECK via the standard
create/copy/drop/rename table rebuild. Migrations 0001/0002 stay byte-for-byte
unchanged. Only the exact packaged 0003 may use the narrowly expanded migration
authorizer. Foreign keys are suspended solely around this atomic rebuild, checked
before commit, and restored in `finally`; existing IDs, child references, ledger
rows and immutable migration history are preserved. Runtime SQL permissions do
not change. Do not apply this change to owner data during engineering verification.

DeepSeek uses the existing explicit provider selection, destination/context-bound
one-use consent, durable reservation before send, cancellation, sanitized streaming
and no-fallback behavior. Settings exclude its secret from repr/serialization,
reject credentials in local inference, CI and disposable device fixtures, and
explicit local loaders clear it without reading dotenv or ambient cloud values.
Launchers already clear child environments and load only reviewed configuration;
they need no credential-specific environment inheritance.

## Separate proposal: simultaneous local and cloud operation

Superseded for the current local-only phase by the owner's accepted
[ADR-0011 Alternative A](0011-hardened-central-hybrid.md). Reconsider the separate
cloud process before Phase 4 remote exposure. The proposal below is historical.

Keep the current mutual-exclusion controls. Unified UI selection does not establish
safe concurrent inference and cloud dispatch, nor qualify failed Direct production.
A future architecture decision should define a separate cloud-owning process and
typed IPC with destination-specific consent, durable shared budget ownership,
cancellation/stop ordering, restart reconciliation, redacted message transfer and
proof that local workers never inherit credentials. This is a proposal only; no
new process, IPC boundary or relaxed authorization is implemented here.

Sources checked 2026-12-20: [DeepSeek API](https://api-docs.deepseek.com/),
[thinking toggle](https://api-docs.deepseek.com/guides/thinking_mode/),
[pricing](https://api-docs.deepseek.com/quick_start/pricing).
