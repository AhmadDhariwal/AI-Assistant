# Computer control, part 2: change files, undo, WhatsApp

**Status: the owner decided on 2026-12-31: 1B 2A 3A 4A 5A 6B** ([section 8](#8-decisions-of-the-owner)).
The text below describes these answers. **Built: steps 1 to 7, 10 and 11** (create folder, rename, move, copy,
undo, WhatsApp, and the browser test). **Not built: steps 8 and 9.** Delete is a design only. Its command answers
"not available yet" and does nothing.

What was tested with real files, what was only simulated, and what must be proved on the personal laptop is in
[COMPUTER_CONTROL.md](COMPUTER_CONTROL.md#what-is-built-what-is-simulated-what-is-open).

Part 1 is in [COMPUTER_CONTROL.md](COMPUTER_CONTROL.md) and
[ADR-0018](../adr/0018-typed-computer-actions.md). The proposed decision for part 2 is
[ADR-0019](../adr/0019-typed-file-changes.md).

**To prove** marks something that Windows or WhatsApp should do, but that nobody has checked on this
laptop. **Proved** means that a test showed it here with real files in a temporary folder. If a proof
fails, that action is not built.

## Rules that stay

- Only words that the owner types in the signed-in page on the laptop count. A model, a plan, `/task`,
  pasted text and the phone have no way in.
- No shell, no command line, no administrator. New switches are off by default.
- One exact action, checked again directly before it happens, done once, never repeated by itself.
- One computer action at a time. Policy, approval, Emergency Stop and audit are the existing ones.
- Every action of part 2 needs its own approval, which works once. There is no exception.

New for part 2:

- **Nothing is ever replaced.** Windows itself refuses if the new name exists. Studio does not only
  look first, because another program could be faster.
- **Nothing of the owner is ever deleted for good.** The only thing that Studio removes itself is its
  own unfinished copy.

## 1. Create folder, copy, move, rename

| You write | What happens | Approval |
| --- | --- | --- |
| `create folder 2027 in Work`, `create folder Work/2027` | A new empty folder | **Always** |
| `copy report.pdf to Archive`, `copy Work/report.pdf to Archive/2026` | A second file with the same name | **Always** |
| `move report.pdf to Archive` | The file or folder is in the other folder | **Always** |
| `rename report.pdf to report-final.pdf` | A new name in the same folder | **Always** |

`Work` and `Archive` are names of folders from Settings.

**The approval** ([decision 1](#decision-1)) shows the operation, the full old and new path, the size and
date, the number of things inside a folder, the identities of the item and of both folders, and when it
expires. All of it is part of the fingerprint. It works once and for 5 minutes.

**Which words count**

- The command word may have the small slips of part 1, for example `coppy`. Names must be exact.
- A new folder always needs its place. `create folder structure for a React project` has none, so it
  stays ordinary chat. So do `copy that`, `move on` and `rename it`.
- A name may contain `to` or `in`. Studio tries each place to cut the sentence. If more than one
  reading fits, it asks.
- If the same name is in two allowed folders, Studio asks which one, as `open` does. For a move, the one
  that is already in the target place does not count.
- The place must exist. Studio does not create missing folders on the way.

**Limits**

| Limit | Value |
| --- | --- |
| Where | Inside a folder from Settings that has the tick **May be changed** ([decision 2](#decision-2)). If one listed folder is inside another, the nearest one decides. A copy may come from any folder in Settings. |
| Allowed folder itself | Never moved, renamed or deleted. The same for a folder that contains another allowed folder. |
| Studio itself | Nothing that is, contains or lies in Studio's program, data, workspace, credential, model or temporary folder. No place below a folder that Windows uses for itself, such as `Windows` or `AppData`. The real place counts, not only the written path. |
| File types | The same list as for `open`. A rename keeps the ending, so `a.txt` never becomes `a.exe`. |
| Folders | Create, move and rename. Not copy ([decision 3](#decision-3)). At most 500 entries inside for move and rename. |
| Inside a folder | Any file type may be inside. A link or a private name (`.env`, keys) refuses the whole folder. |
| Copy | One file, at most 2 GB and 120 seconds. At least 1 GB must stay free. Other tasks wait during this time. |
| Move | Only on the same drive. To another drive it is refused: copy, look, then delete. |
| Names | The rule of part 1: plain letters, digits, spaces, dots, hyphens, underscores. Full path at most 240 characters, also for everything inside a moved or renamed folder. |
| Refused | A copy of a file that Windows encrypted (EFS), because the copy would not be encrypted. Links, files with several names (hard links), files that are only in the cloud, a change of only capital letters |

**How it is done**

1. The parser finds the file, the place and the new name. The core notes the identity, size and time
   of the file, and the identity of the place.
2. Directly before the action, the core opens every folder on the way and holds it. It compares
   everything again. The handles of part 1 are not enough: they only read, and they also block Studio's
   own change. So part 2 opens its own, with the right to rename this one item and to add a name in the
   target folder. Handles to things inside a folder are closed first, because Windows does not
   move a folder while something in it is open. **Proved.**
3. It takes the execution lock, checks Emergency Stop, the settings and once more the expiry, and marks the moment after which
   the action may happen. Then it releases the lock.
4. **One Windows call** makes the change, through the held handles and with "do not replace". It
   starts from the held folder, not from a path as text, as
   [the security model](../04_SECURITY_AND_THREAT_MODEL.md) asks for. **Proved**, also with another
   program that takes the same name at the same moment.
5. It looks at the result through the same handle and says what it saw. If Windows refuses, for
   example because the name exists, that is a clear "Not done" and not "unclear".

**A copy has more steps**, so it is built under another name first:

1. Create `studio-unfinished-<number>.part` in the target folder. Only if it does not exist.
2. Copy the mark "came from the internet", if there is one. Without it, Word would open a downloaded
   file without its protected view. The mark must be opened from the held file or folder, and it must be
   shared for deletion, because Studio's own handle has that right. Without this, Windows answers "in use".
3. Tell Windows to remove this file if Studio ends. **Proved** with a process that was ended while it
   wrote. Step 2 must come before this one: afterwards Windows refuses the mark.
4. Write in parts of 1 MB. Look at Emergency Stop between the parts.
5. Check the length and write everything to the disk. Then come the marked moment (step 3 of the first
   list), taking back the order to remove it, and the change to the final name with "do not replace".
   **Proved.**

The approval must be valid when the copy begins. After that the copy has its own 120 seconds, also by the clock
of the laptop, so sleep ends it. The settings and Emergency Stop are checked again at the marked moment.

So a file gets its final name only when it is complete. Other hidden extra data of a file is not copied. The
copy keeps the date of the original.

**What can go wrong**

| Case | What the owner sees |
| --- | --- |
| The new name exists | "Not done: there is already a report.pdf in Archive." |
| The file is open in Word | "Not done: another program is using it." |
| The file, its folder or the settings changed after the words | "Not done", with the reason |
| A folder is synchronised, for example by OneDrive | The change also reaches the cloud and other devices. Settings says so once. |
| A moved file | It keeps its old Windows permissions. A copy gets those of the new folder. |
| Something comes into a folder between the last look and the move | It moves with the folder. The owner accepts this. Studio looks again afterwards and says that something new is inside. |
| Another program knows the old place | Its shortcut or list of recent files no longer works. Undo brings the name back. |

**Interrupted halfway**

| | Create, move, rename | Copy |
| --- | --- | --- |
| **Emergency Stop before the marked moment** | Nothing happened, and Studio says so. | The unfinished file is removed. There is no copy. |
| **Emergency Stop after it** | One very short call cannot be taken back. Studio waits up to 5 seconds and says what it saw, or that it is not clear. | The same |
| **Studio crashes** | The change is complete or did not happen. | Windows normally removes the unfinished file. In two very short moments, at its start and just before the final name, a `.part` file can stay. |
| **Power is lost** | The same, because NTFS repairs such a change as a whole | A `.part` file can stay. A file with the final name should be complete, because it was written to the disk first. |
| **The disk is full** | The call fails and nothing changed. | Refused before it starts, or stopped and the unfinished file is removed. |
| **Studio cannot write its own record** | Nothing starts. If only the result cannot be stored, it counts as "not clear". | The same |

After a crash nothing is repeated. Studio looks at the names, changes nothing, and says for example: "It
is not clear whether I finished. report.pdf is now in Archive and not in Work." If it sees its own `.part`
file, it names it. It does not delete it.

## 2. Delete into the Recycle Bin

| You write | What happens | Approval |
| --- | --- | --- |
| `delete report.pdf`, `delete Work/old.pdf` | Shows the file, then the Recycle Bin | **Always** |
| `delete folder Work/Drafts` | Shows every name inside, then the whole folder goes there | **Always** |

- Only the exact word `delete`. No slips, and not `remove` or `erase`.
- A folder needs the word `folder`.
- `delete everything`, `delete all files`, `delete report.pdf permanently` and `empty the recycle bin`
  are always refused. The text of part 1 "I cannot delete anything" changes to say this.
- It has its own switch.

**The rule of the owner (2026-12-31):** never permanently, and never an item that was exchanged or not
approved. If this cannot be guaranteed, delete stays off.

**The approval** shows the full path, the number of files, folders and bytes, and one name on each line.
All of it is part of the fingerprint. Studio never writes "and 20 more". If the list does not fit, the
answer is no.

**Limits:** one file or folder for each command. At most 100 names and 8,000 characters in the list,
because an action may hold 16 KB. If one name inside is private (`.env`, keys), a link or has
characters that part 1 does not allow, the whole folder is refused. Such characters could make a name
look different in the list. Any file type may be inside a folder. A single file must have a type from
the list of section 1. The limits there for places, Studio itself, names and links apply too.

**How it is done**

1. After the approval, everything is listed and compared again. One new, missing or changed file means
   "Not done".
2. The core holds the folders on the way. It also keeps a handle to the file or folder itself that
   lets Windows move it.
3. The helper gets one job with the path and the identity of the item. It asks the Windows shell (`IFileOperation`) to delete with the Recycle Bin.
   Before the deletion Windows tells the helper whether the item can go there. If not, or if the
   identity is now another one, the helper stops it. Electron uses the same check [[1]](#sources). *To prove.*
4. The core asks its handle where the item is now. Only if that is the Recycle Bin of this drive, it
   says "It is in the Recycle Bin". *To prove.*

The helper is needed because the Windows shell loads parts of other programs, which can hang or crash.

**What can go wrong**

| Case | What happens |
| --- | --- |
| The Recycle Bin is off, too small or missing on this drive | Refused. It is never deleted for good. |
| A file inside is open | Refused or stopped by Windows. Studio says whether the folder is still there, without a list of names. |
| Another program changes the folder in the last moment | **Open problem.** The Windows shell takes a path, not a handle. So another item with the same name, or a new file in the folder, could go to the bin without approval, or be deleted for good if it does not fit. This breaks the rule above. Delete is not built before a proof shows that this cannot happen. |
| Windows empties old files from the bin, by its own setting | Studio cannot prevent this. Settings says so. |
| The approval runs out (5 minutes) or is rejected | Nothing happens. |

**Interrupted halfway**

| | What happens |
| --- | --- |
| **Emergency Stop before the helper has the job** | Nothing happened. |
| **Emergency Stop after it** | The helper is ended. Studio looks at its handle and says where the item is, or that it is not clear. |
| **Studio crashes** | A helper that already has the job can finish it. After the restart Studio says that it is not clear and whether the old name is still there. It does not try again. |
| **The disk is full** | Moving to the bin needs almost no space. If Windows refuses, the item stays. |

For a folder Windows should move one item, so all or nothing. *To prove.* Until then the text for an
interrupted folder says that a part can be in the bin.

## 3. Undo

You write `undo` or `undo the last action`. Only the **last change** of part 2 counts. The answer always
names what was undone.

| Last change | What undo does | Approval |
| --- | --- | --- |
| Move | Moves it back | **Yes** |
| Rename | Gives the old name back | **Yes** |
| Create folder | Puts the folder into the Recycle Bin, only if it is still empty | **Yes** |
| Copy | Puts the copy into the Recycle Bin | **Yes** |
| Delete | Says how to restore it in the Recycle Bin ([decision 4](#decision-4)) | - |

Undo is itself a move, a rename or a deletion, so it needs an approval like these. Undo of a new folder
or a copy depends on delete. As long as delete stays off, Studio only says where the folder or copy is.

**Only if nothing changed since.** All of this must be the same as directly after the change:

- the file or folder: identity, place, size and both times of change that Windows keeps;
- for a folder: also every entry inside, at most 500, with name, identity, size and times;
- for move and rename: the old folder is the same one, and the old name is free;
- the settings.

If one thing differs, Studio does nothing and gives the reason. This is strict: another program that
only changes a property of the file also ends the undo. In a synchronised folder this can happen soon after
the change, so undo may often be refused there.

**What cannot be undone**

- Anything older than the last change, and an undo itself.
- Everything from before a restart of Studio or a change of the settings. The notes for undo are only in
  memory, like the permissions of part 1.
- A change with the result "not clear".
- Opening, searching, lock, sleep and WhatsApp. They also do not count as "the last change".
- What other programs or a cloud service did after the change.
- A file that the Recycle Bin no longer has.

**Interrupted halfway:** undo is a move, a rename or a deletion, so the tables above apply. The note is
used up at the marked moment. If you reject the approval, or it runs out, nothing was done and you can
write `undo` again. After a failed or unclear undo there is no second try.

## 4. WhatsApp

**Built (2026-12-31), but only with a simulated Windows.** WhatsApp was never opened. What the app does with the link is
still *to prove*.

| You write | What happens | Approval |
| --- | --- | --- |
| `whatsapp Sara: I am ten minutes late` | Studio shows the person, the number and the text. After the approval WhatsApp opens the chat with this text in the box. | **Always** ([decision 6](#decision-6)) |
| `message Sara on WhatsApp: are you home?` | The same | **Always** |

**Before the approval nothing is opened**, not even WhatsApp itself. The approval shows the name from
Settings, the full number and the exact text. All three are part of the fingerprint, and they are checked
again directly before the link is opened.

**Studio never sends.** It opens one link. It has no function for a key, a click or a send button. The
owner reads the name and the text in WhatsApp and presses Send there.

- **Who:** a new list in Settings with a name and a phone number, up to 20. The number has a plus sign, the country
  code and 8 to 15 digits in total. Settings takes out spaces and hyphens and guesses nothing else. Studio reads no
  contacts from WhatsApp or Windows. An unknown name or a typed number is refused.
- **Text:** everything after the first colon, exactly as typed, also `?`, `please` and `and`. This is new,
  because part 1 cuts these at the end. Only spaces at the very beginning and end fall away. One line. The whole command
  has at most 300 characters and the finished link 2,000. In other scripts and with emoji a character needs up to 12
  places in the link, so there the text must be shorter.
- **Not sent to the chat:** a line in one of the forms above, but with an unknown name or refused text, gets an answer. It
  does not go to a model by itself, also while only this switch is off. Exceptions: the first word after `whatsapp` shows that the line is about the program,
  such as `web`, `group`, `for` or `is`, and nobody in the list has this name; or the sentence has another form, such as
  `tell Sara on whatsapp ...` or `whatsapp Sara hi` without a colon. These are ordinary chat. With all switches off, Studio looks at
  no line at all, as in part 1.
- **Refused:** quotes and hidden characters, as in part 1, and characters that nobody can see, such as blank letters. Some emoji contain hidden characters. Text that
  looks like a password or card number is refused too.
- **The link:** the Studio app uses `whatsapp://send?phone=...&text=...` ([decision 5](#decision-5)). Only
  the name, the number and the text come from the owner. Every character of the text except letters, digits and `-._~` is
  encoded, so no text can add a second value. The helper accepts no other form of link.
- **The program:** directly before opening, the helper asks Windows for the program of `whatsapp:` links. All of this must
  be true, or it refuses: it is exactly the app `5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App`; it is started as a package and
  has no classic command; and its installed package came from the Microsoft Store.
- **It has its own switch.**

**What can go wrong**

| Case | Handling |
| --- | --- |
| WhatsApp is missing | Refused: "I could not make sure that the WhatsApp app ... is the program for this link" |
| WhatsApp is not signed in | WhatsApp shows its sign-in. Studio cannot see that. |
| Another program has taken over `whatsapp:` links | Refused in the same way. The questions to Windows were tried on the laptop used for development, read only: Windows named the app from the Store. A refusal was tested with simulated answers. |
| A program changes this between the check and the opening | A very short moment remains, because Windows itself starts the app. Only a program with the owner's own rights could use it. Such a program can already do everything that the owner can. |
| WhatsApp renames its app or comes as a classic program | Refused until Studio is changed. |
| The number is wrong | The owner sees it in the approval, and the chat before pressing Send. |
| There is already a draft in this chat | It may be replaced. *To prove.* |
| Opening the chat | It can mark messages as read and show the owner as online. Settings says so once. |
| Privacy | The number and the text are stored in Studio's task list on this laptop, like a search text. No model sees them. |

The result is only "Windows accepted it: open the chat with Sara". Studio does not know whether the
chat opened or whether the message was sent, and never says so.

**Interrupted halfway:** if the approval is rejected or runs out, nothing opens. Emergency Stop or a crash before the helper has the job: nothing happened. After
it: "not clear", and WhatsApp can still open. Nothing is sent in any case. A full disk makes no
difference if Studio can write its own record. If it cannot, nothing starts.

## 5. Overview

| Action | Example | Risk | Approval | Undo |
| --- | --- | --- | --- | --- |
| Create folder | `create folder 2027 in Work` | R3 | Always | Bin, with approval |
| Copy | `copy report.pdf to Archive` | R3 | Always | Bin, with approval |
| Move | `move report.pdf to Archive` | R3 | Always | Yes, with approval |
| Rename | `rename a.pdf to b.pdf` | R3 | Always | Yes, with approval |
| Delete (not built) | `delete a.pdf` | R3 | Always | By the owner, in the bin |
| Undo | `undo` | R3 | Always | No |
| WhatsApp | `whatsapp Sara: hello` | R3 | Always | No |

An older move or rename is reversed with a second move or rename.

**About the risk level.** [ADR-0005](../adr/0005-policy-approval-and-safe-execution.md) calls a reversible
local change R2, and the policy refuses R2 for everything. That stays. The owner decided to handle these
changes as R3 until they are proved in real use. So `policy.py` and `approvals.py` are unchanged. The
reason is in [ADR-0019](../adr/0019-typed-file-changes.md).

## 6. Reused and new

**Reused**

| From part 1 | For |
| --- | --- |
| [words.py](../../src/ai_assistant/computer/words.py) | Cleaning, polite words, slips, "one at a time", "which one", refusals |
| [control.py](../../src/ai_assistant/computer/control.py) | One-use permission, the marked moment (`_Run.claim`), no second run, unclear results, audit |
| [files.py](../../src/ai_assistant/computer/files.py) | Allowed folders, folders that are too wide, file types |
| [settings.py](../../src/ai_assistant/computer/settings.py) | Safe reading and writing. A damaged file means everything is off. |
| [windows.py](../../src/ai_assistant/computer/windows.py), [helper.py](../../src/ai_assistant/computer/helper.py) | One helper for one job, for the Recycle Bin and WhatsApp |
| [windows_path.py](../../src/ai_assistant/tools/windows_path.py) | Identities, and the way to open folders step by step without links. **Correction (2027-01-01):** this file *was* changed, by part 1 (`hold`, for opening named files) and by `638c752` (holding a listed folder itself). Part 2 does not change it. The tools that read for a model got no new right: [ADR-0019](../adr/0019-typed-file-changes.md#how-a-change-is-made) explains it, and a test checks it. |
| [policy.py](../../src/ai_assistant/tools/policy.py), [approvals.py](../../src/ai_assistant/tools/approvals.py), [executor.py](../../src/ai_assistant/runtime/executor.py), [worker.py](../../src/ai_assistant/runtime/worker.py) | Unchanged. The worker already refuses a plan with any `computer` tool. |
| [computer_routes.py](../../src/ai_assistant/api/computer_routes.py) | The same four routes. No new route. |

**New or changed**

| Where | What |
| --- | --- |
| [changes.py](../../src/ai_assistant/computer/changes.py) (new) | Create folder, move, rename and copy, through its own held handles, and the list of a folder. It is separate, so that the path guard of the tools for a model gets no function that writes. |
| `control.py`, `_Last` | The note about the last change, and the comparison. It is small, so it has no own file. |
| `contracts.py` | Tools for the actions in section 5, new results such as `moved` and `recycled`, own time limits |
| `control.py` | A refusal by Windows after the marked moment is stored as "refused" with its reason, not as "not clear". A copy has its own time limit. The same for what was seen after a stop. The look after a crash. |
| `words.py` | The new sentences. Text after the colon stays exact. |
| `settings.py`, `computer_routes.py` | The switch for changes, the tick for each folder, the switch for WhatsApp and the list of people. The switch for delete comes with delete, so that no switch exists that does nothing. |
| `addresses.py` | The one place that builds the WhatsApp link |
| `helper.py`, `windows.py` | One new job: `chat`. Not built: `recycle`. A job could then also carry the identity of the item. The Recycle Bin part must use only the standard library, because the helper has no packages. |
| Angular: Settings page, [approval dialog](../../frontend/src/app/shared/components/approval-dialog/approval-dialog.component.html) | The switches, the tick, the people, and the change or message in plain words above the complete data. Later: the list of names for delete. |

**Why the core does the file changes itself.** The helper cannot use the held handles of the core, and it
would have to check everything a second time. A change inside one drive is one short call. If such a call
hangs, Studio closes all execution until it is started again, as in part 1 when a helper does not end.

**Settings file.** An existing file works as before. New switches and ticks are off. A file that was saved
with part 2 is unknown to an older Studio, which then switches everything off.

No new package and no database change.

**Documents that must change later, not now:** ADR-0019 lists the lines. Each needs the owner's yes.

## 7. Build steps

**Steps 1 to 7, 10 and 11 are built (2026-12-31).** Steps 8 and 9 are not started.

Each step is one small change with its tests written first. All switches stay off, and a step can be
accepted alone. After each step the existing tests of part 1 must pass, except the one text for
`delete everything`.

**All tests use a temporary folder** (`tmp_path`). The Recycle Bin is simulated by a second temporary
folder and WhatsApp by a list of links. No test touches the real bin or starts WhatsApp. The real adapter
already refuses to exist in a test.

| # | Step | Tests |
| --- | --- | --- |
| 1 | **Proof in a temporary folder.** The Windows calls for create, "do not replace", move and rename with held folders, and the unfinished copy. | Existing name stays byte for byte. Two programs at the same moment. A test process is ended during a copy, and the unfinished file is gone. The internet mark is kept. A folder with something open inside. |
| 2 | **Settings.** The switch for changes and the tick | Off by default. Old file works. Damaged file means off. An unchanged folder line takes a new tick. |
| 3 | **Words.** All sentences, no action yet | At least half are not commands. `to`, `in` and `and` in names. No slips for `delete`. Copy, undo, delete and WhatsApp say "not available yet". |
| 4 | **Create folder** | Approval bound to the exact action. R2 stays refused for everything. A model, a plan and the phone are refused. Folder exists: "Not done", not "unclear". Stop before and after the marked moment. Restart. Same request twice. |
| 5 | **Rename and move** | Each limit of section 1. Name exists and file in use: "Not done", also after a stop. Links, exchanged file, other drive, nested allowed folder, Studio's own folder. |
| 6 | **Copy** | Stop at the first, a middle and the last part. Simulated full disk, before and in the middle. Changed source. Too large. Too slow. |
| 7 | **Undo of move and rename** | Works once. Each thing of section 3 changed alone means no. Old name taken. After restart and after a settings change. |
| 8 | **First a proof** that an exchanged or not approved item can never go to the bin, and nothing is deleted for good. If it fails, steps 8 and 9 are not built. Then delete with the simulated bin, the list in the approval, undo of create and copy | 100 names and 101. Longest list. New file after the approval. Another file under the same name at the last moment. Rejected, expired, stopped, helper ended. Bin not possible means the file is still there. Names are shown as text only (Angular). |
| 9 | **Real helper job for the bin** | Wrong jobs do nothing. Then the checks below, by the owner. |
| 10 | **WhatsApp**, with its switch and the list of people | Nothing opens before the approval, or after a rejection. Person, number and text are bound. Exact text after the colon. Wrong numbers. Exact link for `&`, `?`, `%`, `#` and other scripts. No second value can be put into the link. Unknown person. Secret text. Nothing in the code sends. |
| 11 | **Browser test and documents** | Settings with all switches, ticks and people, the approvals for copy, undo and WhatsApp, and refusals, in real Chrome with simulated Windows. The list of names comes with step 8. |

**Checks by the owner on the laptop:** the one list is in
[COMPUTER_CONTROL.md](COMPUTER_CONTROL.md#checklist-for-the-personal-laptop). If delete is ever built, these come
in addition:

| Check | Expected |
| --- | --- |
| Delete one test file and one test folder. Restore both. | Both were in the bin, complete. |
| Turn the bin off for the drive in Windows and delete a test file. | Refused. The file is still there. Turn the bin on again. |

Steps 1 to 7 need no real Recycle Bin and no WhatsApp. If a proof for 9 or 10 fails, they still stand.

## 8. Decisions of the owner

Decided on 2026-12-31: **1B 2A 3A 4A 5A 6B**. The options are kept for the record. In decisions 1 and 6 the
owner chose the stricter answer.

### Decision 1

**Decided: B. Yes, each time, as R3. The policy stays as it is.**

**Must you approve create, copy, move and rename?**

- **A. No.** Your typed words are enough. Nothing is replaced, and a move or rename can be undone.
  Needs the one change in `policy.py` for R2.
- **B. Yes, each time.** No change of the policy. One more click for each action.
- **C. Only for move.** Needs the same change as A.

Recommendation was: A.

### Decision 2

**Decided: A. Only folders with the extra tick.**

**Which folders may be changed?**

- **A. Only folders with an extra tick in Settings, off at first.** Folders that you added only for
  opening stay safe.
- **B. All folders in Settings**, as soon as the switch is on.

Recommendation was: A.

### Decision 3

**Decided: A. Create, move, rename and delete, but not copy.**

**What can be done with whole folders?**

- **A. Create, move, rename and delete, but not copy.** A copy of a folder has many steps and can stop
  in the middle.
- **B. Also copy**, with at most 100 files. Needs its own build step and rules for a half copy.
- **C. Only create.** Everything else is only for single files.

Recommendation was: A.

### Decision 4

**Decided: A. The owner restores it in the Recycle Bin.**

**How is a deletion undone?**

- **A. You restore it in the Recycle Bin.** `undo` tells you the name and the old place.
- **B. Studio restores it.** Needs one more helper job and more proof, because Windows must find exactly
  this item in the bin.

Recommendation was: A now, and B later if you miss it.

### Decision 5

**Decided: A. The WhatsApp app. If the proof fails, a new question.**

**How is WhatsApp opened?**

- **A. The WhatsApp app**, with a `whatsapp:` link. The text goes straight to the app. I found no official
  description of this link for Windows, so it must be proved on your laptop.
- **B. The browser**, with a `wa.me` link. WhatsApp describes it [[2]](#sources). But the text and the
  number are in a web address, so they reach WhatsApp's website and your browser history **before** you
  press Send.
- **C. Leave WhatsApp out** for now.

Recommendation was: A. If the proof fails, C and a new question to you. Never B by itself.

### Decision 6

**Decided: B. Yes. Studio shows the person, the number and the text first.**

**Must you approve before WhatsApp opens?**

- **A. No.** You press Send in WhatsApp, and that is the approval of the message. This is how I read the
  rule in `AGENTS.md` about messages to other people.
- **B. Yes.** Studio shows the person, the number and the text first. Then you check it twice.

Recommendation was: A.

## Sources

1. Electron, "Fixing MoveItemToTrash behavior in Windows":
   <https://ayakael.net/mirrors/electron/commit/4ff5ce4d6d4b8104c1dfca2b95f15ab847a2a3ed>. Microsoft,
   `PreDeleteItem`:
   <https://learn.microsoft.com/en-us/windows/win32/api/shobjidl_core/nf-shobjidl_core-ifileoperationprogresssink-predeleteitem>
2. WhatsApp, "How to use click to chat": <https://faq.whatsapp.com/5913398998672934/>
