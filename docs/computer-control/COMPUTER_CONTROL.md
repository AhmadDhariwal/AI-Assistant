# Computer control, part 1: open, lock and sleep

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

To switch it off, turn both switches off. To forget everything, stop Studio and delete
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

## Plan for part 2

Not started. Each point needs its own decision.

1. **Create, copy, move and rename** inside allowed folders. Never replace an existing file.
2. **Delete** only into the Recycle Bin, always with approval and the full list of names.
3. **Undo** for the last action, as long as nothing changed since.
4. **WhatsApp:** open the chat with the text ready. The owner presses Send. Studio never sends.
