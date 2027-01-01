# Computer control

Part 1 opens, searches, locks and sleeps. Part 2 creates folders, renames, moves and copies files, and undoes the last move or
rename. It is [below](#part-2-change-files-and-folders). It also prepares a [WhatsApp message](#part-2-prepare-a-whatsapp-message).

Decision and risks: [ADR-0018](../adr/0018-typed-computer-actions.md) and [ADR-0019](../adr/0019-typed-file-changes.md),
both proposed.

## What is built, what is simulated, what is open

| Action | Built | How it was tested | Needs the personal laptop |
| --- | --- | --- | --- |
| Open, search, lock, sleep | Yes | **Only simulated.** No website, program or file was opened. | Everything that Windows really does |
| Create folder, rename, move, copy, undo | Yes | **Real files**, only in a temporary folder | OneDrive, a second drive, a file open in Word, a really full disk, almost 2 GB, sleep during a copy |
| WhatsApp | Yes | **Only simulated.** A list of links took the place of Windows. WhatsApp was never opened. Real, but read only: the questions that find out which program belongs to the link. | Whether the app opens the right chat with the exact text, and what happens to a draft |
| Settings, approvals, answers in the chat | Yes | Real Chrome with a new temporary profile and a simulated Windows | A look at them with your own settings |
| Delete, Recycle Bin | **No** | - | - |

## How to switch it on

1. Start Studio and sign in in the browser on the laptop.
2. Open **Settings** and find **Computer control**.
3. Add what you want to allow: websites, programs with their full path, and single folders.
   - **Search address** of a website, if you want to search it. Open a search there, copy the address
     and put `{text}` in place of your words: `https://en.wikipedia.org/w/index.php?search={text}`. It
     needs the same host as the website. YouTube and Google get theirs if you leave it empty.
   - **Short names** of a website or program, up to 5, with commas between them: `yt, tube`.
   - To change a line, remove it and add it again.
4. Turn on **Open websites, programs, folders and files**, **Lock the laptop and put it to sleep**, or both.

To switch everything off, turn all four switches off: open, lock and sleep, and the two for changes and WhatsApp of
part 2. To forget everything, stop Studio and delete
`data/computer-control.json`.

## What you can write

| You write | What happens |
| --- | --- |
| `open YouTube`, `open yt` | Opens a website from your list by its name or short name |
| `can you open YouTube please?` | The same as `open YouTube` |
| `search YouTube for lofi music`, `search for cats on Google` | Opens the search page. Works for each website with a search address. |
| `play lofi on youtube` | Opens the search page on YouTube. You choose the video yourself; nothing is clicked. Without `on <website>`, it stays ordinary chat. |
| `open Notepad`, `start Notepad` | Starts a program from your list |
| `open Work`, `open folder Work`, `open folder Work/2027` | Opens an allowed folder (or a subfolder inside it) in Windows Explorer |
| `open report.pdf`, `open Invoices/2024/tax.xlsx` | Opens a file from an allowed folder |
| `lock the laptop` | Locks it |
| `open docs.python.org` | Shows the full address and asks for approval |
| `put the laptop to sleep` | Shows what still waits and asks for approval |

- Only what you **type** counts. Pasted text cannot begin a command. If Computer Control is on, no model is selected, and the box holds pasted text, Studio says: `Pasted text is not a command. Empty the box and type it.` Pasted text still never runs as a command (if a model is selected, Studio reminds you that pasted text will not run as a computer command and lets ordinary chat continue). While you type in Auto or Action mode with Computer Control on, Studio does not show `Choose a model`. A pasted address after a typed
  `open` works (if you delete `open`, it stops counting as typed). A draft that Studio filled in, for example from a plan, does not count, also after you
  change it. Empty the box and type the command.
- A small slip in the command word is fine (`opne youtube`). A name must be exact.
- Two matches (for example a folder and a website or program with the same name): Studio asks which one. Several commands: it asks for one at a time.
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
| `delete ...` | Nothing. Studio says "not available yet". |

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
| [test_computer_change_phone.py](../../tests/integration/test_computer_change_phone.py) | Refusal from the phone at Stages 4 to 6, also for WhatsApp |
| [test_computer_browser.py](../../tests/integration/test_computer_browser.py) | Switches, ticks, people, approvals and refusals in real Chrome. Opt-in, as in part 1. |

## Part 2: prepare a WhatsApp message

**Studio never sends.** It opens the chat with your text in the box, and you press Send in WhatsApp.

**Switch it on:** in **Settings**, **Computer control**, turn on **Prepare a WhatsApp message**. Then add each person under
**People for WhatsApp** with a name and the full number, such as `+44 7700 900123`. Leave out the 0 that you dial only
inside your country. The switch is off and the list is empty at first. Studio reads no contacts.

| You write | What happens |
| --- | --- |
| `whatsapp Sara: I am ten minutes late` | You see the person, the full number and the exact text. After your approval WhatsApp opens the chat. |
| `message Sara on WhatsApp: are you home?` | The same |

- Nothing opens before the approval, not even WhatsApp. It works once and for 5 minutes.
- The name must be exact. An unknown person or a typed number is refused.
- **Stopped (never sent to chat or a model):** write one of the two forms above, with the colon. If WhatsApp is on and a line looks like a message to a person from your list without the right form — such as `whatsapp Sara I am late`, `whatsapp Sara, I am late`, `message Sara on whatsapp I am late`, `message for Sara on whatsapp: hi`, `send Sara a whatsapp: hi`, `send Sara a message on whatsapp: hi`, `tell Sara on whatsapp I am late`, or `tell Sara I am late on whatsapp` (including with a no-break space or invisible filler in the command words) — Studio stops, opens nothing, creates no task, sends nothing to chat or a model, and replies: `Write a colon after the name: whatsapp Sara: your text`. It never guesses where the text begins.
- **Lines that can still reach ordinary chat (where the chosen model can read them):**
  - Real questions and general lines about WhatsApp (`how do I use whatsapp?`, `whatsapp web: how do I sign in`, `is whatsapp safe?`, `tell me a whatsapp joke`, `send me a whatsapp link`).
  - Anything sent in the mode **Conversation**, or with pasted text at the start of the box.
  - Wrong-form lines when WhatsApp is **off** or when the name is **not in your list** (including a misspelling or a typed number), such as `whatsapp Ali I am late`, `message Ali on whatsapp I am late`, `tell Ali on whatsapp I am late`, or `send Ali a whatsapp: hi`.
  - Lines where the first word after `whatsapp` **or after `message` / `text` in `message ... on whatsapp:`** is about the program (`web`, `business`, `api`, `app`, `desktop`, `beta`, `group`, `groups`, `status`, `backup`, `is`, `for`, `on`, `how`), unless a person in your list has that exact name — for example `whatsapp web: how do I sign in` or `message group on whatsapp: hi`. (`whatsapp for Sara: hi` and `message for Sara on whatsapp: hi` are stopped when `Sara` is in your list.)
  - Lines without the word `whatsapp` (such as `message Sara: hi` or `text Sara: hi`), or free-form sentences that do not start with a recognized WhatsApp phrasing (such as `I need to tell Sara on whatsapp I am late` or `ask Sara on whatsapp if she is coming`).
- The text is everything after the first colon. It is one line without quotes. The whole command has at most 300
  characters. In other scripts and with emoji it must be shorter. Emoji that are put together from several, such as families,
  are refused.
- A text that looks like a password or card number is refused.
- It works only with the WhatsApp app from the Microsoft Store. If another program has these links, or this is not
  certain, nothing opens.
- "Windows accepted it" means only that. Studio does not know whether the chat opened, and never says that a message was
  sent. If the result is not clear, Studio does not try again. Look at WhatsApp first.
- Opening a chat can mark its messages as read and show you as online. The number and the text stay in Studio's task list on
  this laptop. No model sees them.

| Test file | What it proves |
| --- | --- |
| [test_computer_message_words.py](../../tests/unit/test_computer_message_words.py) | The sentence, the exact link, numbers, the switch and the list |
| [test_computer_message.py](../../tests/integration/test_computer_message.py) | Approval, changed person or number, Emergency Stop, twice, restart, another program for the link, and that nothing can send |

## Checklist for the personal laptop

This is the one list for both parts. All **NOT RUN**. Go from top to bottom. For the files use a new folder with test files only.
If something is not as expected, turn that switch off and write down what you saw.

### Part 1

| # | Check | Expected |
| --- | --- | --- |
| 1 | Start Studio normally. Look at Settings. | All four switches are off, no folder has a tick, no person is listed, and `open YouTube` is ordinary chat |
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

### Part 2: files and folders, with test files only

| # | Check | Expected |
| --- | --- | --- |
| 14 | Turn on the switches of part 1 that you used before, and nothing else. | Part 1 works as before. The switches for changes and WhatsApp stay off. |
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

### Part 2: WhatsApp, last

| # | Check | Expected |
| --- | --- | --- |
| 31 | Turn on WhatsApp in Settings. Add yourself as `Me` with **your own number**, such as `+44 7700 900123`. Try it once without `+` and the country code. | Refused with a clear text, then saved with the full number |
| 32 | Close WhatsApp completely. Write `whatsapp Me: test 1`. Look at the approval, then reject it. | It shows your name, your full number and the text. WhatsApp did not open, neither before nor after. |
| 33 | The same again, and approve it. **This is the first message, to your own number.** | WhatsApp opens the chat with yourself and `test 1` in the box. Nothing is sent. The chat in Studio says only "Windows accepted it". Then press Send yourself, or delete the text. If Studio refuses, look whether WhatsApp came from the Microsoft Store, and write that down. |
| 34 | Write `whatsapp Me: a & b? 100% #1 + c`, approve it, and compare each character. | Exactly this text. If one character differs, write down which and turn the switch off. |
| 35 | The same with a text in another script that you use, and with a simple emoji. | Exactly this text |
| 36 | Leave an unsent draft in the chat with yourself. Then prepare another text for it. | Write down what happens to the draft |
| 37 | Ask for a message. Remove the person in Settings before you approve. | Nothing opens |
| 38 | Press Emergency Stop while an approval waits. | Nothing opens. After the reset it must be asked again. |
| 39 | Write `whatsapp Nobody: hi` and `whatsapp +447700900123: hi`. | Both are refused |
| 40 | Sign out of WhatsApp, if you want to test it, and prepare a text to yourself. | WhatsApp shows its sign-in. Write down whether the text is there after it. |
| 41 | Only now prepare a text for another person, if everything above was right. | The right chat and the exact text. You decide whether to send it. |

### Fixes from the first real test

| # | Check | Expected |
| --- | --- | --- |
| 42 | With Computer Control on and no model selected, paste `open youtube` into the empty chat box. Then empty the box and type `open youtube`. | While pasted, Studio says `Pasted text is not a command. Empty the box and type it.` and opens nothing. While typing in Auto or Action mode, `Choose a model` is not shown. |
| 43 | With a folder `Work` (containing `2027`) in Settings, write `open Work`, `open folder Work`, and `open folder Work/2027`. | Each opens the folder in Windows Explorer with no approval. |
| 44 | Write `play lofi on youtube`, then `play lofi`. | The first opens the YouTube search for `lofi` and says to choose the video yourself (nothing is clicked). The second stays ordinary chat. |
