# Phase 5 · Advanced voice · Design and owner decisions

**Status:** proposal, offline only. Written before the code. Nothing here opens a microphone, plays
sound, changes a switch or accepts Phase 5. The owner decided D1 to D5 on 2026-12-27 (section 8).
It builds on [ADR-0006](../adr/0006-local-first-hybrid-intelligence-and-conversation.md),
[ADR-0007](../adr/0007-windows-interactive-execution-and-local-voice.md) and the voice service of Phase 2.

## 1. Components

| Component (`voice/advanced/`) | Runs in | Job |
| --- | --- | --- |
| `detect.py` speech start and end | desktop agent | Pure code on 20 ms frames, 16 kHz mono. Uses the existing `SilenceGate` as its lowest limit. |
| `collect.py` utterance collector and hands-free capture | desktop agent | Implements the existing `Capture` interface on an injected `AudioStream`. The only place that holds audio. |
| `wake.py` wake-word interface | desktop agent | Interface only. No engine. Asking for it gives "unavailable". |
| `machine.py` states, events, time limits | core | Pure table. No clock, no tasks, no audio. |
| `conversation.py` runs one conversation | core | Owns the tasks, the time limits and every stop. Receives text and small events, never audio. |
| `reply.py` reply splitter | core | Streamed reply text to short sentences for the existing `Playback`. |
| `devices.py` microphone state | core | Remembers a problem with the one enrolled microphone. Opens nothing. |
| `leases.py` link to the existing `Voice` | core | Every recording and every sentence is one normal `Voice` lease. |

`Voice` stays the only voice service: one audio session, lease, heartbeat, stop generation and
transcript confirmation are its rules and are used, not repeated. The new code adds no thread, no
library, no setting and no route.

## 2. Events between agent and core

| Direction | Event | Content |
| --- | --- | --- |
| agent → core | `open`, `closed`, `started`, `dropped`, `ended`, `full`, `silence`, `empty` | One word. Microphone opened · closed · speech began · it was only noise · pause found · cut at the time limit · nobody spoke in this window · no words recognised. |
| agent → core | transcript | Existing `voice_transcript_ready`, at most 4,000 characters. |
| agent → core | device problem | One word: `removed`, `changed`, `busy`, `stalled`, `muted`, `unavailable`. Never a device ID. |
| core → agent | start, finish, cancel, speak | Existing messages. |

Today's messages cannot carry the first and third row. Today's agent also treats a recording that
ended by itself, and a window without speech, as `adapter_error` and deletes the audio. So the
hands-free recording does not work with the current agent handler until that is changed. The exact
change is in the [report](P5_OFFLINE_IMPLEMENTATION.md).

## 3. States

| State | Microphone | Time limit | When the limit is reached |
| --- | --- | --- | --- |
| off | closed | none, nothing runs | – |
| listening | open, or in the gap closed and shown as "not listening" | 60 s without speech (adjustable down) | off |
| hearing speech | open | 30 s, the life of a lease. The recording ends itself at 28 s at the latest. | failed |
| recognising | closed | 25 s, as today | failed |
| waiting for confirmation | closed | 120 s, as today | off, text deleted |
| waiting for the reply | closed | 180 s | failed |
| speaking | closed | 300 s | failed, playback stopped |
| interrupted | closed | 3 s for playback to stop | failed |
| paused | closed | 300 s | off |
| failed | closed | 60 s | off |

The whole conversation also ends after 10 minutes (adjustable down only). This limit is not
extended by speaking.

- An event that the table does not list is refused and changes nothing.
- Every started job carries a run number. A stop raises the number, so a late result is ignored.
- **Stops:** Emergency Stop, end of the sign-in, changed chat, locked screen. Each is allowed in
  every state and from any thread, goes straight to off, deletes text and waiting sentences, and
  cancels the running lease. Only a new start by the owner begins again.
- **Live check:** the core also asks "still signed in, same chat, unlocked, not stopped?" before
  each recording and sentence, and four times a second. A missed event therefore also ends it.

## 4. Limits

| Item | Limit |
| --- | --- |
| Audio in memory | 960,000 bytes, the existing `MAX_PCM`, including 300 ms before speech starts |
| One lease | 30 s in total: start of the agent, waiting and speech. It is never extended. |
| Waiting for speech, per lease | 20 s |
| End of a recording | 2 s before the lease ends. The core measures this, because only it knows when the lease began. What was captured is recognised, and the owner reads that it was cut. |
| Longest speech | 28 s less the start of the agent and the wait. Examples with 1.1 s for the agent: speech from second 0 gives 26.9 s, from 10 gives 16.9 s, from 19 gives 7.9 s. |
| Spoken piece | 300 characters. The existing 1,600 is a text limit; at about 15 characters a second it would need over 100 s, and playback stops at 28 s. |
| Waiting sentences | 64. The rest stays on the screen and is marked as not spoken. |
| Empty recognitions in a row | 3, then paused |

## 5. Failure behaviour

| Failure | Result |
| --- | --- |
| Part missing or switched off | "unavailable". No replacement and no mock. |
| Nobody spoke in one window | listening again, until 60 s without speech are over. Then off. Never "failed". |
| Speech, but no words were found | listening again if continuous (paused after 3 in a row), otherwise off. Never "failed". |
| Microphone removed, changed, busy, without data for 2 s, or exactly zero for a whole window with at least 1 s of data (muted or broken) | failed, with the device problem. Never "silence". Text and speech dropped. No switch to another microphone. The owner must press start. |
| Recognition slow or broken | failed. Audio deleted. |
| Playback does not confirm its stop | failed. A new start is refused until it has ended. |
| Cleanup not confirmed (`VoiceQuarantine`) | failed. No new start until the program restarts. |
| Live check fails (section 3) | off, with the reason "no longer allowed" |
| Agent or core ends | the lease dies, as today |

## 6. Trust

A transcript is ordinary, untrusted user text. The conversation has no function to start a task,
approve, accept a cost, send a message or reset Emergency Stop. It ignores the content of the text.
The owner confirms in the existing chat route, which then reports the message ID.

## 7. Limits in today's code

1. **One audio session.** `Voice` and the agent refuse a second one. Interrupting *by voice* needs
   listening while speaking, so it cannot work before that rule and ADR-0007 change.
2. **Each lease starts a new agent process.** One start was measured at about 1.1 s. Between two
   listening windows, and between two sentences, there is a gap. **Words spoken in the gap are
   lost.** The screen says "not listening" during it. True continuous listening needs one long-lived agent session.
3. **Reading the text back before sending** would need playback while a transcript is waiting.
   `Voice` refuses that. Not needed after decision D2-A.
4. **Recognition starts after the sentence ends.** Expect about 4 s (`tiny.en`) or 7 s (`base.en`)
   plus the pause of 0.8 s before text appears. No live words.
5. **The browser must stay open.** A lease ends 5 s after the browser stops asking. This is kept.
6. **Reading the microphone.** Windows keeps only 100 ms of sound and wakes a waiting program about
   every 16 ms. The new recorder therefore takes everything that is waiting before each pause. The
   existing push-to-talk recorder takes one packet for each pause and may lose sound (see the report).
7. **What is read aloud.** The reply splitter removes code, links and usual addresses. In rare, badly
   formed Markdown it can still read out code or an address, or leave text out. It only reads aloud.
   It never opens or runs anything. The full reply stays on the screen.

## 8. Owner decisions

**Approved by the owner on 2026-12-27: D1-A, D2-A, D3-A, D4-A and D5-A.**

| Decision | Approved | Effect on the code |
| --- | --- | --- |
| D1-A | Interrupt by key or button | Built. The switch for it is off by default. No interruption by voice. |
| D2-A | Always confirm | The code has no way to send by itself. |
| D3-A | No wake word | Only the interface exists. Asking for it gives "unavailable". |
| D4-A | Keep `tiny.en` and the Windows voices | No change |
| D5-A | Off after 60 s without speech and 10 min in total | Both are the highest values the code accepts. |

Approval of these choices does not switch anything on. The options that were not chosen stay below
as a record. They are not built. [Where they would connect](P5_LATER_CONNECTIONS.md) is a separate page.

### D1 · Interrupting a spoken reply

| Option | Risk | Cost |
| --- | --- | --- |
| **A. Key or button (approved)** | Low. The microphone stays closed until speech has stopped. | None. Fits today's rules. |
| B. Voice, headphones only | Medium. Windows cannot prove that you wear them. Unplugging sends sound to the loudspeakers. | Change of the one-session rule, output-device check, new tests |
| C. Voice with echo cancellation | High. The assistant can still hear itself. Quality depends on the driver. | Largest. Windows offers it only on some devices. New capture code and measurement on your laptop. |

### D2 · Hands-free sending

| Option | Risk | Cost |
| --- | --- | --- |
| **A. Always confirm (approved)** | Low. Wrong recognition is seen first. | None |
| B. Read back, 5 s countdown, cancel | Medium. An unnoticed error is sent. | Change of point 7.3 |
| C. Send directly, local models only | High. Every error and every voice in the room is sent. About one word in six was wrong for `tiny.en` in the report. | Small |

In B and C a paid message always waits for your confirmation. An unknown price counts as paid.

### D3 · Wake word

| Option | Licence and size | Risk |
| --- | --- | --- |
| **A. None (approved)** | – | None. The microphone is closed unless you press start. |
| B. openWakeWord | Code Apache-2.0. Ready-made models CC BY-NC-SA 4.0, non-commercial. Needs an ONNX or TFLite runtime. Exact size to be measured. | A microphone that is always open. |
| C. sherpa-onnx keyword spotting | About 3.3 million parameters, English model exists, own phrases without training. Licence, size and Windows build must be checked before a choice. | As B |
| D. Porcupine | Commercial. Needs an access key and contacts its server. Users report that the free tier ended on 30 June 2026; its price page still lists one. | As B, and it breaks the local-only rule. **Not suitable.** |

I found no comparable independent false-activation numbers. Proposed limit for a later test: at most
1 false activation in 8 hours of normal room sound and at least 9 of 10 real calls heard.

### D4 · Recogniser and voices

| Option | What it needs | Risk and cost |
| --- | --- | --- |
| **A. Keep `tiny.en` and the Windows voices (approved)** | Nothing | 4 s wait, 16.25 % word errors in the synthetic test |
| B. Keep `base.en` | Your decision on 791 MiB, above the 768 MiB limit | 7 s wait, 13.12 % |
| C. Whisper as a resident process | A long-lived isolated worker with stop and cleanup proof. Saves loading time only. | Memory is used all the time. Gain not measured. |
| D. Streaming recogniser | New engine and model, licence check, isolation, new WER test, partial-text messages | Largest change. Would allow live words. |
| E. Piper voices | The maintained version is GPL-3.0. Voice models have their own licences. New isolated worker. | Licence decision, download, listening test |

### D5 · Visible listening state and longest listening time

| Option | Risk | Cost |
| --- | --- | --- |
| **A. Off after 60 s without speech and after 10 min in total. Text and icon always visible while the microphone is open (approved)** | Low | None |
| B. 30 or 60 min | Medium. Other people are recorded without noticing. | None |
| C. No limit | High | – |

The page state must come from the agent's report, not from the button. A tray icon for a hidden
browser window would be a separate decision.

**Sources:** [openWakeWord models](https://huggingface.co/davidscripka/openwakeword) ·
[openWakeWord package](https://pypi.org/project/openwakeword) ·
[sherpa-onnx keyword spotting](https://k2-fsa.github.io/sherpa/onnx/kws/index.html) ·
[Picovoice prices](https://picovoice.ai/pricing) ·
[free-tier report](https://community.home-assistant.io/t/fyi-picovoice-confirmed-free-tier-accesskeys-will-stop-working-after-june-30-2026/1012744) ·
[Windows echo cancellation](https://learn.microsoft.com/windows/win32/api/audioclient/nn-audioclient-iacousticechocancellationcontrol) ·
[Piper](https://github.com/OHF-Voice/piper1-gpl/releases). Laptop numbers: [VOICE-02 report](../reports/VOICE_02_FINAL_REPORT.md)
and [laptop handoff](../phase-2/PERSONAL_LAPTOP_RUNTIME_ACCEPTANCE_HANDOFF.md).
