# Phase 5 · Track E · Offline voice building blocks

**Scope:** offline parts only, in `D:\AI-Assistant-E`, branch `feature/P5-offline`, base `3fb262d`.
Nothing is connected or switched on. No commit, no push. Phase 5 is not finished and not accepted.
Design and decisions: [P5_DESIGN.md](P5_DESIGN.md). Later parts: [P5_LATER_CONNECTIONS.md](P5_LATER_CONNECTIONS.md).

> **Synthetic sound proves the logic only.** It does not prove recognition quality, noise handling,
> wake-word quality or speed. No microphone, loudspeaker, `whisper-cli.exe`, Windows voice or AI
> model was used.

## 1. What exists

| Part | What it does |
| --- | --- |
| Speech detection | Finds start and end, follows the background noise, drops short bangs, learns a steady fan |
| Recording | One utterance in memory, at most 960,000 bytes. Deleted after use, cancel and error. |
| State machine | Ten states. Unlisted events are refused. Every state except "off" has a time limit. |
| Conversation | One round or continuous. Stops from any thread. Late results are ignored. |
| Reply splitter | Short plain sentences without code, links and control characters. Rare exceptions: section 4. |
| Interrupting | By key only (D1-A), switched off by default. "Stop speaking" always works. |
| Microphone state | Six problems. Never another microphone. Only the owner starts again. |
| Wake word | Interface only. Asking for it gives "unavailable". |
| Link to `Voice` | Each recording and each sentence is one ordinary lease of the existing service |
| Four Angular components | State, controls, text preview, device problem. Inputs and outputs only. |

**Your four points from 2026-12-27**

1. **Late speech.** The new test failed first in all five cases (speech from second 0, 10, 19, 19.95
   and 26.5). Cause: the start of the agent, about 1.1 s, also counts against the lease, and the
   agent cannot see that. Now the core ends the recording 2 s before the real end of the lease,
   recognises it and marks it as cut. The lease time is never changed. All five cases pass.
2. **Gap.** The screen says "Not listening yet. Please wait" until the agent reports an open
   microphone. The loss itself stays until there is a long-lived agent session.
3. **Silence and defects.** "Nobody spoke" and "no words found" lead to listening, paused or off. A
   device problem always leads to failed. A microphone that gives exact zeros for a whole window (at
   least 1 s of data) counts as muted or broken. That a quiet room never gives exact zeros is an
   assumption. Your laptop must confirm it (section 9).
4. **No extra interfaces.** I also removed what I had already written for automatic sending and for
   interrupting by voice, because D1-A and D2-A rule it out.

## 2. What was reused

`PCM`, `SilenceGate`, `Capture`, `Transcriber`, `Playback`, `transcript`, `speech_text` and the limits
in `contracts.py`; `AudioStream` from `capture.py`; `Voice` with its leases, heartbeat, stop generation,
gate and confirmation. There is no second voice service, thread, library, setting, route or table.

## 3. Tests

Run in `D:\AI-Assistant-E` on 2026-12-27, one test file at a time, on the final code.

| Command | Result |
| --- | --- |
| `.venv/Scripts/python.exe -m pytest -q tests/unit/test_voice_advanced_audio.py` | 55 passed |
| `... tests/unit/test_voice_advanced_reply.py` | 147 passed |
| `... tests/unit/test_voice_advanced_conversation.py` | 136 passed, three runs in a row |
| `... tests/integration/test_voice_advanced_leases.py` (real `Voice` service, made-up agent) | 28 passed |
| `ruff check` and `ruff format --check` on the new files | no findings |
| `mypy src/ai_assistant/voice/advanced` | no findings, 9 files |
| `ng test ai-assistant --watch=false --include=src/app/features/voice/voice.spec.ts` | 15 passed |
| `npm run typecheck` | exit code 0 |

Python total: 366 passed, 0 failed, 0 skipped. The full suite, browser tests and all real devices were
**not run**, as you asked. The environment came from the local cache only (`uv sync --frozen
--offline`, `npm ci --offline --ignore-scripts`). No dependency was added or changed.

A separate check, not part of the tests, split 15,869 random well-formed replies in five part sizes
each. No code was spoken, no text was lost, and the part size made no difference.

**What only synthetic sound has shown:** detection of start, end, pauses, bangs and a steady fan; the
limits of waiting and recording; the muted and stalled microphone; deletion of audio; one hour in six
conversations. All sounds are tones and random noise. The thresholds (noise level 120, pause 0.8 s,
start after 0.1 s) are starting values, not measured ones.

## 4. Review

A new reviewer without knowledge of my work read everything and then checked the fixes twice.

| Round | Critical | High | Medium | Low | State |
| --- | --- | --- | --- | --- | --- |
| 1, whole work | 0 | 3 | 5 | 11 | High and Medium fixed. One of them (today's agent handler) needs a change in an existing file, see section 6. |
| 2, the fixes | 0 | 0 | 4 | 5 | All 4 Medium fixed |
| 3, the last fixes | 0 | 0 | 0 | 6 | Left as they are, see below |

**The most important fixes**

- A very long reply was not spoken at all, and it could delay Emergency Stop by seconds. Sentences are
  now split outside the lock. In the last check a stop waited at most 4 ms.
- The recorder took one packet for each pause and lost sound in a simulation of Windows timing. Now it
  takes everything that is waiting: 0 packets lost in the same simulation.
- A device problem during recognition or speaking was lost. It now ends the conversation at once.
- A transcript could be lost when speech began exactly at the cut before the end of the lease.
- Code in some Markdown forms was spoken, and normal text in lists was left out.

Three threads stopped the conversation 11,298 times in 20 s: no deadlock and no job left over.

**Known small limits that stay**

- **In rare, badly formed Markdown, code can still be read aloud.** Of 6,000 random, mostly malformed
  texts, 211 spoke some code and 207 lost text without a note.
- A sentence with `<script>` or `<pre>` as an ordinary word silences the rest of the reply, with a note.
- `ASP.NET` and `Socket.io` are taken for addresses and left out. An address directly after `...` is spoken.
- An indented line directly after a normal paragraph is taken for code and left out.
- A single 16,000-character part full of backticks and brackets keeps the core busy for about 1.2 s.
  Emergency Stop does not wait for the lock, and normal text of this length needs 0.03 s.

## 5. Changed files

All files are new. No existing file was changed.

| Folder | Files |
| --- | --- |
| `src/ai_assistant/voice/advanced/` | `__init__.py`, `detect.py`, `collect.py`, `devices.py`, `wake.py`, `machine.py`, `conversation.py`, `reply.py`, `leases.py` |
| `frontend/src/app/features/voice/` | `voice.models.ts`, `voice-state.component.ts`, `voice-controls.component.ts`, `transcript-preview.component.ts`, `device-problem.component.ts`, `voice.spec.ts` |
| `tests/unit/` | `voice_advanced_support.py`, `test_voice_advanced_audio.py`, `test_voice_advanced_reply.py`, `test_voice_advanced_conversation.py` |
| `tests/integration/` | `test_voice_advanced_leases.py` |
| `docs/phase-5/` | `P5_DESIGN.md`, `P5_LATER_CONNECTIONS.md`, `P5_OFFLINE_IMPLEMENTATION.md` |

## 6. Exact later changes in other files

None of these is made. Do them only after Phase 4 is final and with your approval.

| File | Change |
| --- | --- |
| `desktop/protocol.py` | New payload `VoiceActivePayload` with `lease_id` and `events`, a list of at most 16 words from `open, closed, started, dropped, ended, full, silence, empty`. Use it for `voice_capture_active`. Add `removed, changed, busy, stalled, muted` to `VoiceFailedCode`. |
| `voice/bridge.py`, agent side | `poll_capture` returns the collected events. A capture task that ended by itself after `ended` or `full` is "active", not `adapter_error`; today its audio is deleted. A window with only `silence` ends as its own result, also not `adapter_error`. **Without this change the hands-free recording does not work.** `_failure_code` maps `DeviceLost.problem` directly. |
| `voice/bridge.py`, core side | `capture_and_transcribe` takes an optional `heard` callback and calls it for each event. `voice_failed` with a device word is passed to it too. Today the reason is lost. The API creates `LeasedVoice` as the `Ears` of `Conversation`, which registers `device_lost` through `watch`. |
| `voice/service.py` | None needed for the rules. Recommended: a window without speech should not write the audit event `voice_adapter_failed`. Today every silent window would write one. Optional: a field `failure` on `Lease`, so that ordinary voice can also show the reason. |
| `voice/enrollment.py` | In `agent_audio`: `HandsFreeCapture(lambda: _Stream(enrollment.microphone), recheck, events.append, SpeechDetector())` and `ReportingTranscriber(Whisper(...), events.append)`, only for a hands-free start. |
| `voice/capture.py` | A public name for `_Stream`. `_check` raises `DeviceLost`: `0x88890004` removed, `0x8889000A` busy, `0x80070490` removed, others unavailable. |
| `api/app.py` | One `Conversation` for each signed-in browser. Routes: start, finish, pause, resume, interrupt, stop speaking, discard, turn off, view. Each start needs `gesture: true`. `live` checks sign-in, active chat, stop state and `native_ready`. Call `end("emergency_stop")` in the stop route, `end("chat_changed")` on a chat change, `end("session_ended")` at sign-out and `close()` at shutdown. After `active.confirm(...)` in `message`, call `confirmed(turn.turn_id)`. In `delta`, call `reply_text`; at the end of the turn, call `reply_done`. |
| `api/schemas.py` | `AdvancedVoiceView` with the fields of `View`, plus `lease_id` for the sign of life and the confirmation |
| `api/app.py`, **existing weakness** | In `message`: refuse a request with `X-Voice-Lease` unless `body.mode == "conversation"`. See section 7. **Done on `feature/P5-voice`** ([P5_VOICE_COMMANDS.md, section 5](P5_VOICE_COMMANDS.md#5-the-task-problem)). |
| `core/state/conversation.store.ts` | In `sendMessage`: if `voiceLeaseId` is set, use `mode = 'conversation'` and `offlineTask = false`. Poll the view and draw the four components from it. |
| `features/chat/chat.component.html` | Place the four components in the voice bar |
| `config.py` | `ENABLE_ADVANCED_VOICE=false`, allowed only together with `ALLOW_LOCAL_VOICE` |
| `docs/08_ROADMAP_AND_GATES.md`, ADR-0007 | Record D1 to D5 and the hands-free start as an accepted exception to push-to-talk |

## 7. Found in existing code

- **A spoken `/task` can become a task today.** `app.py` and `services.py` treat text that starts with
  `/task ` as a task unless the mode is `conversation`, also when it comes from a voice transcript that
  you confirmed. Voice is switched off, so nothing is exposed now. Fix it before voice is enabled.
- **The existing push-to-talk recorder may lose sound.** `WasapiCapture` in `capture.py` reads one
  packet and then sleeps 10 ms. Windows usually wakes a program only every 15.6 ms and keeps 100 ms
  of sound. In a simulation by the reviewer, 257 of 725 packets were lost. This is not measured on a
  real microphone. If it is true, it also affects VOICE-02. Fix: read until nothing is waiting
  before each sleep, as `collect.py` does.
- **Long replies cannot be spoken in full.** Playback stops at 28 s, but up to 1,600 characters are
  passed on. At about 15 characters a second this needs over 100 s. This is calculated, not measured.
- **The model you approved is above the proposed error limit.** `tiny.en` had 16.25 % word errors with
  synthetic speech. The proposed VOICE-02 limit in a quiet room is 15 %. Measure it with your voice,
  then keep the limit or change it knowingly.

## 8. Open VOICE-02 points

| No. | Point | Today |
| --- | --- | --- |
| 1 | `-of` error in `whisper.py` | **Fixed in the code** (`-of unused`). A later handoff records synthetic speech through the real program. A run through the complete `Whisper` and `AgentAudioBridge` path is not recorded. |
| 2 | Pipe start-up time | **Fixed in the code** (8 s to connect, 10 s in total). A live agent start passed in 1.078 s. Not shown with a real recording. |
| 3 | No network for `whisper-cli.exe` | **Open.** The restricted process is used only when no DLL is enrolled. With DLLs, a process without network blocking is used. No measurement of zero packets. |
| 4 | Test with a person and real devices | **Open.** Nothing done. |
| 5 | Private enrollment, choice of model | **Open.** D4-A chooses `tiny.en`. The enrollment does not exist, and the 15 % limit is not met yet. |

VOICE-02 stays **BLOCKED**.

## 9. Plan for the real microphone test

Only on your laptop, only after your separate approval, after points 1 to 3 and 5 are closed. Count
results only. Store no audio and no transcripts. Fix the limits before the test.

| Test | How | Pass limit (proposed) |
| --- | --- | --- |
| Quiet room, muted key, unplugging | 5 minutes of quiet. Then mute and unplug, 5 times each. | Quiet is never "muted". Mute and unplugging are always a device problem. |
| Lost sound | Compare received frames with the clock, 5 minutes, both recorders | At most 0.1 % missing |
| Speech start and end | 40 sentences, half of them quiet, in a quiet room | At least 38 found, no first word missing, at most 2 split |
| Room noise | Fan, typing, door, music, 10 minutes each without speech | At most 1 false recording in each 10 minutes |
| Cut before the end of the lease | Start to speak at second 0, 10 and 19, 5 times each | 15 of 15 recognised and marked as cut, microphone closed at least 1 s before the lease ends |
| Gap | Measure the time from "closed" to "open", 20 times | Report it. If the 95 % value is above 2 s, build the long-lived session first. |
| Accuracy (`tiny.en`) | The 20 sentences of VOICE-02 | At most 15 % word errors in quiet, 25 % with noise |
| Time from the end of speech to text | 20 sentences of about 10 s | 95 % within 9 s, including the 0.8 s pause |
| Stop | Emergency Stop, sign-out, chat change, Win+L, in listening, recognising and speaking, 5 times each | Microphone closed and silence within 0.5 s for 95 %, never above 2 s. No text later. |
| Interrupt by key | 20 replies over loudspeakers | Speech stops within 0.5 s. The assistant's voice is in none of the next recordings. |
| Memory and files | 10 minutes of conversation | No audio file. Agent memory grows by less than 10 MB. |
| Network | During all tests | No packet from the speech programs |

One missed limit keeps advanced voice switched off.

## 10. Security

- No route, setting, permission, database table or network access was added. Everything is off by default.
- Audio exists only in the desktop agent's part, in memory, and is deleted after every end. It is in no
  log, event or test output.
- A transcript cannot start a task, approve, accept a cost, send itself or reset Emergency Stop. The
  conversation has no function for any of these.
- Emergency Stop, sign-out, a changed chat and a locked screen end every state from any thread. Only
  you can start again.
- The `/task` weakness in section 7 is in existing code. Fix it before voice is enabled.

## 11. Result

**PHASE 5 OFFLINE BLOCKS READY TO JOIN**

**Reasons:** all planned parts exist, all own tests pass, no Critical, High or Medium finding is open in
the new code, and no existing file was changed.

**This does not mean that voice works or may be switched on.** Before joining, Phase 4 must be final and
you must approve the changes in section 6. Hands-free recording does not work with today's agent until
the change in `voice/bridge.py` is made. Before switching on, VOICE-02 must be passed, including the real
microphone test in section 9.

**Next step:** none now. Phase 5 stays paused in `feature/P5-offline`, uncommitted, until Phase 4 is final.
