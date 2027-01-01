# ADR 0020 — Voice as a second input for the same typed actions

**Status: PROPOSED (2027-01-01).** Not accepted by the owner. It builds on
[ADR-0018](0018-typed-computer-actions.md) and [ADR-0019](0019-typed-file-changes.md), which are also still proposed.
The full design is in [P5_VOICE_COMMANDS.md](../phase-5/P5_VOICE_COMMANDS.md).

## Context

The owner wants to say the commands that they type today, for example "open YouTube" or "lock the laptop".
A microphone cannot prove who spoke. Another person, or a video, can be heard. The recogniser can mishear names
and numbers. Typed lock runs without an approval today ([ADR-0018](0018-typed-computer-actions.md)).

[ADR-0006](0006-local-first-hybrid-intelligence-and-conversation.md) and
[ADR-0007](0007-windows-interactive-execution-and-local-voice.md) planned spoken chat: a confirmed transcript goes
through the same conversation engine. That part exists as code, but it stays off, and VOICE-02 (the test with the
real microphone) is BLOCKED.

## Decision

The owner decided on 2027-01-01: **1A 2A 3A 4A 5B 6A 7A.**

| # | Question | Decision |
| --- | --- | --- |
| 1 | Press for a listed website, program or file | Yes, one press after reading the text |
| 2 | Spoken lock | Its own approval window, so two presses |
| 3 | Spoken text that is not a command | Nothing is sent. The owner corrects or deletes it. |
| 4 | Microphone button | Hold to talk |
| 5 | WhatsApp by voice | Yes. The owner types the colon after the name. |
| 6 | Recogniser | Keep `tiny.en`. Decide with 40 of the owner's own commands. |
| 7 | `feature/P5-offline` | Merge all of it, connect only what is needed |

### Voice is only a second input

- The microphone only fills in a text field. Nothing runs before the owner has read the text and pressed
  "Use this text".
- From there it is the same command as a typed one: the same fixed parser, one-use grant, policy, approvals, audit
  and Emergency Stop. There is no second way to Windows, no AI in between and no guessing of names.
- One new route, for a signed-in page on the laptop only, calls `ComputerControl.command` and nothing else. The route,
  not the page, marks the command as spoken. The mark is part of the stored request.
- The phone gets no voice, no spoken command and cannot approve one.
- Push to talk only. No wake word and no continuous listening.
- Recognition only on this laptop. No sound leaves it and none is stored.
- A switch "Voice commands" in Settings, off by default.

### A spoken lock needs an approval

- Typed lock stays R1 and runs directly.
- Spoken lock is a separate tool, `computer_lock_spoken`, with risk R3. It does the same job. R3 always asks, and the
  approval works once.
- A separate tool is needed because the policy refuses a step whose risk differs from its tool.
  `policy.py` and `approvals.py` stay unchanged.
- No spoken word approves anything. Sleep, unlisted websites, every file change and WhatsApp already have R3.

### Spoken chat is postponed

- Decision 3A: spoken text that is not a command goes to no chat, model or plan.
- Decision 3A applies to the new voice commands. The spoken chat of ADR-0006, ADR-0007 and
  [ADR-0009](0009-phase2-direct-lpac-and-voice-architecture.md) is **postponed**: it is not extended, and the new page
  does not get it.
- The old page's existing spoken chat stays as it is: off by default like all voice, and only in the mode Conversation.
  So, when it is switched on, spoken words can still reach the chosen model there. Ending it is left to a later ADR.
- Spoken text that reaches the message route is accepted only in the mode Conversation. Any other mode is refused before the recording is used. So a spoken
  `/task ...` can never start a task ([design, section 5](../phase-5/P5_VOICE_COMMANDS.md#5-the-task-problem)).

## Consequences

- The owner must read every recognised text. Studio cannot notice that it misheard, or that someone else spoke.
- Every spoken command needs at least one press, and a spoken lock needs two.
- Windows Voice Access and Windows voice typing (Win+H) are outside Studio. They must stay off while computer control
  is used, because Studio cannot tell them from a hand.
- The hands-free parts of `feature/P5-offline` (wake word, detection, spoken replies) are in the code but not
  connected. Connecting them needs a new decision.
- Merging to `release1` and switching anything on still need the accepted Computer Control parts and VOICE-02.
