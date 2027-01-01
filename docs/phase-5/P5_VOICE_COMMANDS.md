# Phase 5 · Voice commands for computer control · Design

**Status: PROPOSAL (2027-01-01).** Nothing of the voice commands is built, switched on or accepted. No microphone was used.
First checked against `feature/P5-voice` at `fe8c163` and `origin/feature/P5-offline` at `e91370e`.

**Owner decisions (2027-01-01): 1A 2A 3A 4A 5B 6A 7A**, all as recommended ([section 8](#8-questions-for-the-owner)).
The decisions are written down in [ADR-0020](../adr/0020-voice-as-second-input-for-typed-actions.md) (PROPOSED).

**Progress:** step 0 (decisions, ADR) and step 1 (`feature/P5-offline` merged by the owner as `19c5271`, nothing
connected) are done. Step 2, the `/task` fix, is built and tested, not committed ([section 5](#5-the-task-problem)).
Steps 3 to 6 are not started.

**Goal:** the owner speaks the commands that they type today, for example "open YouTube" or "lock the laptop".

**In one line:** the microphone only fills in a text field. The owner reads the text and presses a button. From there
it is the same command as a typed one, with the same parser, permissions, approvals, audit and Emergency Stop.

It follows the [product plan](../11_PRODUCT_PLAN.md), [ADR-0006](../adr/0006-local-first-hybrid-intelligence-and-conversation.md),
[ADR-0007](../adr/0007-windows-interactive-execution-and-local-voice.md), [ADR-0018](../adr/0018-typed-computer-actions.md)
and [ADR-0019](../adr/0019-typed-file-changes.md). The new ADR is
[ADR-0020](../adr/0020-voice-as-second-input-for-typed-actions.md).

## 1. What exists, what is reused, what is missing

### Exists and is reused

| Part | What it gives |
| --- | --- |
| [voice/service.py](../../src/ai_assistant/voice/service.py) | One recording at a time, tied to one sign-in and one chat. At most 30 s, including the start of the agent. While it records, it ends 5 s after the page stops asking. The text then waits up to 120 s. Emergency Stop ends both. |
| [voice/capture.py](../../src/ai_assistant/voice/capture.py), [bridge.py](../../src/ai_assistant/voice/bridge.py) | Records the one enrolled microphone in a separate agent process. The sound stays in its memory and is never a file. |
| [voice/whisper.py](../../src/ai_assistant/voice/whisper.py) | Recognises English on the laptop with fixed, checked files |
| [computer/words.py](../../src/ai_assistant/computer/words.py) | The fixed parser. No AI, no guessing. |
| [computer/control.py](../../src/ai_assistant/computer/control.py) | One permission for one exact action, used once. Approval, Emergency Stop, audit and the result. |
| Approval window and result line of the new page | The same for spoken commands |

### Missing

1. **No way from voice to a command.** The page deliberately skips the parser while a recording is open
   ([chat.component.ts](../../frontend/src/app/features/chat/chat.component.ts), `asComputerCommand`).
2. **The new page never shows the recognised text.** The server sends it as `preview`, but
   [conversation.store.ts](../../frontend/src/app/core/state/conversation.store.ts) does not use it. Until step 2 it
   sent whatever was in the message box as the "confirmed" voice text. Since step 2 the message box never sends a
   recording, so in the new page a recording now ends unused until step 4. Only the old page shows the text, and the
   old page has no computer control.
3. **The server cannot tell spoken from typed commands.** So a spoken "lock the laptop" would lock without an approval.
4. **No hold-to-talk in the new page.** Today: one click to start, one click on "Finish".
5. **No switch for voice in Settings.** Voice starts only with `--local-voice` and a protected enrollment. The setting
   `ALLOW_LOCAL_VOICE=true` is refused by [config.py](../../src/ai_assistant/config.py), although the page names it as the reason.
6. **The real microphone is not qualified.** VOICE-02 is BLOCKED ([section 7](#7-what-can-be-tested-where)).

## 2. From the microphone to the action

| # | Step | Where | If it fails |
| --- | --- | --- | --- |
| 1 | The owner holds the microphone button. | Page | Off by default, or Emergency Stop: no button |
| 2 | The agent opens the microphone. In one measurement its start took 1.1 s. The page says "Speak now" only when the agent reports that it records. | Agent | "Microphone not available". Never another microphone. |
| 3 | The owner lets go. The microphone closes. | Agent | It also closes at a lock of the screen, sign-out, chat change or Emergency Stop. **After 30 s in total everything said is lost**, and the page says so. |
| 4 | Whisper turns the sound into text. The sound is deleted. With `tiny.en` this took about 3.5 to 5.5 s in the test. | Agent | "No words recognised" |
| 5 | The text appears in **its own field**, never in the message box. The owner can correct or delete it. | Page | Deleted after 120 s, at a lock of the screen, or when the page is gone (new, see below) |
| 6 | **First press: "Use this text".** | Page, then a new route | Nothing was sent or done before this |
| 7 | The server checks the sign-in, chat, recording, switch and Emergency Stop, and marks the command as **spoken**. | New route, `Voice` | Refused |
| 8 | The same parser makes one exact action or nothing. | `ComputerControl.command` | "Not a command. Nothing was sent." The text stays and can be corrected. |
| 9 | A listed website, program or file opens now. Everything else shows **the approval window: the second press**. | Policy, approvals | Rejected, or too late after 5 minutes |
| 10 | The action runs once. The result is one line on the screen. Nothing is read aloud. | As today | As today |

### Rules for the new parts

- **One new route:** `POST /api/v1/conversations/{chat}/voice/{recording}/computer`, with a request key as today. It is for a
  signed-in page on the laptop only. It calls `ComputerControl.command` and nothing else. There is no second way to Windows. It has the same limits for the
  number of requests and the length of the key as the typed route.
- **The route decides that a command is spoken**, not a word from the page. A corrected text also counts as spoken. The mark
  is part of the stored request. The same key on the typed route is then a conflict, and after a lost answer the
  page may ask again only on the voice route. Otherwise a second try could lock without an approval.
- **Why not the message box?** Text there counts as typed. Then "lock the laptop" would need no approval.
- **Do not call the command inside `Voice.confirm`.** `confirm` holds the lock that Emergency Stop needs. `command` can
  read a large program for seconds, and it takes another lock that must always come first. Together they could block
  Emergency Stop or each other. So `Voice` gets two short steps:
  - **take**: check everything, set the new state `checking` with this request key, release the lock. Then call the command.
  - **give back**: if there was only an answer and no task, the text may be corrected and used again until its 120 s end.
- **The state `checking` counts as active.** A stop or sign-out ends it, and no new recording or deletion of the chat is
  possible meanwhile. Only one request runs for a recording. A second one with the same key hears "still working". The text
  is given back only if it is still the same recording, sign-in and stop number, and no task exists. Otherwise it is deleted.
- **While the text waits**, the core must also check the lock of the screen and the sign of life from the page. Today it checks both
  only during the recording, so the text would stay for up to 120 s after Win+L.
- **A stop in between counts.** `command` gets the stop number of the recording. Today it reads a new one. So an Emergency Stop
  after the recording began ends it, also if it was already reset.
- **Twice is once.** The same request key gives the same result, as with typed commands.
- **Audit:** the task says that it was spoken. The confirmed words are stored with the task, as typed words are. Deleted
  text and sound are never stored or logged.
- **Switch:** "Voice commands" in Settings, Computer control, off by default. The server checks it when a recording starts, and
  again inside `command` on the same copy of the settings that the action uses. Off means that the microphone cannot be opened,
  also not by the old page. Alone it does not switch the parser on. It gives no other right: opening, power, changes and WhatsApp keep their own switches. An older Studio cannot read a
  settings file with this new entry and then switches everything off, as with part 2.

## 3. Each command and its confirmation

**Every command needs the first press** after the text is visible. This uses your decision D2-A "always confirm". You made it for
spoken chat, and here it is applied to commands. The
table says what comes after it.

| Spoken command | Example | Second press (approval) | Why |
| --- | --- | --- | --- |
| Open a listed website | "open YouTube" | No | You listed it, and you have read the text |
| Search a listed website | "search YouTube for lofi music" | No | The words go to that website, so read them before the first press |
| Open a listed program | "open Notepad" | No | You listed it. It gets no further instructions. |
| Open a file in an allowed folder | "open report.pdf" | No | It only opens. Nothing is changed. |
| Open an unlisted website | "open docs.python.org" | **Yes** | One wrong letter is another website. The full address is shown. |
| Lock | "lock the laptop" | **Yes, new** | Typed it runs directly. A microphone cannot prove who spoke. |
| Sleep | "put the laptop to sleep" | **Yes** | It stops work, and the phone cannot reach the laptop |
| Create a folder | "create folder 2027 in Work" | **Yes** | Names and numbers are easily misheard. The full path is shown. |
| Rename, move, copy | "move report.pdf to Archive" | **Yes** | The same. Nothing is ever replaced. |
| Undo | "undo" | **Yes** for the last move or rename. After a new folder or a copy there is only an answer. | It is a file change, and one short word is easy to mishear |
| WhatsApp | "whatsapp Sara: I am late" | **Yes** | Person, number and text are shown. You press Send in WhatsApp yourself. Decision 5B: you type the colon after the name in the text field. |
| Delete | "delete report.pdf" | – | Not built, also not for typing. Only an answer. |
| Unlock, shut down, password, run a command, administrator | "unlock the laptop" | – | Always refused, as when typed |
| Anything else | "what is the weather" | – | Not a command. It goes to no chat, model or plan. |

- **Only lock needs new code here.** All others with "Yes" already have risk R3, which always asks. Lock is R1. The policy
  refuses a step whose risk differs from its tool, so a spoken lock gets its own tool, `computer_lock_spoken`, with R3.
  It does the same job, and needs its own line in each list of `control.py` (results, arguments, texts), a
`_tool("computer_lock_spoken", Lock, "R3")` line in `TOOLS` and an entry in `POWER` in
[contracts.py](../../src/ai_assistant/computer/contracts.py). Both files are in `computer/`, which another branch is
changing. `policy.py` and `approvals.py` stay unchanged. Typed lock stays as it is.
- **"Yes" cannot be spoken.** No word approves anything. While an approval waits, no second command is accepted.
- **Buttons:** neither button has the focus by itself, and a key that is still held down does not press it.
- **The phone** gets no voice and no spoken command, and it cannot approve one. Its voice routes are already "laptop
  only". The new route gets the same line, and the fixed list of routes
  in the Phase 4 plan and its test grows by one.
- File changes and WhatsApp by voice can be used only after you have accepted part 2 for typing.

## 4. Wrong words, names, numbers and other voices

Studio cannot know that it misheard. **Your eyes before the first press are the main protection.** The
parser helps, because the whole sentence must fit exactly.

I gave the real parser sentences in the way a recogniser may write them. These are invented texts, not recordings.

| Recognised text | What the parser does today | Result |
| --- | --- | --- |
| `Open YouTube.` · `Lock the laptop.` | Understands it. Capital letters and the full stop do not matter. | Works |
| `Look the laptop.` · `Locked the laptop.` | Not a command | Nothing happens. Correct it or speak again. |
| `Open you tube.` | Name not known | Add the short name `you tube` in Settings. Then it works, also for a search. |
| `Open report dot PDF.` · `Open python dot org.` | Name not known | Correct it by hand. No automatic change of "dot". |
| `Create folder 2,027 in Work.` | Name refused | Correct it |
| `Create folder twenty twenty-seven in Work.` | Understood, with **this name in words** | Only the approval shows the mistake. Reject it. |
| `WhatsApp Sara, I am late.` | Asks for a colon after the name. Opens nothing. | Type the colon ([question 5](#8-questions-for-the-owner)) |
| `WhatsApp Sarah, I am late.` (the list has Sara) | Not a command | Nothing is sent |
| `Open YouTube. Lock the laptop.` | Asks for one command at a time | Nothing happens |
| `[Music]` · `Thank you.` · `Yes.` | Not a command | Nothing happens |

- **Names:** exact names only, as today. Studio never picks "the nearest name". A similar name that is *also* in your
  list is the real danger. Give people, folders and programs names that sound different.
- **Numbers:** "report 4" and "report 14" can both exist. Opening the wrong one is harmless. For a change, the approval
  shows the full path.
- **Two speakers:** both voices go into one text. Mostly it no longer fits. If only the other person is heard, the text can
  look perfect. Studio cannot notice this. So you must read it.
- **Sound from a video:** the same. The microphone is open only while you hold the button, which makes it rare. A video
  cannot press a button.
- **Two gaps outside Studio, both from Windows itself.** Keep Voice Access and voice typing off while you use computer control:
  - Windows Voice Access can press buttons by voice, so a voice could also press "Approve".
  - Windows voice typing (Win+H) probably looks like typing to the page (not tested). Then a spoken "lock the laptop" in the
    message box needs only Enter and no approval. This is possible **today**, without this feature. Studio cannot prove
    that text in the message box was really typed.

## 5. The `/task` problem

**Before step 2:** text that begins with `/task ` became a task, unless the mode was Conversation. This was also true
for a confirmed voice text. Typed text still works so. It is decided in `submit_message` and when the turn runs in
[services.py](../../src/ai_assistant/api/services.py), and [app.py](../../src/ai_assistant/api/app.py) has a matching check in `message`.
Voice is off in normal use, so nothing is exposed now.

**How bad was it?** It could not lock the laptop or open anything: the
[worker](../../src/ai_assistant/runtime/worker.py) refuses every computer action from `/task`. But it could start other offline
tasks, such as `/task system_health`, without the way in section 2.

**A second gap:** in the old page, recognised text goes into the message box. If you changed it there and the recording
ended, the text stayed and was then sent as if you had typed it. After a failed reply, the old page also put the sent
text back into the box as typed text (found by the review of step 2).

**A third gap, found in step 2:** in the old page, confirmed voice text in the workflow Workspace or Research went to
the search of the workspace or the web, not to the chat.

**Fix, before anything else, all together** (the first alone would break voice in the old page in the mode Auto).
**Built in step 2**, except point 4:

1. **Server:** in `message`, a request with `X-Voice-Lease` and another mode than `conversation` is refused with
   `409 VOICE_CONVERSATION_ONLY` before the recording is used. The recording stays in `preview`. This works whatever
   the page does. Typed `/task` without a recording is unchanged.
2. **New page:** recognised text never goes into the message box, and the message box never sends a recording number.
   The API client can no longer send `X-Voice-Lease` with a message.
3. **Old page:** voice text is always sent in the mode Conversation, whatever mode is chosen, and the box is emptied
   when the recording ends, also if the text was changed. After a failed reply, spoken text is not put back into the box.
   If the recording ended while the page was still sending, nothing is sent. Voice text is used only in the workflow
   Chat. If the workflow was changed, the recording is discarded when you send, with a notice.
4. **New route (step 3):** it knows only computer commands. `/task ...` is "not a command" there. The parser already
   says so, and [test_computer_words.py](../../tests/unit/test_computer_words.py) checks it.

Tests of step 2: [test_voice_conversation.py](../../tests/integration/test_voice_conversation.py) (server, modes auto,
action and the default), [conversation.store.spec.ts](../../frontend/src/app/core/state/conversation.store.spec.ts)
(new page) and [voice_browser.test.cjs](../../tests/unit/voice_browser.test.cjs) (old page).

**Open limit until step 4:** in the new page a recording in `preview` now stays open after a typed message, for up to
120 s. Meanwhile [chat.component.ts](../../frontend/src/app/features/chat/chat.component.ts) sends typed text straight
to the chat, without the computer parser or the workflow preview. This is safe, but surprising. Step 4 replaces it.

**Spoken chat in the old page** stays as it is: off by default, only in the mode Conversation, not extended. Decision 3A
applies to the new voice commands. Ending the old spoken chat is left to a later ADR
([ADR-0020](../adr/0020-voice-as-second-input-for-typed-actions.md)).

If you copy the text into the message box yourself, it is your own text. Pasted text still cannot begin a computer command.

## 6. Build steps

Each step is small, stays switched off, and ends with its tests and a review.

| Step | Content | Tests that must pass |
| --- | --- | --- |
| **0** | Your answers to section 8. A new ADR: voice as a second input, spoken lock with approval. **Done.** | – |
| **1** | Bring in `feature/P5-offline` (below). Nothing connected. **Done:** merged as `19c5271`. | Its own 366 Python and 15 page tests: **all passed** on 2027-01-01 |
| **2** | The `/task` fix. **Built, not committed.** | `/task system_health` with a recording number in the modes auto and action: refused, no task, recording not used. In Conversation: ordinary text. Old page: changed text, then the recording ends. |
| **3** | Server: take and give back, the route, the spoken mark, `computer_lock_spoken`, the switch, the checks while text waits | Each line of section 3. Switch off. Wrong chat, other sign-in, phone, command-line token. Used twice, lost answer, two presses at once, the same key on both routes. 120 s over. Stop, sign-out, chat deletion, new recording and switch off between take and give back. Win+L and a closed page while text waits. Recording refused with the switch off. Emergency Stop at each step, also with reset in between. A slow program check does not delay Emergency Stop. Typed lock unchanged. |
| **4** | Page: hold to talk, "Speak now", own text field, first press, the same approval and result line | Text is visible before any request. It never reaches the message box. Letting go early, leaving the window, a held key, no focus on the buttons. |
| **5** | Recorder: read everything that waits before each pause. Carry the microphone problem to the page: changes in `protocol.py`, `bridge.py`, `capture.py`, `service.py` and `schemas.py`. Write the check for a muted microphone, which exists only in the hands-free recorder. | Invented sound with Windows timing: nothing lost. Removed, busy and muted microphone. |
| **6** | Full offline run, fresh review, then the laptop ([section 7](#7-what-can-be-tested-where)) | All of the above together |

### How to bring in `feature/P5-offline`

- It is one commit with 23 new files, based on `3fb262d`. It changes no existing file. A trial with `git merge-tree` found
  **no conflict** with this branch.
- **Decision 7A:** the owner merged it as `19c5271`. Checked: it changed no existing file, and no existing code
  imports `voice/advanced` or `features/voice`.
- **The product plan allows this on a branch.** Merging to `release1` and using it still need accepted Computer Control 1 and VOICE-02.

| Offline part | In the first version |
| --- | --- |
| `transcript-preview.component.ts` | **Used.** Its sentence "Spoken commands are not carried out" and its button text must change, and `paid` must be false, or it speaks of a price. |
| `device-problem.component.ts`, `devices.py` | **Used** for clear microphone messages (step 5) |
| Reading idea from `collect.py` | **Used** in the existing recorder: its author's reviewer saw 257 of 725 packets lost in a simulation |
| `detect.py`, the rest of `collect.py`, `machine.py`, `conversation.py`, `leases.py`, the state and control components | Not connected. They are for hands-free conversation. |
| `reply.py` | Not connected. Nothing is read aloud. |
| `wake.py` | Not connected. No wake word. |

## 7. What can be tested where

### Offline, without a microphone

- The whole way from recognised text to result, except a restart of Studio with voice, with the existing invented voice (`SyntheticVoice`) and a simulated
  Windows. Both can run in one test app through the real routes.
- All refusals, both presses, every stop, double requests, the phone and the `/task` fix.
- The page in a browser with a simulated server.
- The recorder with invented sound.

This proves the logic. It says **nothing** about how well you are understood.

### Only on the personal laptop

**First: VOICE-02 is BLOCKED.** These points are open:

| Open point | Who |
| --- | --- |
| Proof that the speech program has no network. With its DLL files it runs today without the strict Windows isolation. | Build and owner |
| Private enrollment of the microphone and the speech files, and the signed policy receipts. This needs administrator rights and a signing certificate. **No test, script or reviewer does this for you.** | Owner |
| Limit for errors. `tiny.en` had 16.25 % wrong words with computer speech. The proposed limit is 15 %. | Owner |
| One recorded run through the complete recogniser and agent | Build, on the laptop |
| The test with a person and a real microphone | Owner |

**Then the commands.** Store no sound. Write down only counts.

| # | Check | Expected |
| --- | --- | --- |
| 1 | Look at Settings first | Voice commands are off and there is no active microphone button |
| 2 | Speak 40 commands from your real lists, 20 in a quiet room and 20 with normal noise | Count: right, not a command, **wrong but valid**. The last number matters most. |
| 3 | The same with your names, file names and numbers | Write down what is misheard. Add short names. |
| 4 | "open YouTube", first press | The text comes first. It opens once. |
| 5 | "lock the laptop": reject once, approve once | Nothing, then it locks |
| 6 | Another person speaks while you hold the button. Then a video with a spoken command. | The text appears, and nothing happens without your press |
| 7 | Let go, and then speak | Nothing of it is in the text |
| 8 | Emergency Stop, sign-out and Win+L while recording and while the text waits | Microphone closed, text gone, nothing runs |
| 9 | Unplug or mute the microphone | A clear message. No other microphone is used. |
| 10 | Look for sound files, and watch the network of the speech program | None, and no packet |

## 8. Questions for the owner

**Decided by the owner on 2027-01-01: 1A 2A 3A 4A 5B 6A 7A**, each as recommended below.

| # | Question | Options | Recommendation |
| --- | --- | --- | --- |
| 1 | Must you press for a listed website, program or file? | **A** Yes, one press after reading. **B** It runs after 3 s unless you press Cancel. **C** It runs at once. | **A.** It is your decision D2-A, and nothing runs by mistake. Look at B again after some days of use. |
| 2 | How is a spoken lock confirmed? | **A** Its own approval window, so two presses. **B** The first press is enough. | **A.** One rule for all risky commands, checked by the server. It also stays safe if question 1 changes later. |
| 3 | What happens to spoken text that is not a command? | **A** Nothing. You correct or delete it. **B** A button "Send to chat", always in the mode Conversation. | **A** for the first version. Private words from the room reach no model. Spoken chat from ADR-0006 and ADR-0007 is then postponed, and the new ADR must say so. |
| 4 | How do you use the microphone button? | **A** Hold to talk. **B** Click to start, click to finish. **C** Both. | **A.** The microphone is never left open by mistake. |
| 5 | WhatsApp by voice? | **A** Not in the first version. **B** Yes, and you type the missing colon. **C** Yes, and the parser also learns a spoken form. | **B.** It needs no new parser rule. C must guess where the name ends. |
| 6 | Which recogniser? You chose `tiny.en` (D4-A), but it is above the proposed limit. | **A** Keep `tiny.en`, and decide with the 40 commands of section 7. **B** Use `base.en`: fewer errors (13.12 %), about 7 s, and 791 MiB, which is above the limit of 768 MiB. | **A.** Errors in your commands count more than errors in test sentences. |
| 7 | How does `feature/P5-offline` come in? | **A** Merge all of it and connect only what is needed. **B** Copy only the needed files. **C** Leave it out for now. | **A.** No conflict, and its tests and history stay. The cost: unused code until hands-free voice. |

**Not asked again, because you decided it:** push to talk only, no wake word, no continuous listening, off by default, no
voice on the phone, recognition only on this laptop, no stored sound.
