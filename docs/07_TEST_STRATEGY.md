# Test strategy

Record command, exit code, observed evidence and scope. Test requirements here are future Phase 1 acceptance evidence unless recorded as executed in a report.

## Phase 0 architecture and packaging

Verify owner boundaries, ADR/document links, six Mermaid diagrams, backlog, gate and open decisions. Verify uv lock check, clean locked sync, wheel/sdist build and independent artifact import with no source path. Run pytest, Ruff, mypy and a bounded provider-free TestModel smoke. Verify default Windows asyncio, asyncio.run, sleep, loopback TCP and shutdown on Python 3.12.16 with a bounded timeout. Test only synthetic fixtures.

## Phase 1 mocked runtime

| ID | Required tests |
| --- | --- |
| AUTH-01 | Missing and invalid token give 401 before sensitive processing on all routes, limited identity gives 403, owner passes, health is minimal, missing config blocks startup. Rotate and reject old token. |
| AUTH-02 | Loopback only, wrong/duplicate Host and forbidden Origin rejected; native rejects any Origin and authenticated chat permits only exact same-origin fetch per docs/06, no CORS grants, malformed/overlarge/wrong-type JSON rejected, redacted errors. |
| API-01 | Concurrent keyed requests insert once, different fingerprint conflicts, exact replay wins over budget/stop/rate/new routing, no replay enqueues. |
| API-02 | Exhaustive legal/invalid state transitions, request/response contracts, stale versions, pagination and authenticated resume variants. |
| APP-01 | Exact preview binding, argument/target/version changes fail, concurrent consume/replay yields at most one intent. |
| APP-02 | Pending and approved expiry at exact UTC boundary, reject then block, replan and cancel revocation, no expired dispatch. |
| EXEC-01 | Barrier-controlled cancel vs dispatch and verification. Observe 202 before cleanup, distinguish known effects from unknown outcomes, no duplicate attempt. |
| EXEC-02 | Both gate orderings for stop/dispatch, persistent latch across restart, auth/generation on reset, failure to persist and Windows child-tree termination. No late callbacks start after stop. |
| DB-01 | On a temp file, verify real PRAGMAs, migration checksums/version, rollback of earlier DDL on later failure, unknown and corrupted versions rejected. |
| DB-02 | Single in-memory connection only; WAL readers + writer on temp file, writer contention, foreign-key checks and no open write transaction during external work. |
| DB-03 | Two processes on protected temp path, alias/second owner denied, recovery after first exits; backup verify/checkpoint busy and offline restore under same lock. |
| REC-01 | Inject crashes around approval, intent, launch, result commit and verification commit. Exercise queued, ready, approved and cancelled recovery. Before result commit, a durable intent or STARTED attempt with uncertain effects enters UNKNOWN_OUTCOME even without launch acknowledgment. A proven repeat-safe interruption requires explicit guarded resume. After result commit and before verification commit, task and step stay VERIFYING. Race worker claims and assert exactly one verifier-only claim reusing the existing durable execution evidence. Assert zero new durable dispatch intents, unchanged original attempt ID and execution-attempt count, no original action replay, no new execution attempt and no additional approval consumption during verifier-only recovery. Verify positive evidence advances via the normal verified-step transitions and inconclusive evidence about a possible effect gives UNKNOWN_OUTCOME without dispatch. With insufficient evidence, assert that the claim alone cannot authorize an additional verification operation. Any such operation must independently pass the existing shared authorization, execution, stop, egress and budget controls. Exercise denial by the emergency-stop latch and other applicable controls. When verification cannot safely proceed, preserve the unresolved outcome under existing lifecycle states, with no manufactured success or dispatchable uncertain effect. Restart again before and after verification commits. Check that a persisted latch or winning cancel prevents normal completion or continuation, and that CANCELLED requires quiescence and known outcome. Owner-requested evidence-only reconciliation of UNKNOWN_OUTCOME remains possible under the latch with no dispatch. [Lifecycle](05_DATA_AND_TASK_LIFECYCLE.md#startup-reconciliation). |
| COST-01 | Concurrent OpenAI and Gemini attempts and live runs compete for the same balance. Verify the writer admits settled usage plus new holds up to USD 27, rejects any higher amount, and never allocates the USD 3 reserve. Verify atomic settlement/release and duplicate callback handling. |
| COST-02 | Timeout retains full hold, definite pre-send failure releases, restart distinguishes RESERVED/SENDING, rollover and effective tariffs recheck, unknown pricing fails closed, retry/fallback reserves separately. |
| PRIV-01 | All seven permissions and overlapping classes, missing/changed workspace grant even for public source, incorrect provider/model/scope/purpose and expiry, mandatory redaction, no secrets in HTTP, DB audit or logs, disallowed provider settings. Capture mocked outbound body. |
| PRIV-02 | Cross-provider fallback blocked without destination grant, mixed billing window requires conservative holds; no retries outside gateway. |
| PROV-01 | Mock transport for each provider's typed output, deferred calls, response usage/reasoning, schema rejection, rate-limit and bounded retry. Framework TestModel exercises orchestration separately. |
| INT-01 | Mock end to end verified success, approval, denial, timeout, cancellation and restart, with meaningful audit and no live provider/host filesystem actions. |

## Phase 1 isolated Windows security

Create each fixture under a unique temporary directory, with synthetic in-root/outside sentinel files and synthetic independent repositories. Never use the owner workspace, demo repository, database or .env. Link tests need a Windows/NTFS runner with required fixture privileges. A skipped containment test blocks enablement of the corresponding tool.

| ID | Required tests and evidence |
| --- | --- |
| SEC-WS-01 | List pinned root via no-path operation and read valid strict descendants using same handles. |
| SEC-WS-02 | Fixed Git status and separately gated diff only in an enrolled synthetic repo. Hash index/metadata and inspect filesystem writes before/after; no index refresh. |
| SEC-WS-03 | Traversal, encoded and mixed separators, empty/dot components and drive-relative input rejected. |
| SEC-WS-04 | Parent source sentinel, Git internals, credential filenames and secret content denied. |
| SEC-WS-05 | Sibling prefix collision denied. |
| SEC-WS-06 | Drive root and profile paths denied using dummy input and fixtures. |
| SEC-WS-07 | UNC and rooted path spellings rejected before attempted I/O. |
| SEC-WS-08 | Device and extended paths, ADS, DOS reserved names/suffixes, trailing dots/spaces rejected. |
| SEC-WS-09 | File/directory symlinks denied without consuming target contents. |
| SEC-WS-10 | Junctions, mount/reparse, unknown tags and inner/outer swaps fail closed. |
| SEC-WS-11 | No parent Git discovery and no external git-dir, worktree, common-dir, index, object directories, alternates, filters/config includes or network. Verify read-only process constraints with sentinel telemetry. |
| SEC-WS-12 | Root identity changed/replaced, model scope tampering, concurrent directory swaps between validation/use. Verify denial audit and no outside bytes read. |
| SEC-WS-13 | Hard links inside/outside and concurrent alias changes denied or otherwise proven isolated. Check alternate names and directory entry staleness. |
| SEC-WS-14 | Attempt index mutation, writer config and unexpected launch; protected state stays unchanged and executor fails closed. |
| SEC-WS-15 | Phase 1 write tool denied. Future enablement requires directory-redirection and exclusive handle-relative creation tests. |

## Opt-in live provider acceptance

CI is permanently offline. No configuration, test selector, credential or authorization can enable a live call in CI. Ordinary pytest and unit suites also use offline models or fakes. Exercise the CI denial with a mocked transport and a fully opted-in profile, and assert zero live sends.

P1-05 delivers the harness and validates it with mocks. P1-07 integrates and verifies the shared gate with mocks. P1-08 collects LIVE-01–03 evidence for OpenAI and Gemini separately after P1-07 passes, in separately owner-authorized development/test runs outside CI. Use a dedicated test selector and explicit per-run opt-in for a reviewed destination profile, finite input/output token bounds, request/retry caps, a deadline and a run spending cap. Missing controls prevent the run. Use only synthetic or public fixtures without real conversations, private workspace source or personal information.

| ID | Required evidence |
| --- | --- |
| LIVE-01 | For OpenAI and Gemini separately, obtain an actual provider response. Verify the configured destination/model, real agent planning with a schema-valid typed plan, and structured output parsing and validation. Assert stable behavior rather than exact wording. |
| LIVE-02 | For each provider, observe an actual tool call with validated name/arguments, pass a deterministic synthetic tool result, and verify a provider continuation. Fake tools have no host side effects. A provider proposal cannot authorize an action. |
| LIVE-03 | Record per-attempt reservations, actual token usage and settlement. Verify denial paths (unknown price, missing opt-in, exhausted run cap or unauthorized fallback) using mock transport. |

Collect sanitized attempt and provider request IDs, profile, validation outcome, usage and settlement. This is evidence for claiming live behavior verified for the profile, after the runtime exists. [API and egress](06_TOOL_AND_API_CONTRACTS.md), [cost policy](09_COST_AND_DEPENDENCY_POLICY.md).

## Hybrid and conversation acceptance

| ID | Required evidence |
| --- | --- |
| CHAT-01 | Authorized history/create/select, pagination, concurrent same-key submission, stale revisions, snapshot restore, provider-neutral replay and owner isolation. Reject injected roles, system instructions, internal tools and provider selection. Verify archive/deletion and backup restore do not resurrect content. |
| CHAT-02 | Stream delta order, backpressure, disconnect/reconnect and cursor expiry, stop and interrupted status, no duplicate turn or hidden reasoning. Chat-to-task once only on explicit input; separate turn stop and task cancel. Show sanitized approval, external-agent wait, verification and failure. |
| CHAT-03 | Real browser security fixtures for origin/host/marker, cross-origin mutation, CSP/embed checks, plaintext rendering, no secrets or persistent credentials in assets, logs, or storage. |
| ROUTE-01 | Deterministic skill uses zero inference; local/mock uses same gate, fail closed on missing model, unsupported tool/output or cap. No cloud fallthrough, grant reuse or bypass of the USD 27 ceiling. |
| LOCAL-01 | Mock loopback transport; then on an explicitly approved offline Ollama fixture validate local streaming, tool schema rejection, tool selection, structured output and cancellation for the exact candidate profile. Deny cloud tags, LAN targets and redirects. |

## Hardware and later-phase evidence

HW-01 runs only as a separately owner-authorized standalone offline benchmark on the target Windows host. Require passing LOCAL-NET-01/02 evidence for the exact inference boundary, separately owner-authorized provisioning of enrolled candidate artifacts, and frozen owner-approved workloads and performance thresholds before the scored run. P1-08 reviews existing qualifying evidence or collects it through a separately authorized run. Real local inference stays disabled until LOCAL-NET-01/02 and HW-01 pass for the selected profile. See [benchmark protocol](#hw-01-reproducibility-and-selection).

VOICE-02: In Phase 2 test local whisper.cpp and SAPI alongside harmless UIA, visible mic state, English transcript accuracy, non-English evaluation, spoken playback, installed voice differences, stop-speaking, basic cancel, no retained raw audio, and interaction with the local inference CPU/RAM budget.

The [Phase 2 backlog](phase-2/P2_IMPLEMENTATION_BACKLOG.md) and [P2-05 handoff](phase-2/P2_05_HANDOFF.md) map offline IPC, UIA bridge, cross-process interlock, and VOICE-02 fixtures (`test_desktop_ipc.py`, `test_desktop_execution.py`, `test_voice_conversation.py`, `test_p2_integration.py`, `voice_browser.test.cjs`, and synthetic-voice Chromium E2E) to separate [personal-laptop acceptance](phase-2/PERSONAL_LAPTOP_ACCEPTANCE_RUNBOOK.md). Run real desktop and audio checks only under separate owner authorization. Freeze the device and quantitative criteria before measurement. The owner accepted [ADR-0007](adr/0007-windows-interactive-execution-and-local-voice.md) for Phase 2 offline implementation and testing.

REMOTE-04: In Phase 4 test same IDs, authorization/revocation, reconnect from stale cursor, duplicate/offline requests, task and approvals and supported phone capture/playback. ADVVOICE-05: Test explicit always-listening opt-in, wake-word behavior, interruption and device recovery in Phase 5. MEMORY-06: Verify normal chat does not become permanent memory without separate governed enrollment in Phase 6.

## Review findings tests

All seven Phase 0B-5 findings and the corresponding acceptance tests remain mandatory at their applicable phases after owner acceptance of ADR-0006. No feature may be enabled before its applicable gates pass.

| ID | Required future evidence |
| --- | --- |
| LOCAL-NET-01 | Authorized synthetic fixture first proves its local network can reach the instrumented external/LAN/DNS sinks from a permitted control process. Run the exact inference identity, runtime and children; verify only scoped gateway loopback traffic, no external DNS or IPv4/IPv6 traffic, and no access to a local relay. Capture OS enforcement and connection evidence. Do not send actual private prompts to test sinks. |
| LOCAL-NET-02 | Reject cloud/remote tags, missing/modified artifact, provisioning commands, direct LAN listener, redirects and proxy settings. Simulate revoked policy, a changed process/child, restart or update. Assert stop/quarantine, redacted audit, no silent download and zero fallback/provider calls. |
| AUTH-PAIR-01 | Native credential never reaches JS; check pairing single-use race, expiry, replay/throttle, origin and stale tokens, idle/absolute expiry and rotation/revoke/restart including active streams. Wrong client/origin and preflight fail; no auth material in URL, logs or persistent browser storage. |
| AUTH-PAIR-02 | Cross-site requests cannot bootstrap or change state; same-origin authenticated requests work. Make a synthetic hostile message render inert, CSP blocks inline/third-party code, no clickjacking and private responses are not cached. |
| CANCEL-01 | Barrier-controlled stop-before-launch and launch-before-stop for turns, linked task handoff, task steps and emergency stop. Assert no extra execution or deltas after stop wins, exact repeat responses, no automatic restart, and independent chat/task scope. |
| CANCEL-02 | Fake provider and disposable child tree: verify cooperative stop, timeout escalation and observed full cleanup (job/VM), suppression of late deltas, reset blocked until local quiescence, restart reconciliation and retained uncertain billing. A process exit alone does not prove an external side effect was undone. |
| AGENT-ISO-01 | In a synthetic Windows fixture prove guest/worktree access works but host, other worktrees, credentials, reparse aliases, IPC, host services and forbidden network/DNS are denied for both launcher and descendants. Verify intentionally allowed connected destinations only if supported. |
| AGENT-ISO-02 | Test no network with reachable but denied sinks, no inherited credentials or host mounts, bounded artifact intake, timeout/cancel/stop cleanup, and denial on policy drift or sandbox setup failure. Adapter stays disabled unless all applicable evidence passes. |
| RETRIEVE-03 | Separate mock/fixture tests for public search, public browsing, authenticated site and ChatGPT adapter. Exercise explicit intent, exact origin/destination, minimal query, egress/approval rejection, scope and expiry, untrusted content, no session reuse/credential export and no implicit fallback. |
| REMOTE-GATE-04 | No remote route active until owner accepts transport ADR. Then verify only the scoped gateway is reachable, unauthorized/revoked devices fail, reconnect and replay work, and media/retention match approved transport. |

### HW-01 reproducibility and selection

Record Windows build, CPU and RAM, power plan/on-AC status, available disk, baseline foreground workload, model digest/quantization, Ollama version, thread count, context and output limits, fixed prompt set and deterministic settings where supported. Compare near-2B and 4B candidates one resident at a time. Keep configs and prompt order reproducible. Include a direct-skill/no-inference baseline and representative conversation, short/long context, English and owner-selected multilingual examples, positive/negative tool choices, cancellation and other ordinary apps running concurrently.

For each admitted configuration, propose at least five fresh-process cold runs and 20 warm runs per defined workload, recording failed/aborted runs too. Measure monotonic first-token latency, output tokens per decode second, end-to-end latency, resident and peak working-set/commit memory, CPU utilization (document sample interval and normalization), process-tree workspace/disk usage, tool-choice and argument validity against fixed answers, multilingual correctness, and foreground workload responsiveness relative to idle inference. Report sample count, median and p95 where meaningful, max memory/CPU and failure/timeout counts. Preserve sanitized measurements, exact commands/settings and logs sufficient to reproduce them. Report limitations such as OS cache effects explicitly; never infer cold disk behavior from process restart alone.

Before scoring the acceptance set, collect user goals and baseline responsiveness and agree with the owner on measurable thresholds for memory headroom, CPU contention, cold/warm latency and speed, English/multilingual and tool accuracy, timeouts and concurrent app slowdown. Use separate calibration trials to set practical bounds, document thresholds, workload and units, freeze them before the scored run, and obtain approval for any revision before rerunning. Select the smallest suitable configurable profile meeting all limits; if none passes keep real local inference disabled. No successful hardware result is asserted in Phase 0.
