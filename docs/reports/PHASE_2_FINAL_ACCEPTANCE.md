# AI-Assistant — Phase 2 Personal-Laptop Final Acceptance Report

**Date:** 2026-12-15  
**Target Host:** Owner personal Windows 11 laptop (`D:\AI-Assistant`, branch `feature/P2`)  
**Overall Phase 2 Verdict:** **`BLOCKED`** *(Offline architecture, Chromium E2E, COM MTA/SAPI, and read-only Indicator Fixture observation passed; two newly discovered real-hardware runtime defects (`FAIL`) and gated human/OS-egress/ADR-0007 decisions keep live desktop execution and local voice `BLOCKED` and disabled.)*

---

## 1. Phase 2 Gate Summary Matrix

| Area | Verdict | Observed Evidence |
| --- | --- | --- |
| **6. Windows Dependency Qualification (`comtypes 1.5.0`)** | **`PASS`** | Added `desktop-uia` and `voice-win` extras (`comtypes>=1.5.0,<1.6; sys_platform == 'win32'`) to `pyproject.toml`; `uv.lock` resolved (`93` packages). Verified Python `3.12.16` and Python `3.13.18` COM MTA worker init/uninit (`hr=0`), `comtypes.gen.UIAutomationClient`, `ComtypesControls.from_provisioned_mta()`, `SAPI.SpVoice`, and clean worker thread join. |
| **7. Authenticated Windows IPC** | **`FAIL`** *(Live)* / **`PASS`** *(Offline)* | Offline `test_desktop_ipc.py` and `test_p2_integration.py` passed (`580/580` strict pytest). Duplicate pipe server rejection (`FILE_FLAG_FIRST_PIPE_INSTANCE`), `WindowsIdentity.require_console()`, and `WindowsPipe.client()`/`validate_pair()` succeeded. **However, end-to-end live `DesktopSupervisor.probe()` / `WindowsAgentEndpoint.open()` FAILED with `TimeoutError`** because `WindowsPipe.connect()` (`src/ai_assistant/desktop/ipc.py:117,159`) hardcodes `IO_SECONDS = 2.0`, while `python -I -B -m ai_assistant.desktop` cold/warm import takes `2.76–3.82 s` on this CPU. |
| **8. Native Execution Interlock (ADR-0005 / ADR-0007)** | **`BLOCKED`** | `CrossProcessInterlock` non-blocking emergency stop & Job escalation verified offline (`test_p2_integration.py`, `test_desktop_execution.py`). Real `Invoke()` remains disabled (`native_mutation_enabled=False`, `ALLOW_DESKTOP_ACTIONS=false`) pending explicit owner selection of **Alternative A** vs **Alternative B** and real UIA stop-barrier proof. |
| **9. Isolated Indicator Fixture (`windows_indicator.py`)** | **`PASS`** *(Read-only)* / **`BLOCKED`** *(Set On)* | Live `WindowsJob` launch of `AIAssistant.P2.Indicator.v1` + `WindowsIndicatorReader` on MTA thread succeeded (`1101`/`50020` `Off`, `1102`/`50000` `Set On` `invoke=True`), read `"off"` via `SendMessageTimeoutW`, rejected a second live lookalike instance (`IPCError`), rejected stale HWND after `WindowsJob.cleanup()` (`0.0 s`, `active_count()==0`), and left `Set On` disabled pending Gate 8. |
| **10. `whisper.cpp v1.8.4` Provisioning** | **`FAIL`** *(Adapter)* / **`PASS`** *(Artifacts)* / **`BLOCKED`** *(Egress)* | Official `v1.8.4` CPU `whisper-cli.exe`, `5` companion DLLs, `ggml-tiny.en.bin`, and `ggml-base.en.bin` verified against upstream SHA-256 digests under `D:\AI-Assistant\vendor\whisper-cpp-v1.8.4\`. **However, unmodified `Whisper.transcribe()` (`src/ai_assistant/voice/whisper.py:65`) FAILED (`VoiceError: No speech recognized.`)** on real speech because omitting `-of` with `-f -` causes `whisper-cli.exe v1.8.4` to suppress stdout (`b''`). Adding `-of unused` restores stdout with `0` disk files. OS-level `whisper-cli.exe` outbound network block remains `BLOCKED`. |
| **11. `VOICE-02` Acceptance Matrix** | **`BLOCKED`** | WASAPI `eCapture` `_Stream` init+close (`16 kHz` mono 16-bit shared mode) and speaker `eRender` rejection verified; local SAPI voices/output verified. Synthetic SAPI->Whisper diagnostic (`-of unused`) ran 20 utterances + 5s/10s/30s clips + 5x `WindowsJob` cancels (`<= 0.016 s`, `0` temp files): `tiny.en` WER `16.25%` (`> 15%`), `base.en` peak private bytes `790.97 MiB` (`> 768 MiB`). Human quiet/room-noise mic corpus, physical unplug, desktop lock, human SAPI intelligibility, and OS egress proof remain `BLOCKED`. |
| **12. Real Chromium E2E Verification** | **`PASS`** | All Chromium tests in the strict `580/580` pytest run (`P104_RUN_BROWSER_FIXTURE=1`, Chrome `v158.0.8127.109`, sandbox enabled) passed, including local chat, mocked cloud chat, local Ollama chat, CSP/XSS, pairing, session expiry, and synthetic push-to-talk/preview/confirm/spoken-reply with `navigator.mediaDevices` disabled. |
| **13. Integrated Regression & Static Checks** | **`PASS`** | `580 passed, 0 failed, 0 skipped` (`245.12 s`); Ruff lint & format (`0`); strict Mypy (`75` files, `0` errors); `node --test` (`3/3`); `node --check` (`0`); offline `uv lock --check` (`93` packages, `0`); `git diff --check` (`0`). |

---

## 2. Newly Discovered Real-Hardware Phase 2 Defects (Source Preserved Untouched)

1. **`WindowsPipe.connect()` startup timeout too short (`src/ai_assistant/desktop/ipc.py:117,159`, `protocol.py:20`):**
   - `WindowsPipe.connect()` uses `IO_SECONDS = 2.0`, which expires before `python -I -B -m ai_assistant.desktop` finishes importing `pydantic` (`2.76–3.82 s` measured on Intel Core i5-8365U). Offline `MemoryPipe` tests masked this completely.
2. **`Whisper.transcribe()` missing `-of` flag for `whisper.cpp v1.8.4` (`src/ai_assistant/voice/whisper.py:65`):**
   - Passing `-f -` without `-of` triggers `warning: '--output-file -' used without any other '--output-*'` in `whisper-cli.exe v1.8.4` and produces empty `stdout` (`b''`), causing `Whisper.transcribe()` to raise `VoiceError("No speech recognized.")` on all real speech (previously masked by testing silence). Passing `-of unused` (without `-otxt`/`-oj`) restores stdout with zero disk files.

---

## 3. Capability Enablement Status

All restricted Phase 2 flags remain **`false`**:
- `ALLOW_DESKTOP_ACTIONS=false` (blocked by Gate 7 defect + Gate 8 owner decision + Gate 9 live mutation proof)
- `ALLOW_LOCAL_VOICE=false` (blocked by Gate 10 `whisper.py` defect + OS egress proof + Gate 11 live `VOICE-02` gaps)
- `ENABLE_DESKTOP_IPC_PROBE=false` (test-only flag preserved disabled)
