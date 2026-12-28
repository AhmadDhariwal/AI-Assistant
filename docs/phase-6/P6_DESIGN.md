# Phase 6: design of memory and autonomy

Date: 2026-12-28. Branch: `feature/P6-design`, base commit `9500d45`. Status: **Design approved by the owner on 2026-12-28. Building is not approved.** Includes the owner's decisions of 2026-12-28 (section 13). Nothing in this file is built or tested.

How to read it:

- Statements about today's code name the file and were checked at commit `9500d45`.
- **A1** to **A12** mark assumptions. They are listed in section 14.
- "New" means that it does not exist yet.
- "Run" means one planned execution of one schedule on one day.

## The design in short

1. **Memory** is a list of short notes that you save yourself. You see, correct, export and delete them.
   Only the code that builds a chat request can read them, and only the notes you tick. A chat that used a
   note without the cloud switch can never send anything to a cloud model again.
2. **Schedules** run free, read-only checks on this laptop. A run is recorded before it starts, once
   per schedule and day. That record is never deleted and stops a second run, also after a crash.
3. **Everything else waits for you.** A run can prepare paid or changing work. It cannot start it.
4. Emergency Stop pauses every schedule until you allow each one again.
5. The phone sees and does nothing here. A chat that used a note disappears from it. Its Emergency Stop still works and also pauses schedules.
6. No new dependency, service, vector database or agent framework.

## 1. Reuse

### What exists and will be used

| Need | Today | File |
|---|---|---|
| One database, one writer, whole transactions | Yes | [database.py](../../src/ai_assistant/storage/database.py) |
| Only one app process per database | File lock, a second process is refused | [ownership.py:255](../../src/ai_assistant/storage/ownership.py#L255) |
| Checked migrations | Checksum and version, one transaction each | [migrations.py:166](../../src/ai_assistant/storage/migrations.py#L166) |
| Audit list that cannot be changed | Triggers refuse update and delete | [0001_initial.sql](../../src/ai_assistant/storage/migrations/0001_initial.sql) |
| Deletion that survives a restore | Only for chats | [maintenance.py:169](../../src/ai_assistant/storage/maintenance.py#L169), [conversations.py:32](../../src/ai_assistant/storage/conversations.py#L32) |
| Emergency Stop with a number that only goes up ("generation") | Activate and reset each add 1. A restore also raises it | [control.py:45](../../src/ai_assistant/runtime/control.py#L45), [maintenance.py:203](../../src/ai_assistant/storage/maintenance.py#L203) |
| Cancelling work that runs now | `track` and `signal` | [gate.py:77](../../src/ai_assistant/runtime/gate.py#L77) |
| Free search in an allowed folder, with a fixed folder identity | Only reads files | [search.py:657](../../src/ai_assistant/retrieval/search.py#L657), [sources.py:105](../../src/ai_assistant/retrieval/sources.py#L105) |
| Plans that wait for you before each paid or changing step | Yes | [coordinator.py](../../src/ai_assistant/api/coordinator.py), [planning.py:45](../../src/ai_assistant/api/planning.py#L45) |
| Exact preview and one-time consent for a cloud chat message | 60 seconds, bound to the exact text | [services.py:643](../../src/ai_assistant/api/services.py#L643), [services.py:3840](../../src/ai_assistant/api/services.py#L3840) |
| Budget | USD 27 per UTC month, including reserved money | [ledger.py:212](../../src/ai_assistant/storage/ledger.py#L212) |
| Checks for keys, passwords and personal data | Patterns only | [privacy.py](../../src/ai_assistant/llm/privacy.py), [secrets.py](../../src/ai_assistant/llm/secrets.py) |
| List of what the phone may do | Anything not listed is refused | [permissions.py:282](../../src/ai_assistant/remote/permissions.py#L282) |

### What is missing

- A place for notes, and any link between a chat and a project. `conversations` has no project column.
- Anything that starts work at a set time.
- Money limits per day or per run for normal chat. A per-run limit exists only for reviewed live tests
  ([ledger.py:269](../../src/ai_assistant/storage/ledger.py#L269)).
- A backup before a migration. The app migrates as soon as it opens the database
  ([database.py:96](../../src/ai_assistant/storage/database.py#L96)). No code in `src` or `scripts` calls
  `backup_daily` or `restore_offline`; only tests do.
- Real removal of deleted text from the database file. See section 5.

### What is not needed

- **Vector database or embeddings.** A few hundred short notes need only a text filter. Reconsider this
  only if you often cannot find a note that exists.
- **Agent framework, message queue or service.** One small loop in the app is enough.
- **The task worker as scheduler.** It runs only the tools `system_health` and `project_metadata`, and an
  unexpected error in it closes execution for the whole app
  ([worker.py](../../src/ai_assistant/runtime/worker.py)).
- **Scheduled runs stored as workflows.** The phone can already list workflows
  ([reading.py:409](../../src/ai_assistant/remote/reading.py#L409)), so it would see them. The workflow
  store also ignores Emergency Stop for plans that hold only `health`, `tasks`, `changes` and `patch`
  ([workflow_store.py:163](../../src/ai_assistant/api/workflow_store.py#L163)). Runs get their own table.

## 2. Essential or later

| Needed for a useful Phase 6 | Optional later, not designed here |
|---|---|
| Save, see, correct, export and delete notes | Suggested notes ("Shall I remember this?") |
| Scopes: one chat, one project, everywhere | Saving text from a model reply (decision 2) |
| Use ticked notes in one chat message | Automatic choice of notes, search by meaning |
| Real deletion, and a backup before a migration | Encrypted export |
| Schedules: once, daily, weekly | Several runs per day, "every N minutes", calendar rules |
| Free read-only checks that run alone | Waking the laptop, starting the app by itself |
| Prepared steps that wait for you | Tests of an approved project on a schedule (stage 6E, only named) |
| | Paid or changing work without you |
| Limits per run, day and month for prepared work | Notifications, anything on the phone |
| | Several agents at the same time |

The roadmap also names "bounded delegation" ([08_ROADMAP_AND_GATES.md:234](../08_ROADMAP_AND_GATES.md)).
Here that means the prepared steps of section 7. Parallel agents stay out.

## 3. Memory

### How a note is made

A note is made in exactly one way: you open "Save a note", see the text, choose kind and scope, and press
**Save**. You can type the text, or start from **one of your own chat messages** and edit it first.

Nothing else can make a note:

- Chat, speech, web pages, project files, tool output and model replies have no path to the save function.
- "Remember that…" in a chat stays normal chat text. No note is made.
- Project rules already demand this: [05_DATA_AND_TASK_LIFECYCLE.md](../05_DATA_AND_TASK_LIFECYCLE.md) and
  MEMORY-06 in [07_TEST_STRATEGY.md](../07_TEST_STRATEGY.md).

Two honest limits. If you paste web text into the box yourself, the app cannot know where it came from.
And a chat message carries no mark that it was spoken, so the source label says "your message (typed or
spoken)".

### What each note holds

| Field | Meaning |
|---|---|
| Kind | Fact, preference or project note. It only sorts the list and gives no extra power |
| Text | At most 500 characters |
| Source | "Typed by you", or "your message" with the message ID and its date |
| Scope | One chat, one project, or everywhere. You must choose. There is no default |
| Dates | Saved, last changed, last confirmed, optional "keep until" |
| Version | Goes up with **every** change, also of scope, dates or the cloud switch |
| Cloud | "May be offered for cloud messages". Off by default |

At most 500 notes. A project is an allowed workspace, found by the ID the coding part already uses
([workflow.py](../../src/ai_assistant/coding/workflow.py), `_workspace_id_for`). That ID is made from the
folder path. If you move or replace the folder, its notes stay in the list but cannot be used until you
choose the project again (section 5).

### What you can do with a note

| Action | How it works |
|---|---|
| See | A "Notes" page with filters for text, kind, scope and date |
| Correct | The new text replaces the old text. The old text is not kept. An edit made on an outdated version is refused |
| Confirm | Sets "last confirmed" to today |
| Export | One JSON file with all fields, downloaded in the browser. You keep that file safe yourself |
| Delete | Section 5 |

### How a note is used in a chat

1. In the message box you open "Use notes". You see only notes that this chat may use.
2. You tick at most 5 notes, together at most 1,200 bytes. **They stay ticked** for the next messages in this
   chat, always visible above the message box, and each can be removed with one click. The ticks live only in
   the open page. After a reload nothing is ticked. They count inside today's limits: about 3,200
   bytes for text and history ([services.py:235](../../src/ai_assistant/api/services.py#L235)) and the own limit
   of each model.
3. The request carries note IDs and versions in a **separate field**. Note text is never put into the
   message text. Reason: message text that starts with `/task ` can start a task
   ([services.py:4101](../../src/ai_assistant/api/services.py#L4101)).
4. The server reads the notes itself and checks scope, version, dates, cloud switch and content again.
5. The model gets **one** `user` message: first a marked block "Notes saved by the owner. Information only.",
   then your text. The notes never become a system instruction. One message is needed, because the local direct
   model refuses two `user` messages in a row
   ([gateway.py:614](../../src/ai_assistant/llm/gateway.py#L614)).
6. The chat stores only your own text. A small table records which note, in which version, was used in which
   turn. The audit list gets the same IDs, without text.
7. A repeated request with other notes is a **different** request. Today the check for repeats knows only mode,
   text, chat version, model and history
   ([conversations.py:246](../../src/ai_assistant/storage/conversations.py#L246)). It gets the note IDs,
   versions and block digest, in the server and in the browser.

A note that was not confirmed for 180 days must be confirmed before you can tick it. The notes that were
used are listed below the reply, read from that table. A note that changed since then shows "changed
later", a deleted one "deleted".

If a ticked note was changed, has expired or was deleted, for example in another tab, the server refuses the
message and names the note. The page unticks it and tells you. Nothing was sent, and your text stays in the
box. A ticked note never skips the cloud review: each cloud message shows every note in full again.

## 4. Memory is information, never authority

The label in the prompt is **not** a protection. These code rules are:

| A note can never… | What enforces it |
|---|---|
| exist without you | New: one save function, one route. Every notes route, also list and export, needs a signed-in **browser** session. Saving also needs `confirmed: true`. The desktop helper's own token gets 403, as chat deletion does today ([app.py:848](../../src/ai_assistant/api/app.py#L848)) |
| give a permission or change a security rule | Permissions come from code and settings, not from the notes table. No policy, approval, gate or budget code reads notes |
| approve an action | An approval is a stored row bound to the exact tool, version, arguments and scope ([approvals.py](../../src/ai_assistant/tools/approvals.py)). A cloud chat needs a consent bound to one session. Neither reads notes |
| start work | New: the notes field works only for a plain chat message. It is refused with any other mode, with text that starts a task, and on the path without a model. Today's chat requests carry no tools ([services.py:4335](../../src/ai_assistant/api/services.py#L4335)), so a reply is only text |
| widen a search | The search text comes from the plan you see, and the folder from the list of allowed workspaces ([coordinator.py:757](../../src/ai_assistant/api/coordinator.py#L757)). Public sites are the ones you approve in the research request; the app only suggests two ([coordinator.py:902](../../src/ai_assistant/api/coordinator.py#L902)). Notes fill none of these fields |
| change a schedule or spend money | Schedule and budget code does not read notes |
| change after you reviewed it | New: the consent digest covers the **exact text block that is sent**, plus note IDs and versions. Every change to a note, also of its cloud switch, scope or dates, raises its version. The request is rebuilt before sending and compared. The cloud switch, scope and "keep until" are checked again. Any difference stops the message |

How the code keeps it that way:

1. **Two small modules of their own.**
   - `api/memory_context.py` is the only code that turns notes into model text. It holds the whole note part of a
     request: reading by ID, the checks, the text block, its digest and its data permission ("grant"). The large
     chat file only calls it and passes the result on.
   - `storage/chat_limits.py` holds only marks of a chat: "laptop only", "hidden from the phone", its project. It
     holds no note text. Budget, research and phone code may read these marks, but never notes.
2. **Refusal in the server.** An import rule cannot separate the paths: chat, research and coding code are
   together in [services.py](../../src/ai_assistant/api/services.py), and planning uses the same functions as chat
   (`review_live_consent`, `request_live_consent`, `submit_message`;
   [coordinator.py](../../src/ai_assistant/api/coordinator.py)). So each of these functions gets the purpose of the call. Notes
   are accepted only for the purpose "plain chat message". Planning, research, cited summary and coding are
   refused with an error, never silently without notes. Their request forms have no notes field, and unknown
   fields are already refused ([schemas.py:19](../../src/ai_assistant/api/schemas.py#L19)).
3. **Proof by behaviour.** Tests save a note with a marker word, tick it, and start planning, research, cited summary
   and coding through the real routes. They look at the complete bytes that reach the fake providers. The marker
   must never appear.
4. **Second line.** A test names the modules that may import the notes store or name its tables. All others
   fail, also new ones.

**What stays possible.** A note can influence the *words* of a reply, and a reply can influence *you*. If
you act on it, the normal review and approval still show the exact action. A reply that quotes a note
becomes chat text and is part of later requests in that chat. Section 5 limits where it can go.

## 5. Privacy

### How long notes stay

A note stays until you delete it, or until its "keep until" date. An expired note cannot be used from that
moment, and its text is deleted at the next app start or the next time the list opens, whichever is
first.

If you delete a **chat**, its chat notes are deleted in the same transaction. Notes for a project or for
everywhere stay, because you chose that. The delete dialog shows how many of each kind there are.

### What deletion means

| Place | After you delete a note |
|---|---|
| Database | The text is removed. A row with ID, owner and deletion date stays, so a restore cannot bring the note back |
| Database file | The text is overwritten. See below |
| Audit list | It never held the text. "Note deleted", ID and time stay forever |
| Backups | Older copies **still hold the text** until they are deleted. The dialog shows the number and dates of all copies, also the `rollback-` and hand-made ones |
| Restore of a managed backup | New: `_prepare_restored_image` applies note deletions too. For a note in both databases the newer version wins, so an old text, a wider scope or a cloud switch you turned off does not come back |
| Replies that quoted the note | They stay in the chat until you delete the chat. The marks "laptop only" and "hidden from the phone" stay too |
| Cloud provider | What was already sent cannot be called back |
| Export files | The app cannot reach them |

**Existing defect: leftover text of deleted chats.** `src` never sets `secure_delete` and never runs `VACUUM`.
So the text of a chat that you deleted can stay in the database file and in every backup made later. This is a
fault in today's app, not a Phase 6 question. **It is fixed in 6A.**

*Tested* in a scratch folder with test data (same Python and SQLite, never your database):

| Case | Old text left in the files |
|---|---|
| Today's setting, after deletion and checkpoint | Yes, also in a new backup |
| `secure_delete` on, deletion and correction, after a truncating checkpoint | None, in database file and WAL file |
| Checkpoint is busy because somebody reads | Still in the database file. Gone after the next successful checkpoint |
| Crash after the deletion, before the checkpoint | Still in the database file. Gone after a checkpoint at the next start |
| New backup made before that cleanup | None |
| Old leftovers, then `secure_delete`, `VACUUM` and a checkpoint | None |

What 6A does:

1. `secure_delete` is on for **every connection that writes**. The setting belongs to one connection, and a
   restore uses its own ([maintenance.py:172](../../src/ai_assistant/storage/maintenance.py#L172)).
2. Each deletion, correction, expiry and chat deletion writes "cleanup open" in the **same transaction**.
   Then a truncating checkpoint runs. Only if it succeeds, the mark is removed, and only for deletions that it
   covered.
3. If the checkpoint is busy, the app tries again every 30 seconds and when it closes. After a crash it does so
   at the next start, before the pages open. Until then the Notes page shows "Cleanup is not finished", with the
   date.
4. The upgrade command (section 9) runs `VACUUM` once, to remove old leftovers of deleted chats.

This cannot promise anything about old blocks inside an SSD, and it does not change copies that already exist.

### What must never be saved

Keys, passwords, tokens, private keys and the other sensitive data that the existing checks know. The
check runs when you save, when you correct, and again when a note is used. It covers the known patterns and
the values of your configured keys. On a match nothing is saved, and the message does not repeat the text.

**Limit:** patterns cannot recognise every secret. A plain password such as "blue-horse-7" can pass. The
save dialog says so.

Personal data, for example a phone number, may be saved, with a warning. It stays on this laptop: today's
cloud check already refuses recognised personal data
([services.py:626](../../src/ai_assistant/api/services.py#L626)), and notes pass the same check.

### What may go to a cloud model

All of these must be true:

1. You switched on "May be offered for cloud messages" for that note.
2. You ticked it for this message.
3. The content check passes.
4. You saw the review and confirmed. The review shows each note in full, in its own box, next to the model
   name, the highest price and the message. Consent lasts 60 seconds and works once, as today.

After a failure or a restart nothing is sent again by itself.

### Chats that must stay on the laptop

Today a chat can change from a local to a cloud model, and the history goes along, no matter which model wrote
it ([services.py:544](../../src/ai_assistant/api/services.py#L544)). A local reply that quotes a note would then reach the
cloud as normal history. So this rule is absolute:

**Once a note without the cloud switch was used in a chat, this chat can never send anything to a cloud service
again.** The mark is "laptop only". Nothing removes it, not even switching the note to "cloud" later, deleting
the note, or switching memory off.

- **You are asked before.** At the first such note a dialog says: "This chat will stay on the laptop for good. No
  cloud model, no web research, no cloud coding from this chat. It also disappears from the phone." You can
  cancel. The server refuses the message unless this answer comes with it.
- **When it is set.** In the transaction that accepts the message, before a model gets anything. If a coding run
  of this chat is active at that moment, the message is refused: "Wait for it or cancel it first". Other cloud
  work cannot run at the same time, because a chat allows only one active turn
  ([0002_conversation_ledger.sql](../../src/ai_assistant/storage/migrations/0002_conversation_ledger.sql)).
- **Waiting permissions end.** All unused consents and research approvals of this chat are deleted from memory, in the way
  chat deletion does it today (`_forget_chat`, [services.py:3492](../../src/ai_assistant/api/services.py#L3492)). A coding task that waits for approval can no longer start.

**Every way to the cloud is checked at least twice**, at the review or approval and again directly before each
sending:

| Way | Last check before sending |
|---|---|
| Chat message, model planning, cited summary with a cloud model | The transaction that reserves the money and records "sending" ([gateway.py:1186](../../src/ai_assistant/llm/gateway.py#L1186)). All three go through `chat_live` |
| Coding goal and every further request of a coding run | The same record for coding ([broker.py:551](../../src/ai_assistant/coding/broker.py#L551)), for **each** request |
| Research question to the web search, and fetching pages | The transaction that uses up the research approval ([admission.py:374](../../src/ai_assistant/retrieval/admission.py#L374)), **and again before the search and before every page request and redirect** (`claim_search`, `claim_https_request`, [admission.py:193](../../src/ai_assistant/retrieval/admission.py#L193)). Today these two check only Emergency Stop and the restore mark |

For the first two, one check in `LedgerRecords.record_sending` is enough, because every paid request passes it. It
finds the chat through the turn, or through a new small table that links a coding task to its chat. For coding
tasks from before 6A it looks into the saved plan. A new cloud provider must pass the same function, and a test
starts every cloud route once from a "laptop only" chat and counts zero requests.

**If you turn the switch off later.** Chats in which that note was already used become "laptop only" in the same
transaction, because their replies can quote it. The page shows how many chats that affects before you confirm.
Work of these chats can be running at that moment. A running chat answer and research are cancelled, and the next
request of a running coding task is refused. What was already sent cannot be called back.

**What this cannot stop:** you copy text by hand into another chat, into the Coding page or into a new note. If a
note was started from a message of a "laptop only" chat, the page warns you before it gets the cloud switch.

For a local model there is no price review. Points 2 and 3 apply, and the versions you ticked are fixed when
the message is accepted. Whether a local model is ready on your laptop is decided outside Phase 6 (A2).

### No view into another project or chat

- A chat gets **at most one project**. You choose it, and it cannot change after a note was used in that
  chat. Otherwise replies about project A would be sent along with a question about project B. For another
  project, start a new chat.
- The scope check is in the database query, not in the page. It returns only: notes of this chat, notes of
  this chat's project, and notes for "everywhere". The query always includes the owner.
- **Same path, other project.** The current project ID is only a hash of the folder path
  ([workflow.py:247](../../src/ai_assistant/coding/workflow.py#L247)). If you rename a folder and create a
  new one with the old name, the ID is the same. So notes and schedules also store the identity that Windows
  gives the folder. If it differs, they are blocked until you choose the project again.
- A note ID from another scope gives the same answer as an ID that does not exist.
- One wrong note refuses the whole message. The app never drops one silently.
- Widening the scope of a note is a correction with a clear warning.

### If memory is switched off

Expiry, chat deletion, open cleanups, note deletions at a restore, "laptop only" and "hidden from the phone" keep working,
also with `ENABLE_MEMORY=false`. The Notes page then still lets you see, export and delete, and turn a cloud switch
**off**, which also closes the earlier chats of that note. Saving, correcting, using notes and turning a cloud switch
on stop.

## 6. Scheduled work

### What a schedule is

- A name, a local time, and **once** (with its date), **daily** or **weekly on chosen days**. At most 20.
- One or two free steps from a fixed list:
  - **Overview:** stop state, number of open tasks and waiting workflows, budget left. Only counts are
    stored, no titles. The current code copies workflow titles into its task list, and chat deletion must
    then search for them ([chat_deletion.py](../../src/ai_assistant/storage/chat_deletion.py)).
  - **Search one project** for a fixed text. File names, line numbers and hashes are stored, not the found
    text. A project is **required**. The search gets that one folder as its root, with its stored folder
    identity. The existing search class supports both
    ([sources.py:105](../../src/ai_assistant/retrieval/sources.py#L105)).
- Later (stage 6D): one prepared step that waits for you.

Schedules run only while the app runs. The app does not start itself and does not wake the laptop.

### When a run may start

A new loop in the app checks every 30 seconds, and at once after the laptop wakes up. It reads the
**current local date and time** and compares them with the schedule. No "next run" time is stored, so an
old value can never fire by mistake.

A run starts only if **all** of this is true. The check and the record are **one database transaction**:

1. The schedule is allowed, and what you allowed is unchanged (digest of all its fields).
2. The Stop number is the same as when you allowed it, Emergency Stop is off, and no restore is waiting
   for review. This is checked for every kind of step.
3. Today is a planned day. The local time is at or after the planned time and at most 2 hours later
   (decision 4). The window ends at midnight. The planned time is later than the moment you allowed it.
4. **There is no planned run record yet for this schedule and this date.** If there is one, the day is used up.
   That is a normal result, not an error.
5. No other scheduled run is active, and no search thread of an earlier run is still alive.

The transaction then writes the run with `trigger = 'planned'` and its date, and commits. **Only then does work
start.** Two unique indexes are the second guard in the database: one planned run per schedule and date, and one
active run at a time.

**These records are never deleted**, also not when you delete the schedule. After 30 days only the result
text is removed. One small row per run is cheap, and it is the whole protection against a second run. An earlier
version of this design used a "last used date". The records replace it, because a wrong clock could push such a
date into the future or make it go back.

The write uses the normal database function, not the one of Emergency Stop. That one closes execution for the
whole app after a database error ([gate.py:137](../../src/ai_assistant/runtime/gate.py#L137)).

### What happens when…

| Case | Result |
|---|---|
| The app crashes **before** the record is committed | Nothing happened. The run may still start inside its 2 hours |
| The app crashes **after** the record is committed | The day is used up. At the next start the run becomes "interrupted". It never starts again by itself. You can press **Run now** |
| The app was off, or the laptop slept past the window | The run is missed. It is not made up later |
| Several days were missed | The page calculates them: planned days since you allowed the schedule, without a record. They never pile up |
| The laptop wakes inside the window | One run starts |
| The laptop sleeps **during** a run | A run has 60 seconds in total. The Windows clock behind this timer also counts sleep (A3), so the run ends as "interrupted" after waking |
| Two schedules are due together | One after the other: earlier time first, then ID. The second must still be inside its window |
| The previous run is still active | The new one waits inside its window, then counts as missed |
| Clocks go back, 02:30 happens twice | One run, because the key is the date |
| Clocks go forward, 02:30 does not exist | It starts at 03:00, inside the window |
| You travel and the date repeats or jumps | A repeated date has a record and does not run again. A skipped date is missed |
| Somebody sets the clock back | Dates with a record never run again |
| The clock was far ahead and is corrected | A date that ran under the wrong clock is used up, also when it really comes. If "allowed at" is more than one day in the future, the schedule pauses and tells you |
| You change the time after today's run | Today is used up. The new time starts at its next planned day |
| A one-time schedule after its day | Finished. It needs a new date from you |
| You delete the schedule and make a new one | A new schedule is a new decision by you. It may run today |
| A managed backup is restored | Stop is on and the Stop number is higher, so every schedule is paused. The run records of **both** databases are kept, and records from the other database never count as active. Schedules you deleted stay deleted. A schedule that exists only in the current database comes over as deleted, with its records |
| An old database file is copied back by hand | The app sees this only sometimes. Section 9 lists what this means and what to do |

### Run now

**Run now** is a click by you, not a planned run. It works only for free steps.

- Emergency Stop must be off and no restore may wait for review. The run stores the Stop number of **your click**. The
  schedule itself may be paused or finished. A prepared step is left out: only the free steps run.
- The record has `trigger = 'manual'` and **no** date. A `CHECK` demands a date for a planned run and refuses one
  for a manual run. The unique index for dates covers only planned runs. *Tested in SQLite:* several manual runs
  are accepted, a second planned run for the same date is refused, and so is a planned run without a date.
- Each click sends a `request_key`. It is always filled and unique. The same key gives back the **same** run, so
  a double click or a lost answer cannot start two.
- A new click while a run is active is refused. A new click after its end makes a new run.
- A manual run does not use up the planned day.

### A one-time schedule ("once")

- It has its own date column. A `CHECK` demands a date for "once" and refuses one for "daily" and "weekly".
- **Date in the past:** "Allow" is refused if the planned local date and time are not in the future.
- **Missed:** if the window passes without a run, also because the app was off, it is finished and shown as
  "missed". It is not made up later.
- **Time zone change:** date and time always mean the local time of the laptop at that moment. If the change jumps
  over the window, the run is missed. If the time comes a second time, the record or the finished mark stops it.
- **Finished means finished.** After its run or its window, the schedule gets a finished mark. It cannot be
  allowed again until you enter a **new date** in the future. "Run now" still works.

### Uncertain actions and retries

- The steps that run alone only read. Their only effect in the database is the run itself and audit rows.
- **Retry:** at most **one** second try, inside the same run and the same 60 seconds, and only for a free
  read step that ended with a timeout or a file error. The proof of "no effect" is the kind of step: the
  code allows a retry only for a fixed list of read-only steps. The first try must have really ended: its
  thread is told to stop, and if it is still alive after 5 seconds, there is no second try.
- **Everything else has zero retries.** No scheduled code can send a paid or changing action, so it cannot
  repeat one. After you open a prepared step, today's rules apply: an unclear result stays unclear and is
  not repeated ([tasks.py](../../src/ai_assistant/domain/tasks.py)), and money with an unclear result
  stays reserved ([ledger.py:316](../../src/ai_assistant/storage/ledger.py#L316)).
- A result is saved only if the run is still active and the Stop number is unchanged. A late result is
  thrown away.

### If the loop itself fails

An error in one run ends only that run. After three failed checks in a row the loop stops, and the page
says "Schedules stopped. Restart the app." It does not close execution for chat and tasks.

## 7. Work without me

### What may run alone

| Work | Alone? |
|---|---|
| Overview counts, search in one chosen project | Yes: free, local, read-only |
| Any model call, local or cloud, also "model planning" | No, waits for you |
| Public web research, also with free credits | No, waits for you |
| Coding, applying or rolling back a patch, running a program | No, waits for you |
| Desktop, voice, phone, files outside the search, messages to anybody | No. A schedule cannot name them |
| Creating, changing or allowing a schedule, saving or using a note | No, only you in the browser |

How the code enforces this:

- A new small module, `runtime/scheduled_steps.py`, holds the two free steps and nothing else. The overview
  is its own set of count queries. The search uses the search function and the folder source directly,
  without the class that also holds the model gateway
  ([orchestrator.py:52](../../src/ai_assistant/retrieval/orchestrator.py#L52)).
- The app also gives this module the allowed root folder and the values of your configured keys. The module finds
  the project by its ID, compares the folder identity, and runs the same secret check and the same
  `verify_bundle` check as today's search
  ([services.py:1861](../../src/ai_assistant/api/services.py#L1861)).
- The scheduler gets the database, the gate and this module. It does **not** get the large service object
  ([services.py](../../src/ai_assistant/api/services.py)), the coordinator, the gateway or a session. So it
  has no object with which it could give consent, approve, claim a paid step or reserve money.
- It must not use the desktop helper's identity, because that one always counts as signed in
  ([auth.py:155](../../src/ai_assistant/api/auth.py#L155)).
- Any other step name is refused when you save the schedule, by a `CHECK` rule in the database, and again
  before the step starts.
- **Tests:** the direct imports of both modules must be on a short list. That is only the second line, because
  the search package itself loads model code when it is imported. The proof is behaviour: every step runs with
  a gateway, coding service and ledger that fail on any call, and the tables for money, approvals, tasks
  and workflows must be unchanged afterwards.
- All schedule routes need a browser session. Audit rows of a run use the name `scheduler`, not yours.

### Allow, change, pause

- "Allow" sends the version and digest that the page showed you. If the schedule was changed in another tab,
  it is refused and you see the new version first.
- Any change pauses the schedule. A database trigger refuses a change while it is allowed.
- "Allow" is **not** an approval of paid work. It allows only the free steps of that exact definition. The
  button says so. There is no "always approve".

### Prepared steps (stage 6D)

A schedule can hold one request text, for example "Research the latest Python release and summarize it".

When you **save** it, the app classifies the text with the existing function `classify` in
[planning.py](../../src/ai_assistant/api/planning.py) and shows you the steps it found. It stores them. Only
research, cited summary and coding steps, with project search before them, are accepted. The app refuses a
text that is only a chat question ("Summarise the open points in project X" is one today), an unclear or
restricted text, and a text that continues older work ("Continue the task"). Such texts would give no saved
plan, or a different old one.

1. The run does its free steps. Then it shows **"Ready for you"**. No plan, approval, reservation or price
   exists yet.
2. You choose a model and press **Open**. The app makes a **new chat** for this plan. The chat, the model and
   the plan ID, made from the run ID, are stored in one transaction. Then the app creates a normal plan preview
   in your name. The new chat is hidden from the phone from its first moment, because the steps write the
   request text into it as messages.
3. A double click, a second tab or a crash uses the stored choice and returns the same chat and plan. A
   different model is refused.
4. The text is classified again. If the steps differ from the stored ones, for example after an app update,
   Open is refused and you save the schedule again.
5. From here everything is as today: you start the plan and approve each step.
6. If you do not open it before the next run or within 24 hours, it ends as "not opened". Nothing happened.
7. Open is refused if Emergency Stop is on, if the Stop number changed since the run, or if the schedule was
   changed since the run.

### What an approval is

An approval is never stored for later and is never made by a schedule. It is made when you look at the
exact action, and today's limits stay:

| Approval | Bound to | Lasts |
|---|---|---|
| Cloud chat message, cited summary | Session, chat version, model, price version, exact text | 60 seconds, once ([services.py:223](../../src/ai_assistant/api/services.py#L223)) |
| Public research | Exact query, sites and credit limit | 120 seconds, once |
| Coding run | That one task and its limits | 300 seconds ([workflow.py](../../src/ai_assistant/coding/workflow.py)) |
| Tool step | Exact tool, version, arguments, scope | At most 15 minutes ([approvals.py:187](../../src/ai_assistant/tools/approvals.py#L187)) |

### Money

- Runs that work alone cost **USD 0**. They have no object that can reserve money.
- For prepared work that you open there are three limits, as you decided: **USD 0.50 per run, USD 1 per UTC day,
  USD 5 per UTC month**. The daily and the monthly limit count **all** schedules together. They lie inside the
  existing USD 27. The USD 3 reserve is never touched. **All three stay at 0 until 6D is accepted.**
- The check goes into `LedgerRecords.reserve`, in the same transaction as the USD 27 check. Every paid
  request passes there today (from [gateway.py](../../src/ai_assistant/llm/gateway.py) and
  [broker.py](../../src/ai_assistant/coding/broker.py)). The lowest limit wins. No limit can raise the
  USD 27.
- A request counts on the UTC day in which it was reserved. While it is reserved, sent or unclear, it counts with
  its full highest price, and afterwards with its real cost. An unclear request stays counted until it is
  settled.
- **The link must not get lost.** Model planning, cited summary and coding cost dollars. Each of them stores
  "this chat turn or coding task belongs to run X" in the **same transaction** that creates the turn or
  the task, so it exists before any reservation. Runs and links are **never** deleted, only the result text after
  30 days. That is longer than the minimum you asked for (end of the next UTC month). A deletion by date would
  depend on the clock, which can be wrong. Coding checks the link again when you approve the run. If it
  is missing, the step is refused.
- A plan stores its run. Each plan that the server connects to an earlier plan (`previous_id`) takes over that
  run, also when it only reuses its research
  ([coordinator.py:337](../../src/ai_assistant/api/coordinator.py#L337)).
- Public research costs no dollars today. It uses web-search credits and keeps its own approval and limit. The
  three limits do not count credits.
- **Outside the three limits:** work that you start yourself, without this plan, for example a new coding task
  on the Coding page. Only the USD 27 apply there.

### Money and a wrong clock

New in 6D, checked in the same transaction as the limits:

1. **Never backwards.** The app stores the latest UTC time at which scheduled money was reserved or a month was
   confirmed. If the clock shows an earlier time, prepared work cannot reserve money. The clock is read **inside**
   the transaction. Otherwise two requests at the same moment could look like a clock that went back.
2. **A new month needs your word.** The monthly limit belongs to a **confirmed month**. If the clock shows another
   month, the first prepared paid step is refused, and the laptop asks: "The clock says January 2027. The last
   confirmed month is December 2026. Is that right?" Only your click in the browser opens the new month, and
   only the month that the question showed. So a clock
   that was set forward cannot open a new USD 5 by itself.
3. **Counting.** The monthly sum takes every scheduled request since the start of the confirmed month, also one
   with a later date.

What happens then:

| Case | Result |
|---|---|
| Clock set back | Prepared paid steps wait until the clock passes the stored time |
| Clock set forward to another month | You are asked. Without your click no money |
| A prepared coding run passes midnight UTC into a new month | Its next request is refused, and the run stops. Nothing is repeated. You confirm the month and decide what to do |
| Clock set forward some days in the same month | New days open with USD 1 each, but never more than the USD 5 of the month |
| Clock set forward, corrected later | Blocked until the stored time is reached. This can last days, if you confirmed a wrong month even longer. Free checks and your normal chat are not affected |

**What cannot be detected without an outside time source:** a wrong clock that you confirm, a wrong day inside
the right month, and a clock that was set back but is still later than the stored time. The first can open one
more monthly limit for each wrong month you confirm. The others stay inside the limit. The same is true for the
USD 27: today's ledger believes the laptop clock, and 6D does not change that.

### Emergency Stop and cancel

**Emergency Stop** (laptop or phone):

- *Run that is active now:* each run works in **its own** asyncio task, which is registered with the gate.
  Both Stop buttons use the same function, and it cancels every registered task
  ([control.py:112](../../src/ai_assistant/runtime/control.py#L112)). The loop itself is not registered, so
  Stop cannot end the loop by accident.
- Cancelling a task does not end its search thread. So the run sets the cancel signal that the search checks
  while it works. The loop remembers a thread until it has ended. The run also checks the Stop number in the
  database before each step and before saving.
- *Future runs:* each schedule stores the Stop number at which you allowed it. Activate changes that
  number, and reset changes it again. So the old permission never fits again, without any list to clean
  up. You allow each schedule again, one by one.
- *Prepared step:* it can no longer be opened.
- *Plan already opened:* today's Stop ends it if it is in preview, running or waiting
  ([workflow_store.py:176](../../src/ai_assistant/api/workflow_store.py#L176)). A plan with an open question
  keeps that state, but its Stop number no longer fits.

**Cancel:**

- Cancelling a run also pauses its schedule, in the same transaction. Pausing or deleting a schedule cancels
  its active run.
- Before each planned run, the scheduler looks at the plans that came from this schedule and that you have not
  accepted yet, in the transaction of the check:

| Saved state of the plan | Next planned run |
|---|---|
| Completed | Runs |
| Open: preview, running, waiting, question | That day is skipped: "Your last plan is still open" |
| Cancelled, failed, blocked, interrupted | The schedule pauses until you allow it again |

  So no cancel button, in whatever part of the app, can be missed. A coding plan updates its saved state only
  when somebody reads it. Until then it counts as open, and that is the safe side. The Schedules page reads
  it. "Allow again" accepts only plans that have **ended**, so an old cancelled plan does not block the
  schedule for ever. A plan that is still open keeps counting: if you cancel it later, the schedule pauses.

If the app crashes during Stop, the Stop state is already in the database, and the next start sees it.

## 8. Phone

**Nothing**, until you make a separate decision.

- The new routes go into the "laptop only" list `LAPTOP_CONTROLS`
  ([permissions.py:259](../../src/ai_assistant/remote/permissions.py#L259)). A test compares this list with
  the running app exactly ([test_remote_permissions.py](../../tests/integration/test_remote_permissions.py)),
  so a forgotten route fails it. The routes also exist when a switch is off, and then answer "switched off". Only this
  keeps working: see, export and delete notes and turn their cloud switch **off** (section 5), and see, pause and delete schedules and **lower** the
  money limits. Nothing can be started or raised.
- Schedules and runs are not workflows or tasks, so the phone's existing lists do not show them. The
  phone's status keeps its plain numbers: active work, waiting tasks, spent and reserved money. A run or an answer
  in a hidden chat can change them. They have no name and no text.
- Emergency Stop on the phone keeps working and pauses schedules. Reset and "allow again" stay on the
  laptop.

### A chat that used a note disappears from the phone

This is true for **every** note, also one with the cloud switch. You are told on the laptop before the first note:
"This chat will disappear from the phone." You can cancel.

The mark is written in the transaction that accepts the message, **before** the model gets the note. From that
moment the phone gets the same answer as for a chat that does not exist:

| Way to the phone | Today | From the mark on |
|---|---|---|
| Lists and reading of chats | [reading.py:369](../../src/ai_assistant/remote/reading.py#L369) | Left out in the database query, also in the total number and in paging |
| Open live stream | The stream asks for the state of the turn four times a second ([chatting.py](../../src/ai_assistant/remote/chatting.py), `_EventStream`) | The laptop closes the phone's streams of this chat directly after the commit. The state check refuses too |
| Reconnect with an old cursor | The cursor belongs to a turn | The chat is checked before the cursor is looked at |
| Waiting consent, passkey question or confirmation | Kept in memory for up to 60 seconds ([confirmations.py](../../src/ai_assistant/remote/confirmations.py)) | Deleted. If one arrives in the same moment, the operation checks the chat again when it runs |
| Repeating an old request with its key | Gives back the old turn. Repeating "new chat" gives back the chat with its title of today | Checked before the old answer is looked up |
| Tasks that came from this chat, with their details and audit rows | [reading.py:381](../../src/ai_assistant/remote/reading.py#L381), [reading.py:393](../../src/ai_assistant/remote/reading.py#L393). The general task list also holds coding tasks | Hidden through the turn that links to the task, and coding tasks through the link of task and chat (and, for coding tasks from before 6A, the saved plan) |
| Coding tasks of this chat, their proposals, approvals and events | The list shows the goal ([reading.py:292](../../src/ai_assistant/remote/reading.py#L292)). Approvals come with Stage 5 | Hidden through the link of task and chat (and, for coding tasks from before 6A, the saved plan). Deciding an approval is refused. An open event stream is closed |
| Workflows of this chat | The list shows the request text ([reading.py:409](../../src/ai_assistant/remote/reading.py#L409)) | Hidden together with the chat |
| Steps `tasks`, `changes` and `patch` of **another** chat's plan | They can quote waiting plans and coding tasks of all chats ([coordinator.py:751](../../src/ai_assistant/api/coordinator.py#L751), [coordinator.py:235](../../src/ai_assistant/api/coordinator.py#L235)). Stage 5 would send step results to the phone | The phone never gets result text of these three steps. A request from the phone can link only a coding task of a chat that the phone may see |
| Notes field in a message from the phone | Phone messages reuse the laptop's form | Refused |

**Prepared steps (6D)** use the same rule. The new chat of a prepared step is marked when it is made, because its
steps save the request text as chat messages
([services.py:3130](../../src/ai_assistant/api/services.py#L3130)). Its plan and coding task are hidden with it.

One shared function decides "may the phone see this chat?". All phone parts must use it, also those of Stage 5.
The test puts a marker word into a note and into a request text, calls **every** phone operation, before and after
the mark, from the same and from **another** chat ("What did you change?"), with old cursors and keys, and searches
all answers. All of this is built in 6A, before any note can
be used.

**A page that is already open on the phone.** What it already loaded stays in its memory. That can be titles,
**older** messages of this chat, its tasks, coding tasks, workflows and your own unsent text. It is never a note or
an answer that used one, because those come after the mark.

Today's page would keep this text, for two reasons. When a request fails, it shows a message but does not empty
the view ([phone.component.ts:412](../../frontend/src/phone/phone.component.ts#L412)). And while it is visible it
reloads only the open chat or the list of the open tab, never an open task, coding task or workflow
([phone.component.ts:1114](../../frontend/src/phone/phone.component.ts#L1114)). 6A changes the page:

- It reloads the open detail too, every 30 seconds while it is visible.
- If the laptop says that something does not exist, the page closes it and removes it from all lists, together with
  its drafts and waiting reviews.
- When you change to another tab, the old list is emptied before the new one loads.

Until then the page shows old text: at most about 30 seconds if it is visible and connected, and until the next
contact if it is offline or in the background. A page that was loaded before 6A keeps it until it is reloaded or the
session ends. A screenshot stays anyway.

## 9. Database

### New tables

Two migrations that only add things. The current migration rules already allow new tables, indexes and
triggers ([migrations.py:68](../../src/ai_assistant/storage/migrations.py#L68)). No existing table changes.

**`0006` (stage 6A, also used by 6B)**

| Table | Main columns and rules |
|---|---|
| `memory_entries` | `id`, `owner_id`, `kind`, `scope`, `scope_id`, `folder_identity`, `text`, `source`, `source_message_id`, `source_at`, `cloud_allowed` (default 0), `version`, `created_at`, `updated_at`, `confirmed_at`, `keep_until`, `deleted_at`. `CHECK`: `scope_id` is empty only for "everywhere"; a deleted row has empty text and no source |
| `note_uses` | `turn_id`, `note_id`, `note_version`, `conversation_id`. Written with the message. Used for "notes of this reply" and for closing chats when a cloud switch is turned off |
| `chat_limits` | `conversation_id` (key), `owner_id`, `workspace_id`, `folder_identity`, `hidden_from_phone_at`, `laptop_only_at`. Triggers: no new project after a note was used; the two marks can never be cleared, and the row cannot be deleted |
| `chat_work` | `task_id` (key), `conversation_id`. Links a coding task to its chat. Written in the transaction that creates the task |
| `cleanup_state` | One row: open since, and the number of the last deletion that waits for a checkpoint |

**`0007` (stage 6C, also used by 6D)**

| Table | Main columns and rules |
|---|---|
| `schedules` | `id`, `owner_id`, `name`, `kind`, `days`, `run_on`, `finished_at`, `local_time`, `steps`, `workspace_id`, `folder_identity`, `request_text`, `request_steps`, `revision`, `allowed_generation`, `allowed_digest`, `allowed_at` (local and UTC), `pause_reason`, `deleted_at`. `CHECK`: a search needs a project; `run_on` is filled exactly for "once". Triggers: no change of the definition while the schedule is allowed; a finished schedule can only be allowed after `run_on` changed |
| `schedule_runs` | `id`, `schedule_id`, `trigger` (`planned` or `manual`), `run_date`, `request_key` (always filled), `state`, `generation`, `digest`, `tries` (at most 2), `result`, `started_at`, `ended_at`, `chat_id`, `model`, `workflow_id`, `accepted` (default 0, set by "Allow again" for an ended plan). `CHECK`: planned has a date, manual has none (`NULL`, not empty text). Unique index on `schedule_id, run_date` **where** `trigger = 'planned'`, `UNIQUE (request_key)`, a unique index that allows one active run, and a trigger that refuses deletion |
| `schedule_work` | `subject_id` (chat turn or coding task, key), `run_id`. Used only in 6D for the money limits and for hiding. Never deleted |
| `schedule_limits` | One row per owner: `per_run`, `per_day`, `per_month`, all default 0, `latest_money_time`, `confirmed_month` |


### Upgrade: backup before the migration

Today the app migrates at once when it opens the database, without a copy or a question. `backup_daily`
cannot help: it needs an already migrated database. [ADR-0016](../adr/0016-user-driven-workflow-coordination.md)
demands your explicit permission and a checked backup. New in 6A:

- **Normal start:** if an existing database file needs a migration, the app stops with "Upgrade needed" and
  changes nothing. A new, empty database has nothing to save and starts as today.
- **Upgrade command**, which you start yourself:
  1. It takes the file lock, so nothing else writes.
  2. It refuses unless **Emergency Stop is active**. You press it in the old version before. Then the copy
     itself holds the active Stop, and an old copy that is put back cannot start paid work or a schedule by
     itself.
  3. It checks the free disk space and shows you the versions. You confirm.
  4. It writes a copy of the **old** database to `backups/pre-upgrade-v5-to-v6-<date>-<id>.sqlite`, opens it,
     and checks integrity, version and migration checksums against the old version.
  5. It tries the migration on a second, temporary copy and deletes that copy.
  6. Only then does it migrate the real database. If any step fails, it stops and changes nothing.
  7. It removes old leftovers of deleted text with one `VACUUM` and a checkpoint. If this fails, the database is
     still good, and the cleanup stays open and visible. The copy from step 4 still holds the leftovers.
- Afterwards you start the app and reset the Stop yourself.

These copies are never deleted automatically. The Notes page lists them (decision 3).

### The way back

1. **Switch off first.** `ENABLE_MEMORY=false` and `ENABLE_SCHEDULES=false` (both new, default false). The
   tables stay and nothing is lost. The privacy duties of section 5 keep working. This is the normal way
   back.
2. **Old app version.** It refuses a newer database. So you close the app, move the current file away
   **together with** the files that end in `-wal`, `-shm` and `-journal`, put the pre-upgrade copy back, and start the
   old version. It starts with Emergency Stop active. SQL is never
   undone in place, as ADR-0016 already demands.
3. **What step 2 costs you.** Read this before you reset the Stop:
   - Everything since the upgrade is lost: chats, notes and **budget entries**. The old app then believes that
     you spent less. Compare the spending with the provider first. If it cannot be cleared up, make no paid
     request until the next UTC month.
   - **Chats and texts that you deleted after the upgrade come back.** Delete them again.
   - Export your notes before.

### What an old database means

Two different cases: a **managed restore** (`restore_offline`,
[maintenance.py:128](../../src/ai_assistant/storage/maintenance.py#L128)) and a file that is **copied back by hand**.

| | Managed restore | File copied back by hand |
|---|---|---|
| Does the app know? | Yes. It has both databases and sets "restore waiting for review" and Emergency Stop | **Only sometimes.** See below |
| Notes and chats | The newer version of each note wins. Deletions of notes and chats are applied again | Deleted notes and chats, old texts and old cloud switches come back |
| Marks "laptop only" and "hidden from the phone" | Kept if either database has them | As in the old file. **A mark can be missing although the chat still quotes a note**, if you turned the cloud switch off after the copy was made. See step 4 |
| Schedules | **All paused.** Deleted ones stay deleted. One that exists only in the current database comes over as deleted | **Paused only if the old file holds an active Emergency Stop, or if the app noticed the old file.** Otherwise a schedule goes on as it was allowed then |
| "Last used date", now the run records | Records of both are kept. None counts as active | Newer records are missing. A free check may run a second time for the same day |
| Limits, confirmed month, latest money time | Limits 0, month not confirmed, the later time of both | As in the old file |
| Consents for chat, research and summary | None. They exist only in memory | None |
| Stored approvals of tools and coding | Blocked by Stop and the restore mark; open coding tasks end at the start. Older ones also expire after 5 or 15 minutes | Open coding tasks end at the start. Tool approvals expire after at most 15 minutes if the clock is right; a newer copy without active Stop can still hold one until you press Stop (step 3) |
| Reservations | "Sent" becomes "unclear" and keeps its money. "Reserved" is released ([ledger.py:366](../../src/ai_assistant/storage/ledger.py#L366)) | The same. **A request that was sent after the copy was made is unknown** |
| Spending, also the sum of scheduled money | Can be too low. **All paid work stays blocked** by "billing waiting for review" ([ledger.py:250](../../src/ai_assistant/storage/ledger.py#L250)) | Can be too low. **Nothing blocks paid work**, except in the two cases of the row "Schedules" |

**Can something outside the database show a copy by hand?** I looked for what already exists:

| What exists | Does it show an old file? |
|---|---|
| The phone's own file `.remote.db` beside the database. It stores the time of the last phone sign-in ([phones.py:572](../../src/ai_assistant/remote/phones.py#L572)). The main audit list gets a row for each sign-in ([controller.py:530](../../src/ai_assistant/remote/controller.py#L530)) | **Yes, sometimes.** If that time is later than the last sign-in in the audit list, the database is older. It works only if a phone signed in after the copy was made, is still paired, and the file was not copied back too |
| The login file `.owner.db`. It lists laptop logins ([accounts.py:46](../../src/ai_assistant/api/accounts.py#L46)) | Only a hint. These logins are not in the main database, so there is nothing to compare |
| Folder with patch backups ([workflow.py:2541](../../src/ai_assistant/coding/workflow.py#L2541)). The audit list knows the name of each used one | Only a hint. A failed patch also leaves a folder that the audit list does not know |
| File identity and creation time from Windows | No. *Tested:* after `copy /y`, `Copy-Item -Force` and a Python copy over the existing file, both are unchanged |
| Dates in the folder `backups` | No. It can be empty, because nothing calls the daily backup today |
| The bill of the provider | Yes, but only by hand. The existing tool [reconciliation.py](../../src/ai_assistant/llm/reconciliation.py) compares the ledger with an export that you download and finds usage that the ledger does not know |

**What the design does with it.** 6A uses the first row, because both values already exist. At the start, before the
schedules, the app compares them. If the phone's time is later, it activates Emergency Stop and says: "This database
may be older than your last phone sign-in." That pauses every schedule and blocks paid work until you reset the Stop.
An audit row remembers that you were told, so the same sign-in does not stop the app again. A crash in the middle of
a sign-in can cause a false alarm. That costs one reset. If the phone's file is missing or cannot be read, nothing is
compared. The app starts normally, and for an unreadable file it says that this check was not possible.

**Honest result:** in all other cases **a copy by hand is not detected.** Your rules "always paused" and "paid work
stays blocked" are guaranteed only for the managed restore. By hand, these steps are needed, in this order:

1. Close the app completely. Disconnect the internet. Set `ENABLE_SCHEDULES=false`.
2. Move the current database away **together with** the files that end in `-wal`, `-shm` and `-journal`. If a newer
   `-wal` file stays beside an old database, SQLite mixes both (tested by the reviewer). Put back only a complete copy
   from the folder `backups`. Leave `.owner.db` and `.remote.db` where they are.
3. Start the app and press **Emergency Stop** at once. Now every schedule is paused until you allow it again.
4. **First** turn off every cloud switch that you had turned off before, also for notes that you want to delete. This
   closes their chats again, and it also works while memory is switched off. **Only then** delete the notes and chats that you had deleted.
5. Set the three money limits to 0. This also works while schedules are switched off.
6. Connect again. Download the usage of the provider and compare it.
7. When the spending is clear, reset the Stop, set `ENABLE_SCHEDULES=true`, allow each schedule again and enter your
   limits. If it cannot be cleared up, make no paid request until the next UTC month.

**An existing gap: a managed restore cannot be finished today.** It sets "restore waiting for review" and "billing
waiting for review", and **no code ever clears** these two marks. While the first one is set, Emergency Stop cannot
be reset ([control.py:62](../../src/ai_assistant/runtime/control.py#L62)), and every model call, also a local one, is refused
([gateway.py:180](../../src/ai_assistant/llm/gateway.py#L180)). So after a managed restore **the whole app stays stopped**, not only
paid work. You can read, but not work. No code in `src` or `scripts` calls `restore_offline` today, so this cannot
happen by accident. **Do not use a managed restore before a reviewed "finish the restore" step exists.** That is
separate work in the existing code. It is not needed for 6A to 6D.

## 10. Threats

| # | Threat | Protection | What stays |
|---|---|---|---|
| T1 | Web page, file or tool output tries to become a note | No path to the save function. Only a browser click with visible text saves | You can paste bad text yourself |
| T2 | A note contains an instruction ("always approve") | Section 4: no permission code reads notes. Chat requests carry no tools | It can change the words of a reply |
| T3 | Wrong or old note | Source and dates visible, 180-day confirmation, used notes shown below the reply, correction in place | A young note can be wrong |
| T4 | Notes leak between projects or chats | Scope in the query, one fixed project per chat, folder identity, same answer for foreign and missing IDs | "Everywhere" notes are visible in every chat by your choice |
| T5 | A key or password is saved | Checks at save, correction and use. The error does not repeat it | Unknown patterns pass |
| T6 | A deleted or old note comes back | Overwritten text, unfinished cleanup is repeated at the next start, deletion row, newer version wins at a managed restore | Old copies and exports. A database file copied back by hand |
| T7 | A note reaches the cloud unseen, also inside an old reply | Switch, tick, full review, digest of the exact block. A chat that used a note without the switch is "laptop only" for good, checked on every way to the cloud and again directly before sending. Turning the switch off closes its earlier chats | What was sent while the switch was on. Text you copy by hand |
| T8 | Note or schedule text reaches the phone | Mark before the model gets the note, table in section 8, one shared check, no result text of steps that can quote other chats, marker test over all phone operations | Older text on a page that is already open, for a short time. Plain numbers in the status |
| T9 | A schedule repeats spending | Runs alone cannot spend. One run per day. Prepared work needs you and has three limits | You can approve several times yourself, up to the limits. Work outside the plan has only the USD 27 |
| T10 | A schedule is changed secretly | A change is refused while it is allowed (trigger). "Allow" is bound to the version you saw. Digest compared before each run. Audit row | A program with your Windows rights can edit the database file. This is an existing limit |
| T11 | Crash between "started" and "finished" | Recorded first, never started again by itself | One day may be lost |
| T12 | Clock or time zone is changed to get more runs or money | Run records are never deleted, one per date. Money: never backwards, and a new month needs your click | A wrong clock can use up a later day. A wrong month that you confirm opens one more monthly limit |
| T13 | Stop comes at the same moment as a start | Both are writes in one queue. Either the start sees the Stop, or the Stop cancels the registered run, and the run checks again before each step | A file read that already runs may finish. Its result is thrown away |
| T14 | Malicious website calls the new routes | Same session, origin and header checks as all current laptop routes | – |
| T15 | Many notes or runs fill the disk | 500 notes, 20 schedules, short results, text removed after 30 days | One small row per run stays |
| T16 | An old database makes spending too low or lets a schedule repeat | Managed restore: the whole app stays stopped. Upgrade copies hold an active Stop. The time of the last phone sign-in can show an old file | Most copies by hand are not detected. Steps in section 9 |

For T13 the order in the code matters: start the run's own task, register it with the gate, write the run
record, and check the Stop number again before the first step.

## 11. Dependencies

Sources, read-only: `origin/feature/P4-D` (Stage 5, offline part) and `origin/feature/P5-offline`. Neither is
in the base of this branch. On 2026-12-28 Stage 5 was not merged into `feature/P4`.
The local branch `feature/P4-stage5` (`c054d58`) merges `origin/feature/P4-D` onto `feature/P4`, and its work folder
holds uncommitted joining changes (see below). The entry condition below looks at the state that is finally merged into
`feature/P4`.

| File | Phase 6 | Phase 4 Stage 5 | Phase 5 |
|---|---|---|---|
| `src/ai_assistant/api/app.py` | 6A, 6B, 6C: routes, start and stop of the loop | Planned join | Planned later |
| `src/ai_assistant/api/schemas.py` | 6A, 6B, 6C, 6D | Only under a condition named in its document | Planned later |
| `src/ai_assistant/api/services.py` | 6A: "laptop only" checks, link of coding tasks. 6B: purpose of a call, notes in a chat message. 6D: link for paid turns | No change found | No change found |
| `src/ai_assistant/api/planning.py` | 6D: a plan stores its run | No | No |
| `src/ai_assistant/api/coordinator.py` | 6A: a phone request links only visible coding tasks. 6B: planning names its purpose. 6D: link to the run | **Changed** in the branch | No |
| `src/ai_assistant/api/workflow_routes.py` | 6D: paid steps pass the run on | Planned join: the paid steps move into shared functions. 6D uses those | No |
| `src/ai_assistant/api/events.py` | 6A: close the phone's streams of a chat | No change found | No |
| `src/ai_assistant/api/workflow_store.py` | 6A: leave hidden workflows out in the query, because the list ends after 30 rows | No change found | No |
| `src/ai_assistant/remote/controller.py` | 6A: compare the last phone sign-in at the start | Planned join | No |
| `src/ai_assistant/remote/phones.py` | 6A: give the time of the last sign-in to the check at the start | No change found | No change found |
| `src/ai_assistant/llm/gateway.py`, `src/ai_assistant/coding/broker.py` | 6A: last "laptop only" check before sending | No change found | No change found |
| `src/ai_assistant/api/__main__.py` | 6A: message "Upgrade needed" | No change found | No change found |
| `src/ai_assistant/coding/workflow.py` | 6A: link of task and chat. 6D: link to the run | Only under a condition named in its document | No |
| `src/ai_assistant/retrieval/admission.py` | 6A: last check before a web search | No | No |
| `src/ai_assistant/storage/*` | 6A, 6B, 6C, 6D | "No migration" | No change found |
| `src/ai_assistant/remote/permissions.py` | 6A, 6C, 6D: laptop-only list | Planned join | No |
| `src/ai_assistant/remote/confirmations.py` | 6A: delete waiting confirmations of a chat | Planned join | No |
| `src/ai_assistant/remote/chatting.py` | 6A: refuse notes, hide chats | No change found | No |
| `src/ai_assistant/remote/reading.py` | 6A: hide chats, tasks, coding tasks, workflows | Planned join | No |
| `src/ai_assistant/remote/tasking.py` | 6A: the same hiding | **New** in the branch | No |
| `frontend/src/phone/phone.component.ts` | 6A: reload the open detail, close and empty what no longer exists (section 8) | Planned join | No |
| `src/ai_assistant/config.py` | 6A, 6C: two switches | No change found | Planned later |
| `frontend/.../conversation.store.ts`, `chat.component.html` | 6B | No | Planned later |
| `tests/integration/test_remote_permissions.py` | 6A, 6C, 6D | Likely | No |

"Planned" comes from the documents of those branches. It is not code yet (A4).

**Stage 5 is still moving.** On 2026-12-28 its work folder held changes that are not committed. They already touch
files that this table lists as unchanged (`services.py`, `events.py`, `chatting.py`), files marked as planned or
conditional (`workflow_routes.py`, `coding/workflow.py`), and files not in the table (`runtime/control.py`,
`domain/tasks.py`, `tools/approvals.py`, and others). A new file `api/linked_actions.py` holds the shared functions
for paid steps, which 6D will use. A quick read showed no new way to a cloud service, and step results no longer go
to the phone. This is not final code, so it does not replace the entry condition below.

**What must be merged first**

| Stage | Needs first |
|---|---|
| 6A | Phase 4 Stage 5 merged into `feature/P4`. 6A starts from that state on its own branch (decision 6) |
| 6B | 6A |
| 6C | 6A, because of the upgrade command. Not 6B |
| 6D | 6B and 6C |
| Phase 5 | Not needed. Whoever merges second adapts the chat page. Phase 5 also plans to fix that a spoken text starting with `/task` can start a task. Phase 6 does not depend on it |

No Phase 6 stage is merged before Phase 4 is accepted.

**Entry condition of 6A, 6B and 6D.** Before the first line of code, compare this table and section 8 again with
the code that is **really merged** from Stage 5 and Phase 5, not with their documents. Write down the commit, each
changed shared file, each new phone operation and each new way to a cloud service. If something differs from this
design, correct the design first and show it to the owner. 6C does the same if Phase 5 was merged since 6A.

If another branch adds a migration first, the numbers here move up. A new decision record (ADR, next free
number) is needed before 6C, because ADR-0016 excludes a loop that works by itself.

## 12. Small stages

Every stage: own branch, own review, your approval before it starts, and the full existing test suite stays
green. No stage is approved by this document.

### 6A: Notes on the laptop

- **Entry:** Stage 5 is merged into `feature/P4`. The dependency check of section 11 is written down. You approved
  6A.
- **Scope:** save, see, correct, confirm, export, delete. Upgrade command. Real deletion, and the existing defect
  of leftover chat text is fixed. The marks "laptop only" and "hidden from the phone" with all their checks, ready
  before a note can be used. No model uses notes yet. **Useful alone, no cloud cost.**
- **Files:** new `storage/migrations/0006_memory.sql`, `storage/memory.py`, `storage/chat_limits.py`,
  `storage/upgrade.py`, `scripts/upgrade_database.py`, `api/memory_routes.py`,
  `frontend/src/app/features/memory/`. Changed: `storage/database.py`, `storage/migrations.py`,
  `storage/maintenance.py`, `storage/conversations.py`, `storage/ledger.py`, `api/app.py`, `api/schemas.py`,
  `api/services.py`, `api/events.py`, `api/coordinator.py`, `api/workflow_store.py`, `api/__main__.py` (message
  "Upgrade needed"), `coding/workflow.py`, `coding/broker.py`, `llm/gateway.py`,
  `retrieval/admission.py`, `config.py`, `remote/permissions.py`, `remote/confirmations.py`, `remote/reading.py`,
  `remote/chatting.py`, `remote/tasking.py`, `remote/controller.py`, `remote/phones.py`,
  `frontend/src/phone/phone.component.ts`, the page menu,
  `.env.example`, docs 04 to 08.
- **Tests, notes:** only a browser session can use the routes; the helper token and the phone are refused; keys are
  refused at save and correction; an edit on an old version is refused; a replaced folder with the same path blocks
  its notes; audit holds no text; the importer test.
- **Tests, real deletion.** Each one searches the raw database file, the WAL file and a new backup for a marker:
  delete a note; correct it; let it expire; delete a chat; a busy checkpoint, then a free one; the process is killed
  between deletion and checkpoint, then started again; a new backup during the open cleanup and after it; a managed
  restore; leftovers from before 6A after the upgrade. The page shows an open cleanup until it is finished. All of
  this also with memory switched off. Then turning a cloud switch off works and closes the earlier chats, and turning
  it on, saving and correcting are refused.
- **Tests, "laptop only"** (the mark is set by the test): each cloud way in section 5 is refused at the review and
  again directly before sending; a consent, a research approval and a coding approval from before the mark no
  longer work; the next request of a running coding task is refused; the mark is set **after** a research approval was used up,
  then zero further searches, page requests and redirects; the mark cannot be removed.
- **Tests, phone** (section 8): the marker test over all operations, with an open stream, an old cursor, an old
  request key and a waiting confirmation; a phone question in **another** chat about changes, patches, tests and open
  tasks; the page closes an open chat, task, coding task and workflow and clears all lists.
- **Tests, old file:** the phone's sign-in time is later than the audit list, then Stop is active before a schedule is
  checked; the same sign-in does not stop the app twice; no phone, no message; an unreadable phone file does not
  prevent the start and is reported.
- **Tests, upgrade:** a normal start never migrates an old file; the command refuses without active Stop and stops
  if the copy fails.
- **Exit:** all tests pass. The upgrade and the way back both work on a *copy* of your real database. You
  save, correct, export and delete a note, and restart in between.
- **Merge:** only after Phase 4 is accepted.
- **Way back:** `ENABLE_MEMORY=false`. Otherwise section 9.

### 6B: Notes in a chat

- **Entry:** 6A accepted. The dependency check of section 11 is repeated.
- **Scope:** choose the chat's project, tick notes that stay ticked, local and cloud requests, review, the two
  warnings before the first note.
- **Files:** new `api/memory_context.py`. Changed `api/services.py`, `api/schemas.py`, `api/app.py`,
  `api/coordinator.py`, `domain/conversations.py`, `storage/conversations.py`, `storage/records.py`,
  `core/api/api.models.ts`, `conversation.store.ts`, `chat.component.html`. No migration.
- **Tests, notes:** foreign chat, foreign project and deleted notes are refused with the same answer; a note changed
  between review and sending stops the message, also when only its cloud switch changed in another tab; ticks stay
  for the next message and are gone after a reload; a changed, expired or deleted note is unticked with a message
  and nothing is sent; each cloud message shows the full review; personal data is not sent to the cloud; the same
  request key with other notes is refused; every model type accepts the combined message; the request has no tools;
  restart sends nothing.
- **Tests, other paths:** the real routes of planning, research, cited summary and coding refuse notes, and the
  marker is in none of their requests. Notes with `/task`, another mode or the path without a model are refused.
- **Tests, "laptop only":** without your answer to the warning nothing is accepted; cancel changes nothing; a local
  reply quotes a note, then the switch is turned on, and still every cloud way of that chat is refused; a note is
  used with the switch on, then it is turned off, and that chat is closed too, also while it runs research or coding; two tabs at the same moment; the mark
  is saved before the model is called, also if the app is killed directly afterwards.
- **Tests, phone:** the marker test with a real note.
- **Exit:** tests pass with fake models. Then **one** cloud message approved by you, with its price shown
  first. If a local model is ready, one local message.
- **Way back:** the same switch, or the 6A version. Both marks and their checks are part of 6A, so they stay.

### 6C: Schedules with free checks

- **Entry:** 6A accepted. The ADR for the loop is accepted. If Phase 5 was merged since 6A, the dependency check is
  repeated.
- **Scope:** create, see, allow, pause, delete, "Run now", one-time schedules, history, missed runs. Two free
  steps. **No cloud cost.**
- **Files:** new `storage/migrations/0007_schedules.sql`, `storage/schedules.py`, `runtime/scheduler.py`,
  `runtime/scheduled_steps.py`, `api/schedule_routes.py`, `frontend/src/app/features/schedules/`, the ADR.
  Changed: `api/app.py`, `api/schemas.py`, `config.py`, `storage/maintenance.py`, `remote/permissions.py`.
- **Tests:** every row of the table "What happens when…" with a fake clock; a wrong clock, then "Allow
  again", then the real date that already has a record; every rule for manual runs and one-time schedules in
  section 6, also with a time zone change and a date in the past; a real process that is killed before and after the
  record; Stop at each point of a run, from laptop and phone, and the loop still lives afterwards; a search
  thread that does not end blocks a second try and a new run; reset does not allow a schedule; "Allow" from an
  old tab is refused; two schedules at the same time; no step reaches the gateway, coding, money or approvals;
  a restore keeps the records of both databases, also with a schedule that only one of them has and with an
  active run in each; a failing loop leaves chat usable; with `ENABLE_SCHEDULES=false` see, pause and
  delete work, and create, allow and "Run now" are refused.
- **Exit:** tests pass. Three real days on your laptop with one daily schedule, including one sleep, one
  restart and one Stop.
- **Way back:** `ENABLE_SCHEDULES=false`. The loop does not start.

### 6D: Prepared steps that wait for me

- **Entry:** 6B and 6C accepted. The dependency check of section 11 is repeated, above all for plans and phone
  operations of Stage 5.
- **Scope:** request text in a schedule, "Ready for you", Open, limits per run, day and month, confirmed month.
- **Files:** changed `api/planning.py`, `api/coordinator.py`, `api/workflow_routes.py`, `api/services.py`,
  `coding/workflow.py`, `domain/conversations.py`, `storage/conversations.py`, `storage/ledger.py`,
  `storage/schedules.py`, `runtime/scheduler.py`, `api/schedule_routes.py`, `api/schemas.py`,
  `remote/permissions.py`, `remote/reading.py`, `remote/chatting.py`, `remote/tasking.py`, the schedules page.
  No migration.
- **Tests:** chat, unclear, restricted and "continue" texts are refused when saving; Open twice, in two tabs
  and with another model; the new chat is never visible on the phone; crash during Open; Open after Stop is refused; no approval exists before Open; each
  limit alone and together with USD 27; unclear requests count in full; removing old result text does not
  change the monthly sum; every row of the clock table in section 7; two
  paid requests at the same moment stay inside each limit and do not look like a clock that went back; with schedules
  switched off a limit can be lowered but not raised; a new month without your click reserves
  nothing; after a managed restore no money; planning, summary and coding cannot reserve money without the link; a connected plan
  keeps its run; each plan state gives the result in the table of section 7; "Allow again" after a cancelled
  plan works; the phone marker test with a coding task.
- **Exit:** tests pass with fake providers and test databases. In your real app all three limits stay 0, and a test
  shows that a prepared paid step is then refused. **Only after you accepted 6D** you set USD 0.50, 1 and 5. The first
  paid prepared step after that is watched: one step, approved by you, then the ledger is compared with the provider.
- **Way back:** set all limits to 0, or remove the request text. 6C keeps working.

### 6E: Tests of a project on a schedule (only named, not designed)

Idea: run the tests of one approved project at a set time and tell you the result on the laptop. The coding part
already copies a project to a throw-away folder and runs a fixed test profile
([workflow.py:396](../../src/ai_assistant/coding/workflow.py#L396)). That runs today only after your approval. Running
tests means running **code of the project without you**. So this must be solved first, in a design of its own:

1. **Isolation:** the test program must not read other folders, keys or the app's database. It needs a measurement
   on your laptop, not only a setting.
2. **No network:** proven with a count of zero connections.
3. **No code changes:** only in the copy. The original must be unchanged, checked with hashes before and after.
4. **Time limit:** the program and everything it started must really end, also after Emergency Stop, sleep and crash.
5. **Limits** for memory, disk space and the size of the output. The output can hold secrets or instructions and is
   only data.
6. **Permission:** what exactly you allow for many runs. Section 7 allows only free reading steps today, so this
   needs a new decision by you.
7. **Notice on the laptop:** what it shows, and that it shows no project text on a locked screen.

After the last approved stage: a final acceptance of the whole phase by a fresh reviewer.

## 13. Decisions of the owner

Decided on 2026-12-28. These decisions approve the design rules. They do **not** approve building.

| # | Question | Decision | Rejected |
|---|---|---|---|
| 1 | Which notes does a chat model get? | **A.** Only notes I tick | B: all notes of the project are ticked (easy to overlook one). C: the app chooses (hard to check) |
| 2 | What may become a note? | **A.** What I type, and my own messages | B: also text from model replies (foreign text can enter memory) |
| 3 | What happens to old database copies when I delete a note? | **A.** They stay, and I delete them myself | B: deleted at once (no safety copy). C: deleted after 30 days |
| 4 | What if a planned time was missed? | **A.** Up to 2 hours late on the same day | B: never late. C: always when the app opens next |
| 5 | May a schedule contain paid work? | **B.** It may prepare it. I open and approve every step. Limits: USD 0.50 per run, 1 per UTC day, 5 per UTC month, inside the existing USD 27. The USD 3 reserve is not touched. The limits stay 0 until 6D is accepted | A: only free checks. C: it spends alone |
| 6 | When may building start? | 6A **may be built** on its own branch after Phase 4 Stage 5 is merged into `feature/P4`. It is **merged** only after Phase 4 is accepted. This does not approve building now | After all of Phase 4. After Phase 5 |

What stays after these decisions:

- Decision 3: deleted text lives on in old copies until you delete them. The Notes page lists them.
- Decision 6: 6A is built while Phase 4 is still open. Later stages of Phase 4 can change shared files, above all the
  phone. So the marker test of section 8 is repeated directly before the merge. AGENTS.md allows work only in the
  active phase, so the start of 6A needs your separate, written approval.

### Gates

| Before | Gate |
|---|---|
| 6A is merged | The upgrade and the way back work on a copy of the real database. |
| Anybody uses a managed restore, and before Phase 7 is accepted | The restore can be finished, including its two "waiting for review" marks. |
| 6D is accepted | The clock rules of section 7 are tested, and the owner accepts in writing that the USD 27 limit trusts the laptop clock, or this is fixed. |
| Phase 7 is accepted | The owner decides again about database files that are copied back by hand. |

## 14. Assumptions

| # | Assumption | Check in |
|---|---|---|
| A1 | 1,200 bytes of notes fit inside the own size limit of every model you use. If not, the review refuses the message and says why | 6B |
| A2 | A local model may not be ready on your laptop. Then notes in chats work only with a cloud model, and only notes with the cloud switch. 6A and 6C are useful without any model | 6B |
| A3 | The timer of the event loop counts sleep time on your Windows laptop. It uses `GetTickCount64` on this Python. The behaviour after a real sleep was not tested | 6C |
| A4 | Planned changes of Phase 4 Stage 5 and Phase 5 come from their documents and can still change | Before each stage |
| A5 | **Confirmed in tests** for deletion, correction, a busy checkpoint, a crash and `VACUUM` (section 5). Still open: the same on a copy of your real database and after a managed restore | 6A |
| A6 | `secure_delete`, the checkpoint and one `VACUUM` are fast enough for your database size. Not measured | 6A |
| A7 | The laptop has room for two extra copies of the database during an upgrade. The upgrade must check this first | 6A |
| A8 | One owner and one laptop, as today | – |
| A9 | The local time that Python gives follows a Windows time zone change while the app runs. If not, the app reads it directly from Windows, without a new package | 6C |
| A10 | The numbers (500 notes, 500 characters, 5 notes, 1,200 bytes, 180 days, 2 hours, 60 seconds, 30 days, 20 schedules) are starting values, not measurements | Each stage |
| A11 | Windows keeps the identity of a project folder while it stays on the same drive. A copy, a restore from another disk or a new checkout gets a new one. Then you choose the project again | 6A |
| A12 | Stage 5 adds no way to the cloud beyond those in section 5, and all its phone operations can use the shared check. Seen in its branch, not in merged code | 6A |

## 15. Review

Fresh reviewers, who did not write this document, compared it with the code. They changed nothing in the project, and
its own tests were not run. A few SQLite tests used test data only.

| Round | What | Critical | High | Medium | Low |
|---|---|---|---|---|---|
| 1 | First text, attack on sections 4, 6 and 7 | 0 | 7 | 19 | 9 |
| 2 | Corrected text | 0 | 0 | 1 | 6 |
| 3 | After the owner's 12 corrections, a new reviewer, attack on points 1, 3, 9 and 10 | 0 | 2 | 7 | 9 |
| 4 | The reviewer of round 3 checked the corrections and attacked the new rules | 0 | 0 | 0 | 5 |
| 5 | Fresh reviewer checked sections 5 to 9, 11, and code statements at `9500d45` | 0 | 0 | 1 | 2 |

Round 4 confirmed that all 18 findings of round 3 are corrected, and its five Low findings were applied. Round 5
checked those changes and the Stage 5 note against the code; its three findings (pre-6A coding task hiding in
section 8, recent-copy approval state in section 9, and Stage 5 file classification in section 11) were corrected.
