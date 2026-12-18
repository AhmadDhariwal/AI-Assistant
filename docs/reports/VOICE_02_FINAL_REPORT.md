# VOICE-02 Final Qualification Report (`whisper.cpp v1.8.4`, WASAPI & SAPI)

**Date:** 2026-12-15  
**Host:** Owner personal Windows 11 laptop (`D:\AI-Assistant`, branch `feature/P2`)  
**Overall `VOICE-02` Verdict:** **`BLOCKED`** *(with adapter defect **`FAIL`** in unmodified `Whisper.transcribe()` — **`ALLOW_LOCAL_VOICE` MUST REMAIN `false`.**)*

---

## 1. Provisioned `whisper.cpp v1.8.4` Artifact & SHA-256 Manifest

All binaries and English-only models are provisioned outside Git in `D:\AI-Assistant\vendor\whisper-cpp-v1.8.4\` (`.gitignore` excludes `vendor/`). Staged archive: `whisper-bin-x64.zip` (`4,078,768` bytes, upstream GitHub SHA-256 `74f973345cb52ef5ba3ec9e7e7af8e48cc8c71722d1528603b80588a11f82e3e`, verified and deleted after extraction).

| File | Bytes | Verified SHA-256 (Lowercase) | Origin / Verification |
| --- | ---: | --- | --- |
| `whisper-cli.exe` | `485,888` | `d4c598cf97de103f888d1a53b8abddc85bf27ab752f785ca69318cedc8a2cf64` | Official `ggml-org/whisper.cpp` `v1.8.4` (`NotSigned`) |
| `whisper.dll` | `483,840` | `ce1958796ebd9d03aafc56cdc2f04c21f214a9c7623889a0a23bc6c162976e87` | Official `ggml-org/whisper.cpp` `v1.8.4` (`NotSigned`) |
| `ggml.dll` | `67,072` | `9f2b124cbe1d002dc25de9a5ff9813c4fec7ef9f3bb9f41035fc6b46fb77bfa0` | Official `ggml-org/whisper.cpp` `v1.8.4` (`NotSigned`) |
| `ggml-base.dll` | `549,376` | `138a2b1a03b7dd757d764f60b39a8b32a08137e21fce4d3d78fbac6c5e716f9d` | Official `ggml-org/whisper.cpp` `v1.8.4` (`NotSigned`) |
| `ggml-cpu.dll` | `774,144` | `9a74d977527dbac38d96900fd7ce422aebbf96001aff5be6a05d7c547dcb9bcb` | Official `ggml-org/whisper.cpp` `v1.8.4` (`NotSigned`) |
| `SDL2.dll` | `2,500,096` | `de23db1694a3c7a4a735e7ecd3d214b2023cc2267922c6c35d30c7fc7370d677` | Official `ggml-org/whisper.cpp` `v1.8.4` (`NotSigned`) |
| `ggml-tiny.en.bin` | `77,704,715` | `921e4cf8686fdd993dcd081a5da5b6c365bfde1162e72b08d75ac75289920b1f` | HuggingFace `ggerganov/whisper.cpp` LFS SHA-256 match |
| `ggml-base.en.bin` | `147,964,211` | `a03779c86df3323075f5e796cb2ce5029f00ec8869eee3fdfb897afe36c6d002` | HuggingFace `ggerganov/whisper.cpp` LFS SHA-256 match |

- **Tamper Checks (`WhisperArtifacts.validate()`):** Passed positive checks for both models; wrong executable or model digests failed closed (`VoiceError: Speech artifact digest mismatch.`).

---

## 2. Windows Audio & SAPI Availability (Device IDs Sanitized)

- **WASAPI eCapture (`1` active endpoint):** `Microphone Array (Intel® Smart Sound Technology (Intel® SST))`. Non-destructive `_Stream` init+close (`16 kHz` mono 16-bit shared mode) passed on a dedicated COM MTA thread; speaker endpoint rejected (`VoiceError: The enrolled endpoint is not a microphone.`).
- **WASAPI eRender (`1` active endpoint):** `Speakers (Realtek(R) Audio)`.
- **Local SAPI Voices (`2` enabled, `en-US`):** `Microsoft David Desktop - English (United States)` and `Microsoft Zira Desktop - English (United States)` — both passed `ai_assistant.voice.sapi._token_id(..., 'Voices')`.
- **Local SAPI Output (`1`):** `Speakers (Realtek(R) Audio)` — passed `_token_id(..., 'AudioOutput')`.
- *(Exact endpoint GUIDs and HKLM registry token strings are intentionally omitted from Git-tracked reports.)*

---

## 3. Critical Adapter Defect Discovered in `src/ai_assistant/voice/whisper.py`

- **Unmodified `Whisper.transcribe()` (`whisper.py:65`) `FAIL`:** Invoking `whisper-cli.exe v1.8.4` with `("-m", str(model), "-f", "-", "-l", "en", "-t", "2", "-ng", "-nt", "-np")` on real SAPI speech PCM (`RMS 2974`) causes `whisper-cli.exe` to emit `warning: '--output-file -' used without any other '--output-*'` and print **`b''` (empty stdout)**, raising `VoiceError("No speech recognized.")` on both `ggml-tiny.en.bin` and `ggml-base.en.bin`.
- **Diagnostic Verification:** Adding `"-of", "unused"` (without `-otxt`/`-oj`) restores stdout transcript output with **`0` disk files created**. Source was left untouched per scope rules; `whisper.py` must be fixed and re-tested before local STT can work.

---

## 4. Synthetic SAPI -> Whisper Diagnostic Matrix (`-of unused` Workaround)

20 representative English utterances (`160` reference words, synthesized in memory via `SAPI.SpMemoryStream` `SAFT16kHz16BitMono`), plus `5s`/`10s`/`30s` clips (`3` reps each) and `5x` mid-run `WindowsJob` cancellations, executed sequentially with `ollama ps` empty:

| Metric (`VOICE_02_ACCEPTANCE.md` Provisional Target) | `ggml-tiny.en.bin` | `ggml-base.en.bin` | Assessment |
| --- | ---: | ---: | --- |
| **Unmodified `Whisper.transcribe()`** | `FAIL` (`VoiceError`) | `FAIL` (`VoiceError`) | **FAIL** |
| **Normalized WER** (`<= 15%` quiet) | **`16.25%`** (`26/160` edits; includes ITN e.g. `$30`, `1430`) | `13.12%` (`21/160` edits) | `tiny.en` >15% / `base.en` <=15% |
| **Empty utterances** (`0`) | `0` | `0` | PASS |
| **Cold start / Warm p50 / p95** | `3.64 s` / `3.531 s` / `5.453 s` | `6.86 s` / `6.875 s` / `8.204 s` | Measured |
| **5s / 10s / 30s clip p95** (`<= 8 s` @ 10s, `<= 20 s` @ 30s) | `3.875 s` / `3.828 s` / `4.157 s` | `7.297 s` / `7.047 s` / `7.797 s` | PASS |
| **Child peak Working Set / Private Bytes** (`<= 768 MiB`) | `193.75` / `682.62 MiB` (PASS) | `301.69` / **`790.97 MiB` (EXCEEDS)** | `tiny.en` PASS / **`base.en` >768 MiB** |
| **Host min free RAM** (`>= 2048 MiB`) | `3284.54 MiB` | `3257.40 MiB` | PASS |
| **5x `WindowsJob` cancel quiescence max** (`<= 2.0 s`) | `0.015 s` | `0.016 s` | PASS |
| **Temp files in `cwd` / `TEMP` / `vendor/`** (`0`) | `0` | `0` | PASS |

---

## 5. Remaining `BLOCKED` Prerequisites Before Enabling `ALLOW_LOCAL_VOICE`

1. Fix `src/ai_assistant/voice/whisper.py` (`-of` flag handling for `whisper.cpp v1.8.4`) and re-verify `Whisper.transcribe()` + `AgentAudioBridge`.
2. Fix `WindowsPipe.connect()` startup timeout (`src/ai_assistant/desktop/ipc.py:117,159`) so `AgentAudioBridge` over `DesktopSupervisor` succeeds live on this CPU.
3. Configure OS-level outbound network denial for `whisper-cli.exe` (`LOCAL-NET-01` equivalent) and verify zero outbound packets.
4. Execute owner-authorized **human/physical `VOICE-02` checks**: live microphone quiet + room-noise recordings, physical mic/speaker unplugging, interactive desktop lock (`Win+L`), browser disconnect mid-capture/playback, and human SAPI intelligibility scoring (`>= 18/20`).
5. Enroll private mic/speaker/SAPI/Whisper configuration and resolve `ggml-tiny.en.bin` WER vs `ggml-base.en.bin` `790.97 MiB` memory trade-off.
