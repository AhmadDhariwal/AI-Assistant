# ADR 0019 — Typed changes of files and folders, and WhatsApp

**Status: PROPOSED (2026-12-31).** Not accepted by the owner. It builds on
[ADR-0018](0018-typed-computer-actions.md) and is not merged before it. The design with all limits is in
[PART_2_DESIGN.md](../computer-control/PART_2_DESIGN.md).

## Context

With part 1 Studio opens files that the owner names. The owner also wants to type "move report.pdf to
Archive". A change can lose work if it replaces something, hits the wrong file or is done twice.

## Decision

The owner decided on 2026-12-31: **1B 2A 3A 4A 5A 6B.**

| # | Question | Decision |
| --- | --- | --- |
| 1 | Approval for create, copy, move, rename | Yes, each time |
| 2 | Which folders | Only folders with their own tick "May be changed" |
| 3 | Whole folders | Create, move, rename and delete, but not copy |
| 4 | Undo of a deletion | The owner restores it in the Recycle Bin |
| 5 | WhatsApp | The app, not the browser |
| 6 | Approval before WhatsApp opens | Yes, with the person, the number and the text |

Built now: `computer_create_folder`, `computer_move`, `computer_rename`, `computer_copy`, `computer_undo` and
`computer_whatsapp`. Delete is only designed. Its command says "not available yet".

Changes of files were tested with real files in a temporary folder. WhatsApp was tested only with a simulated Windows and
was never opened. The checks on the personal laptop are all NOT RUN
([list](../computer-control/COMPUTER_CONTROL.md#checklist-for-the-personal-laptop)).

### Why R3 and not R2

[ADR-0005](0005-policy-approval-and-safe-execution.md) calls a reversible local change R2, and the policy
refuses R2 for everything. These actions are reversible. They are handled as **R3 until they are
proved in real use**, because this is new code that changes the owner's real files.

- It is stricter than R2: each action needs its own approval, which works once.
- It follows `computer_open_address`, `computer_sleep` and `fixture.set_indicator_on`
  ([ADR-0007](0007-windows-interactive-execution-and-local-voice.md)).
- `policy.py` and `approvals.py` are unchanged. R2 stays refused for everything.
- A later step to R2 needs a new decision of the owner and a change of the policy.

### What the approval binds

The operation, the full old and new path, the identity of the item and of both folders, size, times, the
number of things inside a folder, one fingerprint of all of them, and the expiry (5 minutes). Directly before
the change everything is read again. One difference means "Not done".

### How a change is made

1. The core opens the folders on the way one by one and holds them. No link is followed. It opens the item with the
   right to give it a new name. Meanwhile no other program can exchange any of them.
2. Under the execution lock it checks Emergency Stop, the task, the settings and once more the expiry, and marks the
   moment after which the change may happen.
3. One Windows call makes the change from the held folder, with "do not replace". Windows refuses if the name exists,
   also if it appeared in the last moment.
4. The item's own handle says where it is now. A refusal by Windows is "Not done". Anything else that is not
   clear counts as possibly done and is never repeated.

The core does this itself, and not the helper of ADR-0018, because the held folders cannot be given to
another process without checking everything twice. The code that changes something is separate, in
[changes.py](../../src/ai_assistant/computer/changes.py).

**Correction (2027-01-01):** an earlier version said that
[windows_path.py](../../src/ai_assistant/tools/windows_path.py) is unchanged. That was wrong. Computer Control
changed it twice:

- `c502ad9` (part 1) added `hold`, used only by [files.py](../../src/ai_assistant/computer/files.py) to open what the
  owner names. It finds the stored spelling of each name in any letter case and keeps every part of the path open,
  so nothing can be swapped before the file opens. It may allow other programs to write the file, and it may accept
  a file with a hard link. For this, `_child` got two options (`share`, `linked`) and `_inspect` one (`linked`). Their defaults are the old behaviour,
  and the name check of `_root` moved into `_unsafe`, unchanged.
- `638c752` lets `hold` keep a listed folder itself, so that "open Documents" works.

**The tools that read for a model got no new right.** `read`, `list`, `_target`, `_drive`, `verify_read` and
`verify_list` are unchanged in the code, and they use the old defaults: read access only, read sharing, no hard link.
The access of every handle, also in `hold`, is still read only. Only `computer/` uses the new parts.
[test_windows_tool_paths.py](../../tests/integration/test_windows_tool_paths.py) checks this
(`test_read_tools_never_use_the_computer_holding_options`), next to the existing tests for links, hard links and
renames.

### Copy

The source is held, so nobody can write to it. The bytes go into `studio-unfinished-<number>.part` in the target folder,
which Windows removes by itself if Studio ends. The internet mark and the date are kept. After the last byte Studio
checks the length and writes everything to the disk. Only then comes the marked moment: Studio takes the
automatic removal back and gives the final name in one more call, never replacing anything. If Studio ends exactly
between these two calls, the `.part` file stays. Studio names it and does not delete it.

The approval must be valid when the copy begins. The copy then has 120 seconds of its own.

A file that Windows encrypted (EFS) is not copied, because the copy would not be encrypted. A copy gets the permissions of
the target folder.

### Undo

Only the last successful move or rename, with a new approval. Studio keeps the identity, size, times and place directly
after the change, only in memory. One difference, a restart or a changed setting means "no". The note is used up at the
marked moment. For a new folder or a copy Studio only says where it is and deletes nothing.

### Something new inside a folder

The owner accepts (2026-12-31) that something added to a folder in the last moment moves with it. Studio looks at the
folder again afterwards. If something new is inside, the result says so.

### WhatsApp

```text
typed words -> person from Settings -> approval (name, full number, exact text) -> helper checks the app -> one link
```

- **Studio never sends.** It opens one chat with a text in the box. The owner presses Send in WhatsApp. No code for a
  key, a click or a window message exists.
- **R3.** Name, number and text are bound. Directly before opening, Studio reads the settings again under the execution
  lock. If the switch, the person or the number changed, nothing opens.
- **One form of link:** `whatsapp://send?phone=<digits>&text=<encoded>`. The core builds it from the approved person and
  text. The helper checks the form again. No web address is ever used.
- **The right program:** the helper refuses unless Windows names exactly the WhatsApp app, without a classic command,
  and its package came from the Microsoft Store.
- **The result** is only "Windows accepted it". Studio cannot see the chat and never says that a message was sent.
- **People** are a list that the owner writes, up to 20. Studio reads no contacts. The number is written in full with a plus
  sign, and nothing is guessed.
- Its own switch, off by default.

### Settings

One more switch, "change", and one tick for each folder, all off. The right to open a folder is not the right
to change it. If one listed folder is inside another, the nearest one decides, also
if it was renamed since. A file from part 1 works as before. A file saved with part 2 is unknown to an older Studio,
which then switches everything off.

### Protected places

Nothing is changed that is, contains or lies in Studio's program, data, workspace, credential, model or temporary
folder. The
same is true for places below a folder that Windows uses for itself, such as `Windows` or `AppData`. This is
checked with the real place that Windows reports, and not only with the written path.

## Workspace rules

The rules of [ADR-0004](0004-workspace-security-boundary.md) for all other tools do not change. These lines
do not name the new exception yet and must change **later**, with the owner's yes. They were not edited:

| File | Line | Must say later |
| --- | --- | --- |
| [Charter](../00_PROJECT_CHARTER.md) | 17, 29, 30 | As in ADR-0018, and also the changes of this ADR in folders with the tick |
| Charter | 20 | "Destructive actions" stay out of scope. Only if delete is ever built: the Recycle Bin as an exception |
| ADR-0004 | 16, 17, 25 | As in ADR-0018, and also the changes of this ADR |
| [ADR-0005](0005-policy-approval-and-safe-execution.md) | "Authority" | These R2 changes are handled as R3 |
| [Security model](../04_SECURITY_AND_THREAT_MODEL.md) | "Writes remain disabled" | Refer to this ADR for its changes |

## Rules for what is not built

- **Delete:** never permanently, and never an item that was exchanged or not approved. The Windows shell takes
  a path and not a handle, so this is an open problem. If it cannot be guaranteed, delete stays off.

## Risks that remain

| Risk | Handling |
| --- | --- |
| The owner approves the wrong change. | The full paths are shown. A second move or rename brings it back. |
| More words after a new name can be read as part of it. | Common ones are refused. The approval shows the full name. |
| A program expects the file in its old place. | Not known to Studio. |
| A synchronised folder carries the change to the cloud and other devices. | Said in Settings. |
| A moved file keeps its old Windows permissions. | Written in the design. |
| Something is added inside a folder between the last look and the move. | It moves with the folder, and Studio says so afterwards. Nothing is lost or replaced. |
| After a crash the result is not known. | Studio looks which name exists, says it, and repeats nothing. |
| The owner approves a wrong number. | The full number is in the approval, and WhatsApp shows the chat before Send. |
| WhatsApp ignores the link, changes the text or replaces a draft. | Not known. No official description of this link for Windows was found. Must be proved on the personal laptop. |
| Opening a chat marks messages as read or shows the owner as online. | Said in Settings. |
| The number and the text stay in Studio's task list. | Said in Settings. No model and no phone view gets them. |
| Another program takes the link between the check and the opening. | A very short moment. It needs the owner's own rights. |
| A Windows call hangs. | During the change: Studio closes all execution until it is started again. During a check: only further changes are refused until then. |

## Alternatives not chosen

- **A `wa.me` link in the browser:** number and text would reach a website and the browser history before the owner
  presses Send.
- **Pressing Send for the owner:** needs control of keys or the mouse, and would make Studio the sender.
- **R2 with a new rule in the policy:** later perhaps, after real use.
- **R1 as in part 1:** R1 means reading in a scope. A change is not that.
- **`os.rename`, `shutil` or the Windows shell:** they start from a path as text, so another program could exchange
  a folder on the way.
