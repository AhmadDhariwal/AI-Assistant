# Windows 11 Personal-Laptop Runtime Qualification Report

**Date:** 2026-12-15  
**Host:** Owner personal Windows 11 laptop (`D:\AI-Assistant`, branch `feature/P2`)

---

## 1. Host & Toolchain Environment

| Component | Verified Value |
| --- | --- |
| **Windows OS** | Microsoft Windows 11 Pro, Build `26300` (`10.0.26300`), 64-bit |
| **Processor** | Intel Core i5-8365U CPU @ 1.60 GHz (4 cores / 8 logical processors) |
| **Memory** | `15.81 GiB` (`16,190 MiB`) total physical RAM; `2,965–4,061 MiB` free during qualification |
| **GPU** | Intel UHD Graphics 620 (`1,024 MiB` adapter RAM; CPU-first inference) |
| **Storage** | `C:` `28.17–28.28 GiB` free; `D:` `74.78–75.00 GiB` free |
| **Power & Privilege** | Standard non-admin interactive console session (`IsAdmin: False`, `SeCreateSymbolicLinkPrivilege` enabled, `session=2`, `S-1-16-8192`); Balanced power plan |
| **PowerShell** | Windows PowerShell `5.1.26100.10248` and PowerShell `7.7.1` (`pwsh`) |
| **Python / uv** | `.venv` CPython `3.12.16`; `cpython-3.13.18-windows-x86_64-none` verified in isolated temp venv; `uv 0.13.13` (`93` packages locked) |
| **Git / Node / Chrome** | Git `2.48.1.windows.1` (`C:\Program Files\Git\cmd\git.exe` & `mingw64\bin\git.exe`); Node `v24.19.0`; Google Chrome `v158.0.8127.109` |

---

## 2. Windows Security & OS Primitive Qualification Results

| Check | Status | Observed Evidence |
| --- | --- | --- |
| **NTFS Owner-Only ACLs** | **`PASS`** | `icacls` on `D:\AI-Assistant`, `.env`, and `data\` confirmed access restricted to `BUILTIN\Administrators`, `NT AUTHORITY\SYSTEM`, and owner user; `read_trusted_dotenv` & `Database.for_settings` passed. |
| **Windows LPAC & Real Git Broker** | **`PASS`** | Under `P106_REQUIRE_LPAC=1`, all `test_windows_lpac.py`, `test_local_network_isolation.py`, and `test_real_git_broker.py` cases passed with `0` skips (real IPv4/IPv6/UDP-DNS sink denial inside LPAC verified). |
| **NTFS Symlinks & Reparse Denials** | **`PASS`** | Under `P106_REQUIRE_SYMLINKS=1`, all `test_windows_tool_paths.py` cases passed (`0` skips; personal user token has `SeCreateSymbolicLinkPrivilege`). |
| **`comtypes 1.5.0` (Python 3.12 & 3.13)** | **`PASS`** | `comtypes==1.5.0` (`sys_platform == 'win32'`) resolved with PyPI wheel SHA-256 `c648ed3b243b1eb3b7cb893a873d1b35104ca1c8922061f4b1efafeb255bacb5`. Pre-generated `comtypes.gen.UIAutomationClient`, `ComtypesControls.from_provisioned_mta()`, and `SAPI.SpVoice` passed on both Python `3.12.16` and `3.13.18`. |
| **COM MTA Worker Lifecycle** | **`PASS`** | Dedicated worker thread initialized MTA (`CoInitializeEx(None, 0)` -> `hr=0`), instantiated `ComtypesControls`, called `CoUninitialize()`, and joined cleanly. *(Note: importing `comtypes` without `sys.coinit_flags = 0` sets STA on the importing thread, causing subsequent MTA init on that same thread to fail with `RPC_E_CHANGED_MODE`.)* |
| **PowerShell 5.1 & 7.7.1 Launchers** | **`PASS`** | `Start-LocalAssistant.ps1`, `Start-LiveAssistant.ps1`, `Start-OllamaAssistant.ps1`, and `Start-UnifiedAssistant.ps1` passed all isolated fixture tests across both PS `5.1` and `pwsh 7.7.1` inside the `580/580` strict pytest run; live `Start-OllamaAssistant.ps1` on `127.0.0.1:8000` returned `200 {"status":"ok"}`. |
| **`WindowsJob` & Indicator Fixture (Read-Only)** | **`PASS`** | `WindowsJob` launched `tests/fixtures/windows_indicator.py`, `WindowsIndicatorReader` verified `AIAssistant.P2.Indicator.v1` controls (`1101`/`Off`, `1102`/`Set On`), rejected a second live lookalike instance (`IPCError`), terminated both jobs cleanly (`0.0 s`, `active_count()==0`), and rejected stale HWNDs (`IPCError`). |
| **Live `WindowsAgentEndpoint` / Named Pipe Probe** | **`FAIL`** | Duplicate pipe server rejected (`FILE_FLAG_FIRST_PIPE_INSTANCE`), `require_console()` and `WindowsPipe.client()`/`validate_pair()` succeeded, **but `DesktopSupervisor.probe()` timed out (`TimeoutError`)** because `WindowsPipe.connect()` hardcodes `IO_SECONDS = 2.0` while `python -I -B -m ai_assistant.desktop` import takes `2.76–3.82 s`. |
| **Cross-Drive Portability** | **`FAIL`** | `src/ai_assistant/config.py:39,245-247` (`PureWindowsPath("D:/AI-Assistant")`, `sqlite:///D:/`) and `src/ai_assistant/llm/hw_benchmark.py:352` (`shutil.disk_usage("D:\\")`) hardcode drive `D:`; `Start-OllamaAssistant.ps1` does not pass `--project-root`. |
