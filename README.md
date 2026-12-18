# AI-Assistant

Local-first personal assistant project for Windows. The owner accepted the Phase 1 development handoff and authorized Phase 2 offline development. Phase 1 runtime acceptance remains open on the personal laptop. The company laptop is limited to development and offline testing. The owner accepted ADR-0007 for P2-02 offline IPC and lifecycle development. Personal-laptop qualification and desktop capability enablement require separate authorization.

- [Phase gates](docs/08_ROADMAP_AND_GATES.md) and [Phase 0B-4 review report](docs/reports/phase-0b-4-adr-0006-architecture-update-2026-12-06.md)
- [Architecture](docs/03_ARCHITECTURE.md) and [threat model](docs/04_SECURITY_AND_THREAT_MODEL.md)
- [Phase 1 implementation backlog](docs/phase-1/P1_IMPLEMENTATION_BACKLOG.md)
- [Phase 1 handoff and open acceptance](docs/phase-2/PHASE_1_TRANSITION_AND_PHASE_2_PLAN.md) and [Phase 2 implementation backlog](docs/phase-2/P2_IMPLEMENTATION_BACKLOG.md)

Use Python 3.12 and the approved uv binary with the checked-in lockfile. Supply `LOCAL_API_TOKEN` through the process environment using a trusted local launcher. Generate it from at least 32 cryptographically random bytes and encode it as unpadded base64url. Use `.env.example` as the settings reference. The bootstrap reads the process environment and leaves dotenv loading to the launcher.

Run `python -m ai_assistant` in the project environment. The command validates configuration, emits structured bootstrap events and exits. The configured listener address is `127.0.0.1:8000`. HTTP serving and persistence are covered by later Phase 1 packages.

Offline testing is the default. The Phase 1 backlog specifies controlled, opt-in OpenAI and Gemini development tests. The owner accepted [ADR-0006](docs/adr/0006-local-first-hybrid-intelligence-and-conversation.md) and authorized P1-01 on 2026-12-06.
