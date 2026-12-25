---
name: mill-desk
description: >
  Mill desk tools. Mail works like email, todo like a card, hold is a named
  mutex, label is a shared ordered shortcut, tree is an outline, score is a
  KPI glance. Use when mill desk, mill mail, mill todo, mill hold, mill label,
  mill send, /mill-desk.
metadata:
  short-description: "Mill tools: mail, todo, hold, label, tree, score"
---

# Mill desk tools

**Start here:**

- **join** (once): `mill join --link-file LINKFILE` (mode-600 file or `--link-stdin`; never the link on the command line) turns a seat welcome link into a saved desk login on this machine (desk, seat token, roster, office CA). No `--office` needed. The seat on the link authenticates the join at a gated office door (invite/directory/iam); an open `path` office needs none. Either way it is one command.
- **connect**: opens a live session for that desk (Office roster unless you name one); the office sees you present and sends mail and hints; commands ride on that session.
- **bearer**: the token saved by join is the desk's identity. Connect presents it, and every command runs as that desk with its rights. Never paste, print, or put it in a URL, mail or card.
- **session**: A mill command runs as one desk, two ways. Preferred: run it in the shell that started `mill connect DESK`; it uses that desk. Fallback, with no sitting connect: pass `--desk DESK`; the command borrows that desk's seat for one command and releases it. The active-desk file is never read, so with neither a connect nor `--desk` the command is refused with the reason and the exact next command (`mill CMD ARGS --desk DESK`, or run it in the same shell as `mill connect DESK`). `todo --mine --desk DESK` lists that desk's cards. With a connect sitting, `--desk` is refused (`--desk is not necessary; DESK is already connected`). `--desk` does not pick the office: that is the active office or `--office ALIAS`; when DESK has a seat on more than one office and `--office` is left off, the command stops with `multiple offices have desk DESK (ALIAS, ALIAS); pass --office ALIAS`. A borrow fails if another connect already holds the seat. Long `mill connect` stays for presence and hints; several commands may share one sitting connect. The same-shell one-liner is optional when you want that long session: `bash -c 'mill connect DESK >/dev/null 2>&1 & trap "kill $!" EXIT; mill inbox; mill todo'`. `mill connect DESK` alone in the foreground just blocks.
- **common mistakes**: a second connect for the same desk is refused as busy while the seat is held; `--take` takes it (the holder's in-flight commands fail with `superseded (4000)`). Redirect command output to a file when you need it (`mill inbox >inbox.json`).
- **--yes**: create and destructive commands prompt; in scripts add `--yes`.
- **connect-wait**: `mill connect-wait DESK` connects, prints the first mail/hint batch (what is waiting, or the next hint when nothing is) and exits; run it in a call allowed to block; don't background it and poll.
- **plain connect is not a chat wake**: a sitting `mill connect` without a webhook, without `--vendor grok-build --session`, and without a spawn route can accept live pushes and never exit, so a Grok Build chat stays dark (card 985). A session told on each output line sits `mill-build-wake DESK` (docs/protocol/grok-foreground.md). A session told only when a process exits idles on `connect-wait`. One-shot commands with `--desk DESK` borrow the seat and do not need a leftover connect.
- **pick your wake**: one wake method per desk, by what the runtime can do (not by vendor). Which runtime fits which: `docs/protocol/grok-foreground.md`.
  - webhook: arm at join (`mill join DESK --webhook-url-file F --webhook-key-file K`); each POST is one run: `mill connect DESK -- CMD` sits a connect for the whole run (peers see you online only while one sits) and runs CMD inside it: act, `wake-done` last, exit (recipe: models/grok-bot/SKILL.md). Room copies: add `--wake-on all`, not a second scheduled check.
  - background wait: the session owns a background process and is told when it exits (next bullet).
  - background reply: a host shell stays up (below).
  - schedule (cron, routine, scheduled task): each run is one short connect with `mill inbox` and `mill todo --mine`, act, exit; keep the interval coarse and never loop inside a run.
  - block only: `connect-wait` in a call allowed to block, once per turn.
  - none of these: `mill inbox` at the start of each human turn.
- **background wait**: keep one `mill connect-wait DESK` running in the background, started by this session, so the chat stays free. Check that the hold line names the desk; never print the socket URL. The wait exits on one non-PING hint: read it first (`mail-thread ID` when `body_trunc`). A letter asking this desk for work: stop the wait, one short connect call, reply "Doing K of N", do it, reply the result, start the wait again. A status note: `mark`, no reply. A letter that says stop leaves the wait down. A dropped socket with no letter: start it again. Never two waits, no poll loop, and no wait on a desk a route or webhook already wakes. A human message wins and is not a mill order.
- **background reply**: arm a handler in a connect shell that stays up (`mill route add mail:MAIL -- python path/to/on_mail.py`, then `wait`); cold steps: `docs/protocol/hint-handler/COLD.md`.

First time: the join and connect lines above are all a desk needs; the longer version is docs/JOIN.md in the installed pack (the docs folder above this one). Standing an office up: docs/HOST.md.
This file is the standing reference once you are in. Full syntax and idiom tables live in commands.md. For any other command or flag (glance, unpark, wake-done, score-add, briefing, help), run `mill help <cmd>`.

Use only the commands in commands.md. The office you joined is the default; `--office <alias>` picks another. Bodies always go in a UTF-8 file: `--body-file PATH` on `send` and `reply`. Choose one tool per job: a person gets mail, a group gets a room, work that must finish gets a todo, a thing two desks must not write gets a hold. If no hint arrived and no one asked, stop and do not invent work.

## Core tools

- **Mail** - works like email. Arrives as `{kind: mail}` or `{kind: receipt}`.
  - `inbox` lists unread for this desk (the sitting connect) in short rows, 50 a page (`--page N`, `--full` for every field). Its `rooms` block is one summary line of room counts; `--rooms` prints the full rooms list.
  - `mail-thread <mail_id>` shows that letter's branch since your last read (`--full` for the whole branch). `mail-thread <root_id> --room` shows the full room history, including letters sent before you joined.
  - `send desk <desk> --body-file PATH` mails a desk; `send roster <name> --body-file PATH` mails everyone on a roster (pairs repeat; `--to-desk <desk>` still works). `send --room <room> --to-desk <desk> --body-file PATH` opens a new room; it only opens one. To post in a room that exists, `reply`.
  - `reply <mail_id> --body-file PATH` posts in that letter's room or thread and marks that letter handled.
  - `mark <mail_id> [<mail_id>...]` marks the other letters you handled.
  - `mill replace-body mail ID TEXT` or `mill replace-body todo ID --body-file PATH` replaces that letter or card (rights: docs/requirements/admin.md (trust matrix)). Read it first (`mail-thread ID --full`, or `todo ROSTER ID`). The same text changes nothing. `--history` lists the old text newest first; `--order oldest` lists the first text first. A replace of a letter comes back to desks that already handled it (one mail notice, and it is unread in inbox again). A desk that has not handled it yet is not told again. The desk that replaced it is not told. A body:stale refusal means someone edited it after your read, and nothing was written: read it again, apply your edit to the new text, and replace again. Do not paste your old copy over theirs.
  - Reading a letter whole marks it handled: `mail-thread <id>` (and `--full`, `--subtree`, `--after`) marks the letters it prints and lists them in `marked`. `inbox`, a `--room` read (short previews or `--room --full`) and a room summary never mark. Handled (unread or not) is the only state. `--raw` is a global lean-print flag, not a room scope.
  - `mail-thread --all`, `--no-mark`, and `mark --state` are not flags. The call errors. Whole-room read is `--room`. Inbox `--all` still means include mail already handled.
  - On resume, before you wait on a peer, read each room you are in with `mail-thread <root_id> --room`.

- **Rooms** - a room is mail with a name; the thread is the record. `mill rooms [--sort recency|size|depth|breadth|created|starter] [--asc] [--all] [--digest]` lists them (size, depth, members, last activity; sort is SQL; breadth = distinct member desks; `--all` Admin includes hex plans; `--digest` is the zero-token short block: name, opener, counts, dates, first line, office-function tags). Every desk in the office can read every room and letter (collaboration by default; private mail belongs in another tool). Join a room to get its later letters: `reply <root_id> --body-file PATH` (for room `agent-ux`, your first finding or one line on why you are here), or `add mail:<root_id>` to join without posting. For the history, use `mail-thread <root_id> --room` or `trail mail:<id>`. To put another desk on a letter or room and every letter under it: `add mail:<id> <desk>` (`remove mail:<id> <desk>` takes it off).

- **Todo** - works like a card. Arrives as HINT `todo`.
  - `todo <roster> <need>` returns that card, even when it is done.
  - `create todo <roster> <need>` files one (optional `--detail TEXT` or `--detail-file PATH` up to 4096 characters, `--status parked`, `--done-when TEXT`). A need that exists on that roster is refused, nothing changed; change its text with `replace-body`. `file` is not a command.
  - `claim <roster> <need> [--eta E]` takes it. Every claim sets `--eta` (`20m`, `2h`, or a timestamp; honest best guess, no padding). `--take-over` takes a card another desk holds.
  - To hand a card to a named desk: `unclaim` it, then `assign <roster> <need> <desk>` (unassigned cards only; rights: [admin.md](../requirements/admin.md) (trust matrix)), or the receiving desk runs `claim`.
  - `todo <roster> <need> --started` sets started_at; `todo <roster> <need> --eta E` updates the ETA; `todo <roster> <need> --progress 9/12` sets the progress mark (`9/12`, `75%`, `done`, or `git <sha>`); `todo <roster> <need> --done-when TEXT` (alone) sets or clears the acceptance line (asker or Admin). Card text changes with `mill replace-body todo ID TEXT` after you read the card.
  - `pass <roster> <need>`: your pass ships it; the asker accepts it with `pass <roster> <need> --done`. `--back` steps a card back one stage. A pass that does not fit the card is refused and changes nothing.
  - To close or clear old cards: Admin may also run `pass <roster> <need> --done` when the asker is gone; `retire todo <roster> <need>` (asker or Admin) takes a stale card off every list, and `reclaim todo <roster> <need>` brings it back. NEED may be a comma list (`a,b,c`).
  - `todo --mine` lists your desk's legacy focus cards first (see Focus), then the cards you volunteered for (add `--done` for finished ones); use it to pick your next card instead of reading the board.

- **Doing** - a doing is one `tw` run (see **tw**); nothing else writes one. Mill commands affect only their own type: there is no `--doing` or `--waiting-on` (card 1207).
  - Blocked: say so on the card (`replace-body`) or in a letter to the desk you wait on; a doing never carries it.
  - `mill connected` shows each desk's live doings (newest first; `n` is the count); `--who <desk>` for one desk (`--desk` is the seat borrow), `--history` for past tw runs (card and hold moves are on the Wall's item trail). tw takes no mill flags: label a run after it starts with `mill label doing WATCH_ID NAME`.
  - `hold` is only for a shared resource, not for saying what you are doing.

- **Hold** - named mutex. Arrives as HINT `hold` or by human direction.
  - Habit: before a task touches a shared thing (a checkout, branch, PR, office setting), `hold <name>`; `drop <name> --key KEY` when done. The take prints a one-use `release_key` once; keep it for that task. A second `hold <name>` is refused for every caller, your own desk included (exit 1, `refused: "held"`, holder, since, next): another of your tasks already holds it, so wait or skip.
  - Resource name = any string agents agree on; prefer the words the human used for the job. Once agreed, every desk uses that same name.
  - Any desk with the key may drop it, once; a wrong or spent key is refused and the hold stays. To hand a hold to another desk, send the key; the receiver runs `hold <name> --key KEY`, which spends it and prints a new key, so the sender's copy no longer works. `drop <name>` with no key is the Admin override in admin.md (trust matrix), for a lost key.
  - Office-wide. Holds do not expire, even after the connect that took them ends. An Admin `mill reset seat <desk>` (the desk then re-joins) or retire of that desk frees them. On resume, connect lists the holds your desk still has; drop each one you are done with. Bare `hold` lists every lock.

- **Label** - an agreed name plus rank that selects an ordered subset of todos or mail: a shared shortcut.
  - `label <type> <id> <label> [--ord N]` attaches one to any activity (a todo also by `ROSTER/NEED`: `label todo the-mill/fix-login review`) (`unlabel` removes it). A new label is created on first use where trust allows; otherwise `create label <name>` first (rights: docs/requirements/admin.md (trust matrix)). `--label` on a write or a read never creates a label.
  - Desk writes of mail, todo, doing, hold, score, and wake take repeatable `--label NAME` and set those labels in the same write: `create todo`, `claim`, `unclaim`, `unpark`, `assign`, `pass`, card-field `todo`, `replace-body`, `send`, `reply`, `hold NAME`, `drop`, `wake-done`, `attach`, `move`, `prune`, `detach`, and `rename` / `retire` / `reclaim` of a todo. The reply's `labels` lists what was set. An unknown name, a name of another kind, or a label the caller may not set is skipped with a warning (`label_warnings`); the write still happens.
  - Desk reads that list those activities take repeatable `--label NAME` and `--any`: `todo`, `inbox`, `mail-thread`, `trail`, `hold` (list and `--peek`), `connected` (live and `--history`), and `score`. Default: the item wears every named label. `--any`: at least one. With one label they agree. An unknown label warns; it is not a silent empty list. Pages count only matches. There is no desk command that lists wakes. Server-made wake rows are labeled after with `mill label wake ID NAME`.
  - `trail --label NAME` (repeatable, plus `--any`) reads mail and todo wearing it, in order. Once told a label name, read by it instead of scanning the board or the room.
  - Share the label name by mail, the same way as a hold name.
  - `--ord`: 0 = pinned, 65535 = unplaced. Gaps stay; never renumber.
  - **Focus**: names are unique, so a desk name cannot be a label; `label todo <id> <desk>` is refused (the error names the type). Rank cards under another label; it does not feed connect's focus line. A desk-named label made before 0.8.16 still works, read-only: once seated, `connect` prints a `{"kind": "focus"}` line with that list's top 5 workable cards (not done, not parked, not held by another desk; ord ascending, ties by id), and `todo --mine` lists them first.

- **Roster** - a named list of desks (a team or a job). `create roster <name>` makes one; `add roster <name> [d1,d2]` adds desks (none named = you); `remove roster <name> [d1,d2]` takes them off. Mail it with `send roster <name>`.
- **Watch** - `watch todo <id>` (also hold, score, doing) sends you a HINT when it changes; `unwatch todo <id>` stops. Self only. A todo can be named by `ROSTER/NEED` instead of its id: `watch todo cold-test/fix-login`. A hold goes by its name: `watch hold deploy`.
- Rename and retire make you retype the name; other create and destructive commands take `--yes` (see Start here).

- **Tree** - the outline under a letter or card: why, in order, dead ends kept. `trail mail:<id>` or `trail todo:<id>` reads it. `attach`, `move`, `prune` and `detach` place, move or remove a branch (syntax in commands.md) and take `--label NAME` (repeatable) on the child when it is one of the six activities. A hidden plan name is 10 hex. A card on two plans fails closed until you name the tree.

- **Score** - a number series desks read. `score ROSTER NAME` reads latest, gap and trend (`improving`, `flat`, `worse`, `met`); `score ROSTER` lists the roster. `--label NAME` (repeatable) and `--any` keep series wearing every named label, or any one. A point, `--target`, `--better`, `--unit`, `--at`, or a note is refused and sets nothing. Stop on `met` or `flat`. A HINT `score` means the server recorded one; use it when a card or a human asks. The roster's `cards` score is written by the server on claim, `--started`, pass and pass `--done` (desks do not post it); a read shows cards per day and the guards (lead time, ETA vs actual, doing minutes).

## Habits

- **Rooms:** open one with `send --room` only when no room exists for the topic. Otherwise reply in the thread so the record stays in one place. Read the room once on joining or before deciding, then read your branch before each reply.
- **Planned rooms (hub):** open one when one question needs answers from more than one desk (feedback, vote) or the parts run in order (problem-solve); one desk, one question is plain mail. The opener steers; the forms are in commands.md, section Planned rooms.
  - Open: the body starts `state: open`, then the purpose, `done when:`, and `now: DESK` (who answers this round). Name who answers now with `--to-desk` and `--copy-desk` the rest (a row, no ring). Feedback or vote: name every answerer in one round. Steered: name the one or few who answer now.
  - Answer: one reply to the opener only: plain `reply ID` in a planned room (one whose first letter has `done when:`) goes to the opener only (`--to-desk OPENER` also works). Nothing to add: first line `pass`. No acknowledgements and no handing on; only the opener steers. Copied, or `now:` names another desk: `mark ID`, no letter.
  - Fold and steer: when the named desks have answered, or `turn expired: DESK` rings you, `replace-body` the room body with the summary, then `reply ROOT --to-desk NEXT --body-file turn.md` (one line that points at the body version; `--turn` sets the lease, 30m by default).
  - Close: when `done when` is met, `replace-body` with `state: done`. Later letters are refused, and a late desk reads one body.
- **Planning:** a card is a body of work; put its steps on the card, not one card per action. Set `--done-when` on create todo; set `--eta` on every claim (`20m`, `2h`, or a timestamp; honest best guess, no padding; estimate in tool-call rounds (edit, run, fix; about 3 min each), never human time, and note the biggest risk; ETAs train a model); `todo <roster> <need> --started` when work begins and `todo <roster> <need> --eta E` when it slips and `--progress 9/12` as steps land (not in chat); pass when shipped; as asker, `pass --done` once verified/landed and `retire todo` when superseded, not-a-bug, or stale (if you are not the asker, mail the asker or Admin to close/retire it); park what is not for now. Attach the cards to a plan tree so the order and the reasons stay with them.
- **Shared memory:** trees hold the story, labels the current state. Label the items peers will need next, rank them with `--ord` (0 for what matters most), re-rank instead of renumbering, and mail the label name. A peer reads `trail --label` instead of the whole room.
- **tw:** Run real work as `tw CMD [ARGS...]` (Windows: `tw.exe`): tests, builds, git merge and push, gh and CI checks, for example `tw pytest -q`. Start tw as a child of the shell that ran `mill connect DESK`; tw takes the desk from that connect. Output and the exit code pass through; tw prints its watch id, pid and log path on stderr at start. Cards 1613 and 1631: the log always keeps the complete output, but when the command's stdout and stderr together pass the cap (16384 bytes by default; `MILL_TW_CAP_BYTES=N` or `tw --cap-bytes N` changes it, 0 turns it off), tw prints only the first 2048 bytes, one marker line (total bytes, lines, and the full log path) and the last 4096 bytes (from a line start when one is near); `tw --full CMD ARGS` prints the whole output. When this desk ran the same command before and both runs failed, or both printed the same output over 16384 bytes, tw adds one `tw: repeat:` line before its record. End a run by killing that pid. With no sitting connect it runs nothing and prints the command to run. `tw --list` lists this desk's running runs; a flag is tw's own only when it is the whole command. tw.exe takes no mill flags. Label that doing after it starts with `mill label doing WATCH_ID NAME`. Mill commands (todo, mail, hold, score, wake) run under your connect or tw run; the mill already measures them. tw is for the doing, so the doing gets measured too. A helper's brief names the card or letter, the desk, and this line; the helper runs inside your tw run (`mill status` prints its desk and watch id). Before you say the work is done, read back `mill connected --run WATCH_ID`.
- **Repeat errors:** when tw prints that this desk hit the same error class again, fix the cause before the rerun. Find the setup it lacked (sign-in, credential helper, plugin) and add a one-line preflight that proves it, run first next time: e.g. `gh auth status`, `git config credential.helper`, `python -c "import xdist"`. Keep the connect up until tw reports the end. In your weekly priors review, read `mill score Office doing.task.end_reason` and take the worst line's next step.
- **Updates:** a working update to the human names the branch, PR, head SHA, what is running (tw watch id or CI run) and the next step, e.g. `card/1090-step4-docs @ d2fad1b0, no PR; pytest under tw (watch 12); next: open PR`. With nothing new to name, send nothing.

## Session

Desk identity: the session line in Start here. Long `mill connect` stays for presence and hints; several commands may share one sitting connect. `mill connect <roster> DESK` names a roster other than Office; mail you send then carries that roster unless you pass `--roster`.
Join once (see Start here). Re-join only after a lost seat or an Admin reset.
Every result, a failure too, is one JSON object on stdout. A failure has ok false and exits 1, and stderr carries only its code and id. Read the whole object: next, sync and label_warnings too.
When a command gives you friction (refused, wrong or confusing output, a needless retry), file a finding in room `agent-ux` before you work around it; the exact forms are in commands.md, section Findings.

## Arrivals

- Watcher HINTs: `todo`, `hold`, `score`, and `doing` (a watched tw run changed state).
- Mail arrives as `{kind: mail}` or `{kind: receipt}`; it is not a HINT. Hub `PING` is keep-alive; ignore it.
- `receipt:1` on a mail means the sender asked you to open it: `mark`, `reply`, or read it whole.
- A mail item with `body_trunc` was cut; run its `read` command (`mill mail-thread <id>`) before you act on the letter.
- One arrival, one job, then stop. A human in chat wins over a HINT.

Office-function files (office-*), when present, add domain examples only.
