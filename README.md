# AI-Assistant

Local-first personal assistant project for Windows. Phase 0B provides architecture, packaging and the Phase 1 plan. The current source contains a package initializer and packaging smoke test.

- [Phase gates](docs/08_ROADMAP_AND_GATES.md) and [Phase 0B-4 review report](docs/reports/phase-0b-4-adr-0006-architecture-update-2026-12-06.md)
- [Architecture](docs/03_ARCHITECTURE.md) and [threat model](docs/04_SECURITY_AND_THREAT_MODEL.md)
- [Phase 1 implementation backlog](docs/phase-1/P1_IMPLEMENTATION_BACKLOG.md)

Use Python 3.12 and the approved uv binary with the checked-in lockfile. Keep secrets in the ignored owner-only .env or an approved Windows secret store. Offline testing is the default. The Phase 1 backlog specifies controlled, opt-in OpenAI and Gemini development tests. Begin implementation only after explicit owner authorization.

[Proposed ADR-0006](docs/adr/0006-local-first-hybrid-intelligence-and-conversation.md) covers authenticated Phase 1 conversation, direct skills and local Ollama, Phase 2 basic voice, Phase 4 phone conversations and Phase 5 advanced voice. Independent review and owner acceptance are pending. The owner has not authorized P1-01.
