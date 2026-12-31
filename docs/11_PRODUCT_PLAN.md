# Product Plan: Computer Control and Voice

This document is the single place for the overall plan. Other documents link here instead of repeating it. Every item below that is not already working is a **plan**, not a finished feature, and carries no schedule or time promise.

## 1. Goal

The assistant should let the owner control their Windows 11 laptop through clear commands: typed in chat on the laptop, later spoken by voice, and also triggered from the paired phone. YouTube, WhatsApp, and PDF files are examples; the goal is a general, permission-controlled computer operator that grows step by step.

**Example of a normal day (planned):** From the laptop or phone, you ask to open a PDF from an allowed folder, search YouTube for a talk, prepare a WhatsApp reply to a colleague, and lock the laptop when you step away. The assistant opens the allowed file and search page, shows the WhatsApp person, number, and text for your approval before opening the app so you can press **Send**, locks directly after your typed command, and records every action in its audit log.

## 2. What works today

Today **no real computer action runs in the ordinary Studio**: the desktop module can only read or press a button inside its own test window (`AIAssistant.P2.Indicator.v1` in [target.py](../src/ai_assistant/desktop/target.py), read-only [uia.py](../src/ai_assistant/desktop/uia.py), `native_mutation_enabled: False` in [protocol.py](../src/ai_assistant/desktop/protocol.py), and `ALLOW_DESKTOP_ACTIONS=false` in [config.py](../src/ai_assistant/config.py)).

| Area | State today | Proof in code |
| --- | --- | --- |
| Local chat, streaming, SQLite history, chats sidebar, sign-in vault, Emergency Stop | Works in the ordinary Studio | [app.py](../src/ai_assistant/api/app.py), [account_routes.py](../src/ai_assistant/api/account_routes.py), [conversations.py](../src/ai_assistant/storage/conversations.py) |
| Cloud chat with per-turn consent and `$27`/`$3` budget ledger (OpenAI, Gemini, DeepSeek) | Works in the ordinary Studio (when owner enables keys) | [adapters.py](../src/ai_assistant/llm/adapters.py), [ledger.py](../src/ai_assistant/storage/ledger.py), [config.py](../src/ai_assistant/config.py) |
| Read-only workspace text retrieval inside `ALLOWLISTED_WORKSPACE_ROOT` | Works in the ordinary Studio | [orchestrator.py](../src/ai_assistant/retrieval/orchestrator.py), [windows_path.py](../src/ai_assistant/tools/windows_path.py) |
| Public web research (Tavily free tier), pinned-IP page fetch, grounded synthesis | Works in the ordinary Studio (when Tavily key is set) | [research.py](../src/ai_assistant/retrieval/research.py), [tavily.py](../src/ai_assistant/retrieval/tavily.py) |
| Workflow previews and step coordination (`health`, `tasks`, `retrieve`, `research`, `synthesize`, `code`) | Works in the ordinary Studio | [planning.py](../src/ai_assistant/api/planning.py), [coordinator.py](../src/ai_assistant/api/coordinator.py) |
| Isolated Codex CLI coding workflow with separate run and patch approvals | Works in the ordinary Studio (on a commissioned host) | [workflow.py](../src/ai_assistant/coding/workflow.py), [codex.py](../src/ai_assistant/coding/codex.py) |
| Remote phone access up to Stage 4 (reads, chat, stop, Emergency Stop; OFF at startup) | Works in the ordinary Studio (with Tailscale and gateway; Stage 5 locked) | [controller.py](../src/ai_assistant/remote/controller.py), [permissions.py](../src/ai_assistant/remote/permissions.py) |
| Desktop test window (`fixture.observe_indicator`, `fixture.set_indicator_on`) | Tested only with invented data | [desktop_fixture.py](../src/ai_assistant/tools/desktop_fixture.py), [services.py](../src/ai_assistant/api/services.py) |
| Basic local voice (push-to-talk, `whisper.cpp`, SAPI playback) | Tested only with invented data (`ALLOW_LOCAL_VOICE=false`) | [service.py](../src/ai_assistant/voice/service.py), [availability.py](../src/ai_assistant/voice/availability.py), [qualification.py](../src/ai_assistant/voice/qualification.py) |
| Remote phone Stage 5 (tasks, approvals, research, coding review, plans) and Stage 6 (installable PWA) | Tested only with invented data (`STAGE_5_LOCKED = True`) | [controller.py](../src/ai_assistant/remote/controller.py), [constants.py](../src/ai_assistant/remote/constants.py), [P4_ACCEPTANCE.md](phase-4/P4_ACCEPTANCE.md) |
| Scoped file/Git task tools (`scoped_fs_*`, `scoped_git_*`), fixture Chromium, local Direct/Ollama models | Tested only with invented data (disabled/gated in ordinary Studio) | [registry.py](../src/ai_assistant/tools/registry.py), [browser_adapter.py](../src/ai_assistant/retrieval/browser_adapter.py), [runtime_admission.py](../src/ai_assistant/llm/runtime_admission.py) |
| Phase 5 offline voice blocks (VAD, utterance capture, reply splitter, state machine, UI) | Built but not joined (`feature/P5-offline`, synthetic audio only) | Not on this branch (`src/ai_assistant/voice/` has Phase 2 blocks only) |
| Phase 6 design (owner notes memory and read-only schedules) | Built but not joined (design approved on `feature/P6-design`, no code) | Not on this branch |
| Computer Control Part 1 (open websites, programs, and files; search a website; lock and sleep) | Built but not joined (built on `feature/computer-control`; off by default, not merged, not yet tested in real use) | Not on this branch (see ADR-0018 and `docs/computer-control/` on that branch) |
| Computer Control Part 2 (partial: create folder, rename, and move) | Built but not joined (partly built on `feature/computer-control-2`; off by default, not merged, not yet tested in real use) | Not on this branch (see ADR-0019 and `docs/computer-control/` on that branch) |
| Remaining Computer Control actions (copy a file, Recycle Bin delete, undo, WhatsApp, multi-step AI plans, browser/window control) | Does not exist | [registry.py](../src/ai_assistant/tools/registry.py), [planning.py](../src/ai_assistant/api/planning.py), [uia.py](../src/ai_assistant/desktop/uia.py) |
| Phone voice, real wake word, continuous live voice, Phase 6 code, Phase 7 installer/recovery | Does not exist | [permissions.py](../src/ai_assistant/remote/permissions.py) (`voice.*` are `LAPTOP ONLY`), [config.py](../src/ai_assistant/config.py) |

## 3. Planned order of work

Phase numbers stay as they are. Computer Control is a parallel line of work with its own parts and comes before voice. All rows below are **planned**.

| Step | Content (planned) | Depends on |
| --- | --- | --- |
| Phase 4 | Finish: last phone test, owner steps, decision about the API keys | – |
| Computer Control 1 | Open websites (listed directly; other addresses after showing the full address for approval), programs, and files; search a website; lock (directly when typed) and sleep (with approval). Typed on the laptop | Existing approvals. May be built earlier; merged and used only after Phase 4 is accepted |
| Computer Control 2 | In chosen folders ticked "May be changed": create folder, copy a file (never whole folders), move, rename (each with approval; nothing is ever replaced); undo only the last move or rename (with new approval, only if nothing changed since); delete only to Recycle Bin (owner restores there; stays off if not safe); WhatsApp: Studio shows person, number, and text for approval, opens the app with the text, owner presses Send | May be built earlier on its own branch; merged and used only after Part 1 is accepted |
| Phase 5 | Voice as a second way to give the same commands | May be built earlier on its own branch (`feature/P5-offline`); merged and used only after Part 1 is accepted |
| Computer Control 3 | The AI proposes several steps, the owner approves them | May be built earlier on its own branch; merged and used only after Parts 1 and 2 are accepted |
| Computer Control 4 | Browser pages and windows of programs | May be built earlier on its own branch; merged and used only after Part 3 is accepted |
| Phase 6 | Memory and scheduled work, design is approved | Phase 4 accepted (before building, merging, and use) |
| Phase 7 | Installer, backup, recovery, final checks | May be built earlier on its own branch; merged and used only after all others are accepted |

## 4. One door for all commands (planned)

Chat, voice, the phone, and later AI multi-step proposals all hand in the same typed actions. None of them calls Windows directly; the same permission, approval, audit, and Emergency Stop rules decide every time.

```text
  Laptop chat ──┐
  Voice (P5)  ──┼──► Typed action request ──► Permission, scope & approval gate ──► Windows executor
  Phone (P4)  ──┤          (validated)           (default-deny, audit, stop)         (verified result)
  AI plan (C3)──┘
```

## 5. What always stays with the owner

- **Windows password and sign-in**: the assistant never stores, types, or bypasses Windows login credentials or MFA.
- **Administrator rights**: no silent UAC elevation, service changes, or software installation.
- **Payments and purchases**: no checkout, billing, or money movement without explicit human execution.
- **Deleting and sending**: deleting goes only into the Windows Recycle Bin, never permanently; the owner restores files there themselves, and if this cannot be made safe, delete stays off. For WhatsApp, Studio first shows person, number, and text for owner approval, then opens the app with the text, and the owner presses **Send** themselves.
- **Why voice needs confirmation for risky actions**: a microphone cannot prove who spoke. Another person in the room, or audio playing from a video or loudspeaker, could speak a command; therefore risky spoken commands — including lock, sleep, file changes, deleting, opening an unlisted website, WhatsApp, or spending — always require an explicit non-voice confirmation.

## 6. What we cannot promise

- Clicking or controlling every button in every Windows program or custom UI.
- Answering voice or video calls.
- Sending files or messages in WhatsApp by itself.
- Doing anything while the laptop is asleep, locked for interactive UI actions, or powered off.

## 7. Decisions and open questions

### Decided by the owner (2026-12-31)

- **Folders for Computer Control**: only single folders that the owner chooses in Settings — never a whole drive, the owner's user folder, or all of Documents, Desktop, or Downloads. File changes (create folder, copy, move, rename, delete) work only in folders ticked **"May be changed"**. All other tools keep the old workspace rule (`ALLOWLISTED_WORKSPACE_ROOT` in [00_PROJECT_CHARTER.md](00_PROJECT_CHARTER.md) and [ADR-0004](adr/0004-workspace-security-boundary.md)).
- **Websites, lock, sleep, file changes, undo, delete, and WhatsApp**: listed websites and typed lock work directly; other website addresses show the full address for approval; sleep, create folder, copy (single files only, never replace), move, and rename each need approval; undo covers only the last move or rename with a new approval if nothing changed since; delete goes only to the Recycle Bin (owner restores there; stays off if unsafe); WhatsApp shows person, number, and text for approval, opens the app with the text, and the owner presses **Send**.

### Still open (no answers recorded here)

1. **Real API keys and real owner data**: whether and when to unlock Phase 4 Stage 5 with real API keys in ordinary Studio, and whether to accept or mitigate residual DNS/file-sharing risks for real data instead of invented data.
2. **Remaining Phase 4 owner steps**: Tailscale account checks, the last phone test, final gateway rollback rehearsal, lost-laptop rehearsal, second-device and power-cut checks (or accepting them as not run), and BitLocker disk encryption on `C:` and `D:` (see [P4_ACCEPTANCE.md](phase-4/P4_ACCEPTANCE.md)).
3. **Settings choices for Computer Control**: the owner chooses the allowed websites, programs, and single folders (and which folders have the **"May be changed"** tick) in Settings on the personal laptop.
4. **Physical audio for Phase 5**: when to authorize `VOICE-02` microphone/speaker testing and real local voice enablement.
5. **Phase 6 implementation start**: when to authorize building from the approved Phase 6 design.

## 8. How each part is accepted

The next part may be built earlier on its own branch, but it may be **merged and used** only after the part before it is accepted. Every part follows these five steps:

1. **Built offline** with typed contracts, default-deny rules, and automated tests.
2. **Reviewed** independently for security and contract defects.
3. **Tested on the personal laptop** with harmless files and explicit owner oversight.
4. **Used for some days** in normal work to uncover real-world rough edges.
5. **Accepted by the owner** — only then may the next dependent part be merged and used.
