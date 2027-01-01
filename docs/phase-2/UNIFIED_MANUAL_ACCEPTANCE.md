# Unified manual acceptance on feature/P2

Baseline b5a4a1b with the existing index preserved. All inputs were synthetic.
Private traces stay in ignored vendor files. No model, executable, authorization
policy, voice or desktop files were changed for this investigation.

## Findings

The five prompts in tests/integration/smoke_direct_conversations.py were sent to
the paired Unified app. The pre-fix trace contained distinct turn IDs and the
correct final user text on each DW1B request. The system message came first,
then alternating user and assistant roles. The third question produced the
same Google attribution as the first. The fourth turn repeated the earlier
access disclaimer. The fifth answered the atom question correctly. The full
reported loop did not reproduce. The model echoed its own earlier answers.
No stale request ID or incorrect last message appeared in the traced requests.

The worker uses the GGUF template through llama_chat_apply_template. The pinned
ChatML implementation surrounds each role and content with im_start and im_end
and appends an assistant prefix. Qwen3 uses the no-thinking flag with an empty
thinking prefix when the template supports it. Observed flags were 7 for Qwen3
and 6 for Qwen2.5, including the repetition penalty and stop at token limit.
The worker tokenizes the formatted prompt with special tokens enabled, reserving
256 of 2048 tokens for output. Input overflow returns code 4. The installed
binary does not export rendered prompts or token IDs. This rendering and
tokenization inspection was source-level. Wire roles, flags and text were
observed directly. No context overflow was observed in the five-turn case.

Ordinary Stop left a complete user message and an interrupted assistant message.
The former selector filtered individual messages and kept the unmatched user.
The gateway then rejected consecutive user roles before worker launch. The next
real request returned local_error. Direct selection now retains at most 15 intact
same-turn pairs under the byte budget. Explicit English separate-chat references
are isolated from ordinary context, including their replies. This is a language
heuristic, not a retrieval capability. The model receives no other conversation.
Cloud consent history selection is unchanged.

A second failure occurred during a long photosynthesis response. The subscriber
fell behind the 64-event replay window, reported unavailable and could submit
against an active turn. Direct mode now retains a full generation with lifecycle
events. The composer waits for durable stop completion. A response completed
before Stop is reported as completed. Interrupted output is labeled and excluded
from future requests. No emergency latch reset was added.

## Real acceptance

The paired Chromium test used a new isolated browser profile and a temporary
durable offline database. It clicked Stop after three rendered updates, checked
the interrupted label and worker PID exit, sent atom and RAM questions on the
same model, switched for photosynthesis, restarted and compared the transcript.
Both starting models passed in 232.12 seconds. The earlier late-click trial
observed a completed response and was excluded from the pass count.

Both models recalled the opening atom question and Silver Falcon, answered the
RAM and SSD comparison and changed subjects to photosynthesis and sky color.
Qwen2.5 explained Rayleigh scattering. Qwen3 gave a misleading nitrogen-based
explanation. Qwen2.5 also invented a movie association when acknowledging the
codename. In the final five-turn replay Qwen3 repeated its Google attribution
on the vague clarification. Qwen2.5 asked for clarification. Both answered the
new atom question. Both invented details about GPT Astra. Prefer Qwen2.5 1.5B
for supervised local evaluation only. General factual acceptance remains open.

## Reproduction

Run from the checkout with the existing virtual environment and installed models.
The browser test requires a disposable Chromium profile and Windows LPAC access.

~~~powershell
$env:P104_RUN_BROWSER_FIXTURE='1'
.\.venv\Scripts\python.exe -m pytest -qs tests/integration/smoke_direct_browser.py
.\.venv\Scripts\python.exe -m pytest -qs tests/integration/smoke_direct_conversations.py
~~~

The conversation smoke test checks wire and terminal invariants. Review its
synthetic answers separately for meaning. The final two five-turn replays
passed the structural checks in 158.65 seconds. The basic conversation runs
were also inspected before the final separate-chat pair exclusion. No such
pair occurs in the basic sequence. The targeted default regression run passed
112 tests and skipped 15 opt-in tests. Nine JavaScript tests passed. Ruff and
mypy passed. Fake provider settings verified local-only selection with cloud
disabled and both OpenAI and Gemini alongside Direct when enabled. Missing or
invalid credentials with cloud enabled fail closed. Use -Offline without a
cloud configuration file.
