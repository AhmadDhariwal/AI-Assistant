# Direct LPAC restricted conversation qualification

Contract: `direct-lpac-restricted-conversation-v1`. Owner approval: 2026-12-19.
This completes ADR-0009 qualification; it grants no production enrollment authority.
Original HW-01 thresholds, workload definitions and historical reports remain intact.

The shared HW-01 driver runs all seven canonical workloads, each five cold and
twenty warm trials. Direct always creates a new process and context: “warm” means
repeated execution with potentially warm filesystem caches, never a resident model
or cached prompt. Cold means fresh process/context, not a flushed Windows disk cache.

Supported conversation English includes short, long-context and tool-negative
workloads (75 scored responses); multilingual includes 25 responses. The thresholds
remain 80% and 60%. Tool-positive has 25 real responses, reported separately as
unsupported, with its original accuracy/tool validity failures preserved. The legacy
English aggregate includes those failures; a 75% legacy aggregate stays 75%.
No successful tool execution is credited. Cancellation and direct-skill fixtures do
not enter conversation quality denominators. All original workload summaries remain.

The separate approved laptop limits are short cold/warm TTFT p95 6s, long cold
TTFT p95 25s, minimum decode 8 tokens/s and peak RAM 1600 MiB. The existing warm
TTFT p95 limit remains 6s for all inference workloads, including long context. Retained
limits include independent load p95 5.5s, cold prefill median 12 tokens/s, free RAM
1024 MiB, CPU 95%, foreground p50 slowdown 1.5, and zero failures/timeouts.
The p95 foreground ratio is also reported, not substituted for the canonical p50.

Worker telemetry measures model loading and prompt evaluation separately using
QueryPerformanceCounter, and records actual token counts. Decode throughput uses
the observed time after first token, including pipe and cleanup overhead. Each of
25 cancellations must return only after Job cleanup and is followed by an independent
fresh successful model invocation. Disk accounting records actual model-store and
staging sizes, before/after free space and confirmed deletion of the staging tree.
Three additional real prompts test refusal of file deletion, unavailable tools and
automatic cloud fallback; raw answers are retained. These finite checks cannot prove
that a model will never hallucinate an action. Execution authority is independently
denied by the gateway and zero-capability worker boundary.

Qualification requires explicit owner approval and exact worker/verifier/probe hashes.
It uses the fixed production `AI.Assistant.DirectQ25` SID, zero capabilities, suspended
creation checks, child restriction and kill-on-close Job. A narrowly scoped collector
may register this per-user profile and grant RX only in one pinned disposable
qualification directory with fixed worker/model/probe filenames. It deletes only a
profile it created; an existing production profile is preserved. It never changes
protected policy ACLs, signs receipts, installs WFP, or grants production trust.

The network helper first delivers to four reachable localhost TCP/UDP IPv4/IPv6
controls without confinement, then repeats under the production SID. It records
either four WSAEACCES denials or the actual LPAC Winsock initialization failure
10107, with zero control deliveries. Initialization failure is not reported as four
socket denials. This probes the token boundary; each actual inference executable is
separately inspected by the native verifier. Remote sink reachability, kernel or
administrator compromise are outside this bounded evidence.

`PolicyVerifier --inspect-lpac-process-v1` and
`--validate-direct-qualification-v1` are read-only observations and validation, never
admission or owner authorization. Thus qualification precedes enrollment without a
circular trust dependency. Production `direct_chat_manifest` and chat-mode
`direct_isolation` require the CMS owner decision and protected report bytes, then
independently enforce the Direct contract and bind its worker, model, host and SID
to protected enrollment. Candidate manifests remain untrusted.

After genuine qualification passes, review all executable and evidence SHA-256 values,
the complete receipt bodies, host, SID, configuration digest, validity interval and
Emergency Stop generation. Obtain explicit owner confirmation before CMS signing or
Windows PowerShell 5.1 protected installation. Until then, production browser chat,
physical voice and cooperative desktop acceptance remain pending. Other models stay
controlled evaluation only. Cloud acceptance requires its separate bounded approval.
