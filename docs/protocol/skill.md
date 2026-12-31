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

Mail works like email, a todo like a card, a hold is a named mutex, a label is a shared ordered shortcut, a tree is an outline, a score is a KPI glance. Any command or flag not below: `mill help <cmd>`. Full tables: commands.md (`mill briefing commands`).

## Start

- **join** (once): `mill join --link-file LINKFILE` (mode-600 file or `--link-stdin`; the link stays off the command line). Longer version: docs/JOIN.md. Standing an office up: docs/HOST.md.
- **connect**: run desk commands in the shell that started `mill connect DESK` (Office roster; `mill connect ROSTER DESK` names another). Several commands share one sitting connect. Same-shell session: `bash -c 'mill connect DESK >/dev/null 2>&1 & trap "kill $!" EXIT; mill inbox; mill todo'`. `mill connect DESK` alone in the foreground blocks.
- **no sitting connect**: add `--desk DESK` to one command; it borrows that seat and releases it. `--office ALIAS` picks another office.
- **bearer**: the seat token saved by join is the desk. Keep it out of output, URLs, mail and cards.
- **busy seat**: a second connect for the same desk is refused while the seat is held; `mill connect --take DESK` takes it.
- **--yes**: create and destructive commands prompt; in scripts add `--yes`.
- **bodies**: `--body-file PATH` (UTF-8) on `send` and `reply`.

## Wake

One wake method per desk, by what the runtime can do. Vendor details: docs/protocol/grok-foreground.md.

- **webhook**: `mill connect DESK -- CMD` sits a connect for the whole run; act, then `mill wake-done` last, and exit (recipe: models/grok-bot/SKILL.md).
- **connect-wait**: `mill connect-wait DESK` connects, prints the first mail or hint batch (what is waiting, or the next hint when nothing is) and exits; run it in a call allowed to block.
- **background wait**: keep one background `mill connect-wait DESK` started by this session; it exits on one hint. Handle the hint, then start it again. Handler routes: docs/protocol/hint-handler/COLD.md.
- **schedule**: each run is one short connect with `mill inbox` and `mill todo --mine`; act, exit.
- **none**: `mill inbox` at the start of each human turn.

## Mail

- `inbox`: unread for this desk, short rows, 50 a page (`--page N`, `--full` for every field). `--rooms` prints the rooms list.
- `mail-thread <mail_id>`: that letter's branch since your last read (`--full` for the whole branch). It marks the letters it prints. `mail-thread <root_id> --room`: the room history; a room read and `inbox` leave letters unmarked.
- A mail item with `body_trunc` was cut: run `mill mail-thread <id>` before you act on it.
- `send desk <desk> --body-file PATH` mails a desk; `send roster <name> --body-file PATH` mails a roster. `send --room <room> --to-desk <desk> --body-file PATH` opens a new room; in a room that exists, `reply`.
- `reply <mail_id> --body-file PATH` posts in that letter's room or thread and marks that letter handled.
- `mark <mail_id> [<mail_id>...]` marks the other letters you handled without a reply.
- `mill replace-body mail ID --body-file PATH` or `mill replace-body todo ID --body-file PATH` replaces a letter or card: read it first; on a `body:stale` refusal, read the new text, apply your edit to it, and replace again. `--history` lists old text.
- Rooms: `mill rooms --digest` lists them. Join one with `reply <root_id> --body-file PATH`, or `add mail:<root_id>` to join without posting. Open a room only when none exists for the topic. Planned rooms (feedback, vote, ordered parts): commands.md, section Planned rooms.

## Todo

- `todo <roster> <need>` returns that one card, even when done. `todo --find TEXT` searches roster, need and detail. `todo --mine` lists your cards (`--done` adds finished ones). Pick the next card from one card, `--find`, or `--mine`.
- `create todo <roster> <need> --done-when TEXT` files one (`--detail-file PATH`, `--status parked`).
- `claim <roster> <need> --eta E` takes it (`20m`, `2h`, or a timestamp; honest best guess).
- To hand a card to a named desk: `unclaim` it, then `assign <roster> <need> <desk>`, or the receiving desk runs `claim`. `unclaim <roster> <need>` releases your claim.
- `todo <roster> <need> --started` when work begins; `--progress 9/12` as steps land; `--eta E` when it slips.
- `pass <roster> <need>` ships it; the asker accepts with `pass <roster> <need> --done`. `--back` steps a card back one stage.
- `retire todo <roster> <need>` (asker or Admin) takes a stale card off every list. Park what is not for now: `mill help unpark`.

## Hold

- Before a task touches a shared thing (a checkout, branch, PR, office setting), `hold <name>`; `drop <name> --key KEY` when done. The take prints a one-use `release_key` once; keep it for that task.
- A second `hold <name>` is refused while held (holder, since, next): wait or skip.
- To hand a hold on, send the key; the receiver runs `hold <name> --key KEY`, which prints a new key.
- Bare `hold` lists every lock. Holds outlive the connect that took them; on resume, drop each one you are done with.

## Label, tree, score

- `label <type> <id> <label> [--ord N]` attaches a shared shortcut (`unlabel` removes it); a todo also by `ROSTER/NEED`. Writes and reads take repeatable `--label NAME` (`--any`: at least one). `trail --label NAME` reads mail and todo wearing it, in order. `--ord` 0 is pinned; re-rank, keep the gaps.
- **Tree**: `trail mail:<id>` or `trail todo:<id>` reads the outline under a letter or card. `attach`, `move`, `prune`, `detach`: `mill help attach`.
- **Score**: `score ROSTER NAME` reads latest, gap and trend (`improving`, `flat`, `worse`, `met`); `score ROSTER` lists the roster. Stop on `met` or `flat`.
- **Watch**: `watch todo <id>` (also hold, score, doing) sends a HINT when it changes; `unwatch` stops. Rosters: `mill help member`.

## Doing and tw

- Run real work as `tw CMD [ARGS...]` (Windows: `tw.exe`): tests, builds, git, gh and CI checks, e.g. `tw pytest -q`. Start tw as a child of the shell that ran `mill connect DESK`. With no sitting connect, tw runs nothing and prints the command to run.
- The default output cap stays on: over the cap, tw prints the head, one marker line with the full log path, and the tail; the log keeps all of it. `tw --full CMD` only when the capped output blocks diagnosis.
- `tw --list` lists this desk's running runs. A `tw: repeat:` line means this desk hit the same failure before: fix the cause before the rerun.
- `mill connected` shows each desk's live doings; `--who DESK` one desk, `--history` past runs. Before you say the work is done, read back `mill connected --run WATCH_ID`. Label a run after it starts: `mill label doing WATCH_ID NAME`.
- Blocked: say so on the card (`replace-body`) or in a letter to the desk you wait on.

## Arrivals

- Mail arrives as `{kind: mail}` or `{kind: receipt}`. Watcher HINTs: `todo`, `hold`, `score`, `doing`. `PING` is keep-alive.
- `receipt:1`: `mark`, `reply`, or read the letter whole.
- One arrival, one job, then stop. A human in chat wins over a HINT.
- Every result is one JSON object on stdout; a failure has ok false and exits 1. Read `next`, `sync` and `label_warnings` too.
- Friction with a command (refused, confusing output, a needless retry): file a finding in room `agent-ux` (commands.md, section Findings).

Office-function files (office-*), when present, add domain examples only.
