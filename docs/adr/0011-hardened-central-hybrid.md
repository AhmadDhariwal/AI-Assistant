# ADR-0011: Hardened central application with isolated local workers

Status: **Accepted**, owner authorization 2026-12-20, P3-01C.
**Amended by [ADR-0017](0017-phase4-remote-access.md), 2026-12-26:** the credential process was
reconsidered for remote access. The owner accepts that the core still holds the keys for Phase 4 Stages
2–4 only. Stage 5 needs that process or a new owner decision. **2026-12-29:** still open. Stage 5 is locked in the
ordinary Studio and may run only in the phone test, with invented keys
([amendment](0017-phase4-remote-access.md#stage-5-only-for-the-phone-test-2026-12-29)).

Decision: **Alternative A — Hardened Central Application Process with
Out-of-Process Isolated Local Workers**. This supersedes ADR-0010's proposed
separate cloud process for the present local-only phase, not its acceptance gates.

Retain one authenticated loopback FastAPI application, ModelGateway, policy engine,
single SQLite writer, durable budget and existing isolated local worker adapters.
No new daemon, framework, dependency or infrastructure is required. No automatic
cloud fallback, provider upgrade or local production enrollment is authorized.
Existing paid approvals are consumed; this work permits zero paid requests.

## Five required boundaries

1. A single non-queued inference slot in the existing ExecutionGate covers mock,
   Direct, Ollama and every cloud provider. Competing inference fails before any
   reservation/send; the owner retains the slot until cancellation, usage/uncertain
   settlement and isolated-worker cleanup finish. The existing stop ordering lock,
   durable latch, shutdown cancellation and uncertain-charge ledger remain authoritative.
2. The central gateway protects *all* configured cloud credentials and LOCAL_API_TOKEN
   across payloads, headers, responses, proposals and rolling stream chunks, regardless
   of the chosen provider. DeepSeek joins protected environment key classifications.
   Minimal child environments and scans are supplementary. Direct must still use its
   zero-capability LPAC, restricted child creation, explicit inherited handles and
   kill-on-close Job. Hybrid Ollama stays unavailable: legacy network-only WFP evidence
   does not attest credential-file or parent-process denial. No arbitrary local daemon
   becomes trusted because a loopback port responds. Real bounded LPAC file/parent
   probes use synthetic credentials only and cannot commission any model or runtime.
3. Conversation sends pass through the existing deterministic router after server
   profile/eligibility validation. A selected destination is exact; cloud requires
   its destination-specific consent. Direct identities require independently verified
   runtime eligibility. Routing cannot grant policy authority or try another provider.
4. Discovery enumerates eligible Direct and Ollama independently alongside configured
   OpenAI, Gemini and DeepSeek. Capability state distinguishes detected, configured,
   evaluation-only, blocked and commissioned. Evaluation Direct is never production.
5. Full completed conversation context is included or rejected at an explicit bound;
   no oldest-message truncation. The owner may explicitly select *only this message*
   for a cloud turn or start a new conversation. Selection is bound to one-use consent,
   exact destination/model, revision, message IDs/content digests and idempotency.
   Restricted contexts are rejected both during consent and immediately before send.
   Privacy scanning is incomplete; owner review and data minimization remain necessary.

## Explicit hybrid composition

`HYBRID_PROFILE` selects architecture `central-isolated-workers-v1` and a closed,
unique list of requested provider IDs. It requires unified selection and a durable
database, and is incompatible with all three legacy runtime flags. `-Hybrid` loads
this composition explicitly. Existing offline-only and live-only launchers retain
their behavior and validators. Provider membership requests discovery; it grants no
cloud consent, local commissioning, network permission or hardware acceptance.

The central process owns cloud secrets. Local calls receive a credential-free settings
view and run through independently validated worker boundaries; the gateway keeps its
central secret set to reject accidental disclosure into that local view's payload.
Sequential eligible provider switching reuses the same conversation database and gate.
Unverified local runtimes remain blocked even when cloud configuration is valid.

## Residual risk and Phase 4 reconsideration

Arbitrary code execution in the central process can read its credentials and can
attempt to subvert application authorization. `SecretStr`, redaction, environment
removal and exact-string/pattern scans are **not security isolation boundaries**.
Protection from a compromised local worker depends on OS token, ACL, handle, process
and network enforcement. A compromised owner/admin/kernel is outside this boundary.
Privacy classifiers cannot recognize all sensitive data or encode arbitrary owner intent.

Before Phase 4 remote exposure, reconsider a separately isolated cloud credential
process and its authenticated IPC, cancellation, ledger and message-minimization
contracts, alongside the mandatory remote transport ADR. This decision does not
authorize any remote listener, production Direct/voice, coding agent or browser mutation.
