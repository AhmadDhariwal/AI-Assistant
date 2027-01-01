# Proposed amendment to ADR-0006 · Direct local screening worker

**Status** · Proposed. Owner decision pending.

## Phase 2 amendment, 17 December 2026

Use the demonstrated DirectWorker llama.cpp path for explicitly selected evaluation
turns in Direct and Unified. The worker consumes GGUF files already in the local
inventory through staged, pinned files. No daemon is required. Unified shares the
existing conversation store, stop control and ledger. Cloud selection remains
independent, explicit and subject to consent and budget. No automatic escalation.
The five evaluation profiles have no tool authority. Keep production unregistered
pending the independent launch evidence in proposed ADR-0008 and HW-01.

Prefer a single CPU llama.cpp process per screening turn under ModelGateway. Bind the executable, template, weights and reviewed synthetic workload to an isolated process with inherited pipes and a one-process Windows Job. Require owner approval, verified OS isolation and explicit screening authorization before evaluation. Production migration requires separate approval after HW-01, chat grant and provenance integration, and verified cancellation and cleanup. Keep accepted Ollama routing and qualification gates in force. See the [engineering report](../phase-2/CORE_RUNTIME_REPORT.md).

## Deferred alternative

The earlier proposal used POST http://127.0.0.1:11434/api/chat. Its controls below apply only if the owner selects an isolated Ollama architecture.

| Native fields | Required behavior |
| --- | --- |
| model, messages, stream | Use the exact enrolled tag and bounded authorized history after the existing content grants and durable send intent. Require ordered, bounded UTF-8 NDJSON. Validate the model on every event and require one terminal event. |
| options.num_ctx, options.num_thread, options.num_gpu | Apply the approved context and CPU thread count, with GPU disabled for CPU-qualified profiles. Verify the actual runtime applied the options. |
| options.num_predict, temperature, top_p | Enforce approved generation and sampling limits. Check reported token counts and reject malformed, truncated or contradictory terminal evidence. |
| think | Send false when supported by the exact tag and installed release. Reject undeclared thinking, output formats, tools and images. |
| keep_alive | Start with zero for a one-resident-model profile. Closing the stream requests cancellation. Independently verify unload and process-tree quiescence before releasing the slot. Quarantine unconfirmed cleanup. |

Keep the transport direct IPv4 loopback without redirects, proxies, caller-supplied endpoints or provisioning paths. The owner-scoped screening grant needs verified isolation and immutable inventory, without assuming HW-01 already passed. Production still requires accepted HW-01 evidence. Enablement requires reviewed streaming, option enforcement, cancellation and process-containment evidence on the acceptance host. [Native chat](https://docs.ollama.com/api/chat) · [OpenAI compatibility](https://docs.ollama.com/api/openai-compatibility)

## Consolidation note (2026-12-18)

Consolidated into [ADR-0009](0009-phase2-direct-lpac-and-voice-architecture.md), which selects the stateless `DirectWorker.exe` LPAC path as the recommended Phase 2 local inference runtime and leaves the Ollama TCP alternative deferred pending a separate isolation decision.
