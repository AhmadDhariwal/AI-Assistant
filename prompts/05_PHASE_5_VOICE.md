# Phase 5 — Advanced Voice Prompt

Read AGENTS.md and [ADR-0006](../docs/adr/0006-local-first-hybrid-intelligence-and-conversation.md). Build on Phase 2 push-to-talk and Phase 4 phone voice. Evaluate optional wake word, hands-free and continuous conversation, VAD, streaming speech, barge-in, cancellation, more natural TTS and device recovery. Always-listening requires a separate explicit owner opt-in, visible state and stop. Keep conversation/task authorization shared and raw recordings off by default. Verify latency, resource contention, privacy and supported installed voices on actual hardware. Cloud speech would need a separate approved privacy and budget decision.

Barge-in may stop speech or generation under the documented policy. It does not silently cancel an action or stand in for emergency stop.
