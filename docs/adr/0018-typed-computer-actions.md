# ADR 0018 — Typed computer actions

**Status: PROPOSED (2026-12-30).** Not accepted by the owner. Separate from Phase 4, and not merged
before Phase 4 is accepted. How to use it, its limits and its tests are in
[COMPUTER_CONTROL.md](../computer-control/COMPUTER_CONTROL.md).

## Context

The owner wants to type "open YouTube", "open report.pdf" or "lock the laptop" in the chat, and
Studio does it. Until now Studio could only press one button of its own test window
([ADR-0007](0007-windows-interactive-execution-and-local-voice.md)).

## Decision

```text
owner's typed words -> fixed parser -> one exact action -> policy -> (approval) -> run once -> check -> audit
```

1. **The AI never acts.** A fixed parser reads the words. A model, a plan, `/task`, the tasks API, a
   chat message, a web page or a file has no way to a computer action. The worker refuses every plan
   that names one.
2. **Typed actions only.** Seven tools in the existing registry with the new boundary `computer`.
   There is no shell, no command line, no argument for a program, no mouse and no keyboard.
3. **Default is no.** Two switches, "open" and "power", are off until the owner turns them on in a
   signed-in browser session on the laptop.
4. **No second permission system.** Policy, approvals, executor, worker, Emergency Stop and audit are
   the existing ones. `policy.py` and `approvals.py` are unchanged.

| Tool | Risk | Rule |
| --- | --- | --- |
| `computer_open_site`, `computer_search` | R1 | The site is in the owner's list. A search uses a fixed address with the text encoded. |
| `computer_open_program` | R1 | In the owner's list, by full path, with the same SHA-256 as when it was added |
| `computer_open_file` | R1 | Known type, inside an allowed folder, same file as when the owner asked |
| `computer_lock` | R1 | Typed on the laptop |
| `computer_open_address` | R3 | Public `https` only. Shows the full address. |
| `computer_sleep` | R3 | Shows what still waits and that the phone cannot reach a sleeping laptop |

### Actions without approval

The policy refuses R2 and lets R1 run only with a matching scope and permission. That rule already
fits, so it is used as it is. `ComputerControl.command` creates a permission in memory for one task,
one step and one exact set of arguments. It ends after 59 seconds and is removed when it is used. The
owner's words are the request, and the owner's list is the consent given before. This reads "no
approval" for the lists of programs and folders in the same way as the table of the request does for
websites and lock. R3 is not changed: it needs the same permission and also an approval.

A restart, a changed setting or a phone's sign-in on the task takes the permission away. Nothing is
repeated by itself.

### Who calls Windows

| Candidate | Result |
| --- | --- |
| The core process | It runs in the signed-in session, so Windows would accept the call. But a program that it starts would inherit its nearly empty environment with the local access token, and a call that hangs could not be ended. |
| The desktop agent (ADR-0007) | It lives in a job that ends all its children. A program opened by it would be closed again. |
| **A helper for one action** | **Chosen.** The core starts `computer/helper.py` with the fixed Python program. It has no token, loads the user's own environment, makes one call, writes one line and ends. |

The helper gets its job over a private pipe at the last moment. Before that it does nothing, so
Emergency Stop until then has a clear result. The core holds the execution lock while it hands over
the job. Reading a large program happens before that lock is taken, so Emergency Stop never waits for
it. A check that is still going on after a stop can never hand over its job. The real adapter is created only by the program that owns port 8000, and refuses to exist in
tests and CI.

### What counts as done

| Seen | Text |
| --- | --- |
| Windows took the request, nothing more is known | "Windows accepted it: ..." |
| The started process is the listed program | "Windows started ..." |
| The session is locked | "The laptop was locked." |
| The clock shows that the laptop slept | "The laptop was asleep and is awake again." |
| No clear answer | "It is not clear whether this happened." It is recorded as possibly done. |

### Settings

`data/computer-control.json`, beside the database. There is no migration, because Phase 6 already
plans the next one. A missing file means the defaults, which are off. A damaged, linked, too large or
unknown file means off. Each program is stored with its SHA-256 and each folder with its NTFS
identity.

## What stays forbidden

Storing or typing a Windows password, unlocking the laptop, changing security settings, acting as
administrator, shells, script hosts, installers, console programs, scripts, shortcuts, macro
documents, archives, and every computer action from the phone, whatever the stage.

## Risks that remain

| Risk | Handling |
| --- | --- |
| A document can attack the program that opens it. | Only plain types, no macro types. The program and Windows protect themselves. Studio does not scan files. |
| A `.csv` file can contain formulas. | The spreadsheet program asks. Not checked by Studio. |
| An allowed program loads other files from its folder. | Only the program itself is compared. Add programs from protected folders. |
| A program on the list can be powerful, for example an editor with a terminal. | It gets no argument. The list is the owner's decision. |
| The list of forbidden programs can miss one. | It checks the file name, the original name inside the file, the window type and the administrator request. |
| A website learns the search text. | Said once in Settings. Text that looks like a password or card number is not sent. A secret in other words can be missed. |
| A public address can lead back to the laptop or the local network. | Nothing is looked up. Names known for this, such as `nip.io` and `localtest.me`, are refused. Others are possible, so the full address is shown for approval. |
| Another program with the owner's rights can change the settings file. | Such a program can already do everything that the owner can. |
| A test that is started outside Studio is not known to Studio. | Sleep shows this limit in the document. The owner decides in the approval. |

## Alternatives not chosen

- **R2 with a new rule:** needs a change of the policy, for no gain.
- **An approval for every action:** the owner asked for none after typing the words.
- **A model that understands free sentences:** costs money and makes its text an instruction.
- **`os.startfile` or PowerShell:** no control over environment, time limit or arguments.
