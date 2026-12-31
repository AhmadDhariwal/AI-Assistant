# Phase 5 · Where later parts would connect

A description only. No interface, setting or placeholder exists for these parts, except the
wake-word interface that was already planned. Each one needs its own owner decision, a licence and
security review, and a passed VOICE-02 first.

| Later part | Where it would connect | What must change first | What must stay |
| --- | --- | --- | --- |
| **Long-lived agent session** (closes the gap between recordings) | `desktop/supervisor.py` `open_session` and `voice/bridge.py`: one signed-in agent process for the whole conversation instead of one per lease. `LeasedVoice` would keep one lease per recording inside it. | A new session limit (today 60 s), a sign of life in both directions, proof that Emergency Stop ends the process, an ADR | One lease per recording, at most 10 minutes, all stops |
| **Streaming recognition** | Agent side, in place of the `Transcriber` call after `HandsFreeCapture`. It would read frames during the recording. | A second kind of `Transcriber`, a message for preliminary text, a new engine with isolation and its own accuracy test | Only the final text is a transcript. The owner confirms it. |
| **Neural voices** | Agent side, behind the existing `Playback` interface beside `voice/sapi.py`. `ReplySplitter` already gives it short plain sentences. | A new isolated speech program, enrollment with fixed file digests, licence decision (Piper: GPL-3.0) | Plain text only, 28 s limit, stop within the time limit |
| **Echo cancellation and interrupting by voice** | Agent side, between `AudioStream.read` and `SpeechDetector.feed`. It also needs the sound that is being played. | The rule of one audio session in `Voice` and in the agent, ADR-0007, a new row in the state table for listening while speaking, a loudspeaker test | The assistant's own voice must never become a transcript |
| **Other languages** | `voice/whisper.py`: the fixed `-l en` and the list of allowed models. `voice/enrollment.py`: the model names. `reply.py`: sentence ends without a following space. | A multilingual model with its own enrollment and accuracy limit, a matching Windows voice | One fixed language per enrollment. No automatic download. |
| **Permanent recognition worker** | `voice/jobs.py`: a new `SpeechRunner` that keeps the model loaded. `Whisper` would not change much. | Proof of memory limit, cleanup and stop while idle, a measured gain | No network, no files, audio deleted after each recognition |
| **Wake word** | `voice/advanced/wake.py` exists. `HandsFreeCapture` would ask it before the detector. | A new decision instead of D3-A, an engine with a suitable licence, a false-activation test, a long-lived agent session | Off by default. Words before it are never kept. |

**Order that makes sense:** VOICE-02 with the real microphone, then the long-lived session, then
measurements. Only these show whether faster recognition or better voices are worth their cost.
