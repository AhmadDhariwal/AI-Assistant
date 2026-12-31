# Computer control

Part 1 opens, searches, locks and sleeps. Part 2 creates folders, renames, moves and copies files, and undoes the last move or
rename. It is [below](#part-2-change-files-and-folders).

Decision and risks: [ADR-0018](../adr/0018-typed-computer-actions.md) (proposed). Everything was
tested with simulated Windows actions. No real program, website or file was opened, and the laptop was
never locked or suspended.

## How to switch it on

1. Start Studio and sign in in the browser on the laptop.
2. Open **Settings** and find **Computer control**.
3. Add what you want to allow: websites, programs with their full path, and single folders.
   - **Search address** of a website, if you want to search it. Open a search there, copy the address
     and put `{text}` in place of your words: `https://en.wikipedia.org/w/index.php?search={text}`. It
     needs the same host as the website. YouTube and Google get theirs if you leave it empty.
   - **Short names** of a website or program, up to 5, with commas between them: `yt, tube`.
   - To change a line, remove it and add it again.
4. Turn on **Open websites, programs and files**, **Lock the laptop and put it to sleep**, or both.

To switch everything off, turn all three switches off: open, lock and sleep, and the one for changes of
[part 2](#part-2-change-files-and-folders). To forget everything, stop Studio and delete
`data/computer-control.json`.

## What you can write

| You write | What happens |
| --- | --- |
| `open YouTube`, `open yt` | Opens a website from your list by its name or short name |
| `can you open YouTube please?` | The same as `open YouTube` |
| `search YouTube for lofi music`, `search for cats on Google` | Opens the search page. Works for each website with a search address. |
| `open Notepad`, `start Notepad` | Starts a program from your list |
| `open report.pdf`, `open Invoices/2024/tax.xlsx` | Opens a file from an allowed folder |
| `lock the laptop` | Locks it |
| `open docs.python.org` | Shows the full address and asks for approval |
| `put the laptop to sleep` | Shows what still waits and asks for approval |

- Only what you **type** counts. Pasted text cannot begin a command. A pasted address after a typed
  `open` works. A draft that Studio filled in, for example from a plan, does not count, also after you
  change it. Empty the box and type the command.
- A small slip in the command word is fine (`opne youtube`). A name must be exact.
- Two matches: Studio asks which one. Several commands: it asks for one at a time.
- These polite words may stand before a command: `hey`, `please`, `can you`, `could you`, `would you`,
  and `please` also at the end. With one of them before it, a `?` at the end is fine.
- Other questions, quotes, code and longer sentences stay ordinary chat. `open YouTube?` and
  `how do I open YouTube?` are questions. After `can you`, an unknown name is one too, so
  `can you open bank accounts?` goes to the chat and not to a help text. The same is true if you ask
  for more than a search page: `can you search Google for flights and tell me the cheapest?`
- The mode **Conversation** never looks for commands. Use it if Studio takes a normal sentence for one.
- If Studio gave no answer, leave the line in the box and send it again within two minutes. You see the
  result, and it does not run twice. Typed again in an empty box, it is a new command.
- The result is one line in the chat. It is not stored in the chat and no model sees it. The task and
  its audit are under **Tasks**.

## Limits

- Files: `pdf txt md csv docx xlsx pptx odt ods odp rtf jpg jpeg png gif bmp webp tif tiff heic mp3
  wav m4a flac ogg aac mp4 mkv mov avi webm m4v`. Not the old formats `doc`, `xls` and `ppt`, because
  they can hold macros.
- Source and settings files, such as `json`, `log` or `rs`, are not opened. For a website with such an
  ending, write `open website docs.rs`.
- File names need plain letters, digits, spaces, dots, hyphens and underscores. `report (1).pdf` and
  names in other scripts are refused, because the existing path rule is reused unchanged. Names that
  look like keys or secrets are refused too.
- A file without its folder is found only directly in an allowed folder, not deeper.
- Programs need a window and must be an `.exe` on a local NTFS drive. Store apps without such a file
  cannot be added. **After an update of a program, remove it and add it again.**
- Folders: choose single folders, also inside Documents, Desktop or Downloads. Refused are a whole
  drive, your user folder, all of Documents, Desktop or Downloads, a folder that contains one of
  these, and everything below Windows, Program Files, ProgramData or AppData. A folder that is a link
  is refused, which includes some synchronised folders.
- If you added all of Documents, Desktop or Downloads before, the line stays in the list, but
  nothing in it opens. Remove it and add single folders.
- Sleep is refused while Studio works on a task, chat answer, search, plan or coding run, including the
  tests of a coding run. **Studio cannot see a test or program that you started outside of it.**
- Emergency Stop ends a waiting action. After Windows has the job, it cannot be taken back. Studio
  then says that the result is not clear.
- One computer action at a time. Studio must not run as administrator.
- The old page (`--ui-frontend legacy`) has no computer control. The phone cannot use it.

## Tests

| File | What it proves |
| --- | --- |
| [test_computer_words.py](../../tests/unit/test_computer_words.py) | The parser and safe addresses. About half of the sentences are not commands. |
| [test_computer_control.py](../../tests/integration/test_computer_control.py) | Each action: success, refusal, time limit, Emergency Stop before and during it, also while a large program is read, twice, restart. Exchanged files, links, settings, who may ask, the switch, and that no test reaches the real adapter. |
| [test_computer_names.py](../../tests/unit/test_computer_names.py) | Polite forms and real questions, search addresses, short names, an older settings file, folders that are too wide |
| [test_computer_lists.py](../../tests/integration/test_computer_lists.py) | The same through the real routes, and that polite words do not skip an approval |
| [test_computer_phone.py](../../tests/integration/test_computer_phone.py) | Refusal from the phone at Stages 2 to 6 |
| [test_computer_browser.py](../../tests/integration/test_computer_browser.py) | Settings and chat in real Chrome with the strict policy. Opt-in: build the page, then set `P104_RUN_BROWSER_FIXTURE=1`. |

Run the Angular tests from a path with the real capital letters (`C:\Users\...`). From `c:\...` Vitest
cannot find its runner.

## Checks for the personal laptop

All **NOT RUN**.

| # | Check | Expected |
| --- | --- | --- |
| 1 | Start Studio normally. Look at Settings. | Both switches are off, and `open YouTube` is ordinary chat |
| 2 | Turn "open" on. Write `open YouTube`. | The default browser opens it once |
| 3 | Write `search YouTube for a & b`. | The search page shows exactly `a & b` |
| 4 | Add Notepad. Write `open Notepad`, then stop Studio. | It starts once and stays open |
| 5 | Add one folder inside Documents. Write `open` and the name of a PDF in it. | It opens in the usual program |
| 6 | Turn "power" on. Write `lock the laptop`. | It locks. After sign-in the chat says "The laptop was locked." |
| 7 | Write `put the laptop to sleep`. Reject once, approve once. | Nothing, then sleep. After waking, one clear line and no second sleep. |
| 8 | Write `open docs.python.org`. | The approval shows the full address. Nothing opens before you approve. |
| 9 | Press Emergency Stop. Write `lock the laptop` after reset. | Nothing starts during the stop, and it works after the reset |
| 10 | With the phone signed in, create the task `lock the laptop`. | The laptop stays unlocked |
| 11 | Write `can you open YouTube please?`, then `how do I open YouTube?`. | It opens once. The question gets a chat answer. |
| 12 | Add Wikipedia with a search address and the short name `wiki`. Write `search wiki for a & b`. | The search page shows exactly `a & b` |
| 13 | Try to add your whole Documents folder. | It is refused with a clear text |

## Part 2: change files and folders

Decision and risks: [ADR-0019](../adr/0019-typed-file-changes.md) (proposed). Design with all limits:
[PART_2_DESIGN.md](PART_2_DESIGN.md). Tested only with files in a temporary folder.

**Switch it on:** in **Settings**, **Computer control**, turn on **Create folders, move or rename files and
folders, copy files, and undo a move or rename**. Then set the tick **May be changed** at each folder in which this is allowed. Both are off at first. A
folder without the tick can still be opened. If one folder of the list is inside another, the tick of the nearest
one counts.

| You write | What happens after your approval |
| --- | --- |
| `create folder 2027 in Work`, `create folder Work/2027` | A new empty folder |
| `rename report.pdf to final.pdf`, `rename folder Drafts to Old` | A new name in the same folder |
| `move report.pdf to Archive`, `move Work/Drafts to Archive/2026` | The file or folder is in the other folder |
| `copy report.pdf to Archive` | A second file with the same name, date and internet mark |
| `undo`, `undo the last action` | The last move or rename is taken back |
| `delete ...`, `whatsapp Sara: ...` | Nothing. Studio says "not available yet". |

- **Every change asks for your approval.** It shows the full old and new path. It works once and for 5 minutes.
- **Nothing is ever replaced.** If the name exists, nothing happens.
- A place begins with the name of a folder from Settings. It must exist already.
- Write only the command. With more words after a new name, such as `and tell me when done`, nothing happens.
- **Copy:** one file up to 2 GB, in at most 120 seconds. 1 GB must stay free. It may come from any folder in the list. The
  file gets its name only when it is complete. After a crash a file `studio-unfinished-....part` can stay. Studio names it
  and does not delete it.
- A file that Windows encrypted is not copied. A copy gets the permissions of its new folder.
- **Undo:** only the last successful move or rename, with a new approval. Not after a restart or a change of the settings,
  and not if anything about it changed. For a new folder or a copy, `undo` only says where it is.
- If something new comes into a folder while it is moved, it moves too. Studio tells you.
- Refused: another file ending, another drive, links, files that are only in the cloud, folders with more than 500 things
  or a private name such as `.env` or `.git` inside, a folder from your list itself, and everything of Studio.
- A file that is open in another program is not changed. Close it and ask again.
- If the result is not clear, for example after a crash, Studio looks which name exists and tells you. It does not try
  again.

| Test file | What it proves |
| --- | --- |
| [test_computer_proofs.py](../../tests/integration/test_computer_proofs.py) | What Windows really does: nothing replaced, held folders, two programs at once, the unfinished copy |
| [test_computer_change_words.py](../../tests/unit/test_computer_change_words.py) | The sentences, the switch and the tick |
| [test_computer_changes.py](../../tests/integration/test_computer_changes.py) | The three actions with real files: approval, limits, Emergency Stop, restart, two requests at once |
| [test_computer_copy.py](../../tests/integration/test_computer_copy.py) | Copy: limits, full disk, Emergency Stop at each stage, Studio ended while it copies |
| [test_computer_undo.py](../../tests/integration/test_computer_undo.py) | Undo and each reason against it, and something new inside a moved folder |
| [test_computer_change_phone.py](../../tests/integration/test_computer_change_phone.py) | Refusal from the phone at Stages 4 to 6 |

**Checks for the personal laptop.** Use a new folder with test files only. All **NOT RUN**.

| # | Check | Expected |
| --- | --- | --- |
| 14 | Look at Settings after the update. | The new switch and all ticks are off. Part 1 works as before. |
| 15 | Turn the switch on, but set no tick. Write `create folder Test in Work`. | Refused, with a text about the tick |
| 16 | Set the tick. Write it again. Reject once, approve once. | Nothing, then the folder is there |
| 17 | Rename a test file, then move it. Look in Explorer. | Name, place and content are right |
| 18 | Move a file to a folder that has this name. | Refused. Both files are the same as before. |
| 19 | Open a test file in Word. Write a move for it. | Refused: another program is using it |
| 20 | Ask for a move. Change the file before you approve. | Not done, with the reason |
| 21 | Press Emergency Stop while an approval waits. | Nothing happens. After the reset it must be asked again. |
| 22 | Do one move in a folder that OneDrive synchronises, if you use one. | It works or is refused clearly. Write down which. |
| 23 | Write `delete` and the name of a test file. | "Not available yet". The file is still there. |
| 24 | Download a document, copy it, and open the copy in Word. | Name, date and content are right. Word shows the protected view. |
| 25 | Copy a file of 1 GB. Press Emergency Stop in the middle. | No copy and no `.part` file |
| 26 | Copy a file of almost 2 GB. | It is complete, or "longer than 120 seconds" and no copy |
| 27 | Move a file and write `undo`. Reject once, approve once. | Nothing, then it is back |
| 28 | Move a file, change it, then write `undo`. | Refused with the reason |
| 29 | Move a file, start Studio again, then write `undo`. | Refused with the reason |
| 30 | Do 27 in a folder that OneDrive synchronises, if you use one. | It works or is refused clearly. Write down which. |
