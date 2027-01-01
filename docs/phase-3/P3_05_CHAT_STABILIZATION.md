# P3-05 chat submission stabilization

The starting branch was feature/P2 with existing staged UI work and an unstaged
design-system edit. That work and the Git index were preserved.

## Root cause and correction

The production Angular browser fixture reproduced the reported failure with fake
DeepSeek HTTP. Auto and Action reached a transient chat preview with canSend false.
Conversation disabled Send. The selected profile was valid, the provider was
available, and neither Emergency Stop nor an active turn blocked admission.
The failing condition was the unchecked cloud-consent signal. Typing and changing
modes reset it. Auto/Action's readiness predicate ignored it until after preview.
There was no shared review transaction. The displayed cost was the global
250000 micro-USD ceiling.

ConversationStore now owns chat admission, exact-context review, confirmation,
consent issuance and idempotent dispatch. All three modes use it for ordinary
chat. Auto/Action reuse the existing deterministic coordinator classification.
Chat-only previews were already transient on the backend and are not stored or
displayed as action workflows. A chat handoff sends in conversation mode.
Changed action previews are cancelled only when created by that submission.

Review & Send is available before authorization. Its existing Studio modal shows
the provider, model, selected messages, history inclusion and the tariff-derived
maximum reservation. The read-only /consent/review endpoint issues no grant.
Confirmation requests the existing single-use consent and sends once. The review
digest is checked by the server. Content, model, mode, conversation, revision,
history and stop changes invalidate the in-flight review. Cancel preserves input.
Unavailable selections stay blocked instead of selecting a substitute.

Live profile discovery now exposes the applicable tariff bound instead of the
generic cap. The verified DeepSeek bound is 1229 micro-USD ($0.001229), not $0.25.
This is a conservative reservation, not an estimate of the final charge.
Workflow cards label their separate workflow budget ceiling. Budget policy
remains $27 operational with a $3 protected reserve.

## Verification

Production Angular, real headless Chromium, FastAPI authentication and disposable
SQLite databases were exercised using injected synthetic HTTP transports.
Uninjected provider HTTP is explicitly rejected in the fixture.

Cloud, Hybrid and Mock each passed Auto hello, Conversation hello, Action hello
and an explicitly reviewed health action. DeepSeek, OpenAI and Gemini selection,
follow-up history and message-only context, rejected consent, repeated Send,
Emergency Stop and actual session expiry were checked. Cloud cancellation followed
by another successful request passed. Every confirmed cloud send produced exactly
one request. Mock, rejected consent and health actions produced zero cloud calls.

The backend tests verify that review alone cannot authorize dispatch, edited
content/model/history invalidate a digest, and replay cannot send twice.
Frontend tests cover stale revision and mode changes, duplicate submit, cancellation,
unavailable selection, missing selection, input limits, budget and authentication.
The production bundle was rebuilt after corrections. No new dependencies,
paid requests, credentials, owner database migrations or privileged commissioning
were needed. The fixture uses launcher-equivalent configuration flags rather than
starting the owner's Cloud or Hybrid launcher.

## Focused commands

~~~powershell
cd frontend
npm run typecheck
npm test -- --include=src/app/core/state/conversation.store.spec.ts --include=src/app/shared/components/workflow.component.spec.ts
npm run build
cd ..
$env:P104_RUN_BROWSER_FIXTURE='1'
..venvScriptspython.exe -m pytest -qs tests/integration/test_chat_admission_browser.py --tb=short
..venvScriptspython.exe -m pytest -q tests/integration/test_chat_admission.py tests/integration/test_hybrid_coordination.py tests/integration/test_deepseek_provider.py tests/integration/test_angular_integration.py --tb=short
..venvScriptspython.exe -m mypy
git diff --check
~~~

## Final results

| Check | Result |
| --- | --- |
| Chromium production UI matrix, Cloud / Hybrid / Mock | 3 passed in 162.26 seconds |
| Focused Angular store and workflow tests | 14 passed |
| Focused API, hybrid, DeepSeek and Angular integration tests | 104 passed |
| Additional consent / live-chat regression selection | 59 passed |
| Angular typecheck and production build | Passed |
| Ruff | Passed |
| mypy | No issues in 123 source files |
| Git whitespace checks | Passed |

The final browser matrix also verified unavailable-provider rejection with zero
requests and visible mobile/tablet confirmation controls. Production helpers were
retained. The full repository suite was not repeated.

## Files changed in this task

~~~text
frontend/src/app/core/api/api.models.ts
frontend/src/app/core/state/conversation.store.ts
frontend/src/app/core/state/conversation.store.spec.ts
frontend/src/app/features/chat/chat.component.ts
frontend/src/app/shared/components/ui-confirm-dialog.component.ts
frontend/src/app/shared/components/workflow.component.ts
frontend/src/app/shared/components/workflow.component.spec.ts
src/ai_assistant/api/app.py
src/ai_assistant/api/schemas.py
src/ai_assistant/api/services.py
tests/integration/test_chat_admission.py
tests/integration/test_chat_admission_browser.py
docs/phase-3/P3_05_CHAT_STABILIZATION.md
~~~

The chat stabilization acceptance verdict is PASS for the synthetic provider
transport boundary. Real provider billing and credentials were not exercised.
Use the existing application launcher normally for manual owner acceptance.
No staging, commit or push was performed.
