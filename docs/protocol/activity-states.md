# Activity states

One page that answers "what state is X in, and what moves it." Each type has a diagram where one helps, a state table (explicit or implicit, written or not, how the Wall shows it), and a transition table with a Check column a cold desk can run. Hidden states from concurrency have their own section. The coverage matrix, production counts and alternative-path list are in [state-coverage.md](state-coverage.md).

It was read from the code at main `f6daf985`. The cited server, web and tw files are the same at release/0.8.20 `b61d5c64` (the base of PR #553). Card 1448 (connect-share) is unmerged; session findings below are input for 1448, not a second copy of it.

The six activity types in `activity.type` (`agent_coord/server/sql/tables.sql:142`) are `mail`, `todo`, `doing`, `hold`, `score` and `wake`. Connect moves are logged under `doing`. Label, tree and roster are names (`name.type`, `tables.sql:67`) and have no transition log. The headings use those spellings. Where the CLI word differs, the section says so once.

Paths are from the repo root. `rpc.py` is the package `agent_coord/server/api/mill/rpc/` (one file per domain: `mail.py`, `cards.py`, `holds.py`, `desks.py`, `trail.py`, `tw.py`, `trees.py`, `scores.py`, `dispatch.py`; its `__init__.py` table says which); a `rpc.py:N` line number below was taken before the split and is a hint, so find the function by name; SQL files are in `agent_coord/server/sql/`. A line number points at the procedure or the branch that makes the move. "Gap" marks a place where the code has no path, or does something a desk would not expect. Gaps are reported, not fixed here, and each real gap is a card in the list at the end.

Placeholders: `R` roster, `NEED` card need, `N` id, `D` desk, `F` body file, `NAME` hold or score name, `V` number, `WATCH` a tw watch id.

How to read the state table columns:

- **Kind.** *Explicit* means a column or value stores the state. *Implicit* means the state is derived from other data, such as a missing row, an age, or the latest transition.
- **Written.** *row* means the table row changes. *log* means a `transition` row is written (`tables.sql:468`). *none* means nothing records the state. *log only* means the state exists nowhere but the transition log.
- **Entry -> exit.** The command or server action that moves a row into the state and out of it.
- **Wall.** How the Wall shows the state, or *not shown*.

The allowed moves are listed in `agent_coord/server/transition_enums.py:185-303` (`ALLOWED_TRANSITIONS`) and seeded into `transition_edge` at `tables.sql:499-617`. Both lists hold the same 111 edges. A writer that tries an edge outside the list is refused (`sql/sp_transition.sql:46`).

Related: [states.md](states.md) (desk loop, todo lifecycle, retire), [activity.md](../requirements/activity.md) (generic Live, Remembered, Gone), [records.md](records.md) (tables), [cli-desk.md](cli-desk.md) (full command forms). The card 1099 review pointer is [state-review.md](state-review.md). Coverage, production counts and alternative paths: [state-coverage.md](state-coverage.md).

## mail

A letter has two layers. The letter row (`mail`, `tables.sql:214`) is live until deleted. Each recipient has its own `mail_to` row (`tables.sql:239`): unread while `opened` is NULL, handled once it is stamped. Handled is the only read state; inbox lists the unread rows.

`tests/server/test_transition_diagrams_1454.py` keeps every diagram arrow equal to `ALLOWED_TRANSITIONS`. A desk added to a letter under the node arrives already handled and writes no row (no edge covers it).

```mermaid
stateDiagram-v2
  %% transitions: mail
  [*] --> live: send or reply [send_or_queue]
  [*] --> unread: send, reply, add mail [send_or_queue, add_recipient]
  live --> delivered: the letter reached its desks [delivered]
  delivered --> woken: a desk woke on it [woken]
  unread --> handled: mark, whole mail-thread read [mark, thread_read]
  handled --> handled: mark again [mark]
  handled --> unread: replace-body clears the read mark [body_replace]
  unread --> answered: reply before mark [answered]
  handled --> answered: reply to a letter already read [answered]
  unread --> removed: remove mail [remove_recipient]
  handled --> removed: remove mail [remove_recipient]
```

| State | Kind | Written | Entry -> exit | Wall |
|---|---|---|---|---|
| letter live | explicit (the `mail` row exists) | row; log `none->live send_or_queue` (`mail_activity.py:59`) | `mill send` / `mill reply` (`rpc.py:1448`, `rpc.py:1848` -> `sql/sp_mail.sql:235`) -> deleted | Mail tab rows |
| letter deleted | explicit (`activity.deleted`) | row; no log | `mill_mail_delete` (`sp_mail.sql:292`) has no CLI path | not shown |
| unread (asked) | explicit (`mail_to.opened` NULL, `asked`=1) | row; log `none->unread send_or_queue` | send/reply, or `mill add mail:N D` (`rpc.py:3623` -> `sp_mail.sql:58`, no log) -> handled | per-desk unread count (`mail/mail-paint.js:11`) |
| copied | explicit (`asked`=0) | row | the desk is in the room but not named on the letter | not shown apart from unread |
| handled | explicit (`opened` stamped) | row; log `unread->handled mark` from `mill mark` only (`rpc.py:4105`) | `mill mark` (`rpc.py:4081`), `mill reply` (parent, `rpc.py:1998`), or a whole `mill mail-thread` read (`rpc.py:2166-2188`, **no log**) | the agent unread count drops; a human open on the Wall is a soft cue only (`mail-paint.js:13`) |
| answered | implicit (log only) | log `unread->answered` (`rpc.py:2003`; `mail_activity.py:181-198` always uses from_state unread) | `mill reply` on the parent | not shown |
| delivered, woken | implicit (log only) | log (`agent_coord/server/wake/__init__.py` (`post_desk`)) | a webhook POST carries the letter | not shown |
| receipt pending | explicit (`mail_to.receipt`=1, `opened` NULL) | row | `--receipt` on send/reply -> the first open pushes one `{kind: receipt}` (`sql/sp_opened.sql:9`) | receipt flag (`mail/mail.js:350`) |
| removed | explicit (the `mail_to` row is gone) | row; no log | `mill remove mail:N D` (`sp_mail.sql:133`) | the letter leaves the desk's list |

| # | From | To | Command | Code | Check |
|---|------|----|---------|------|-------|
| M1 | none | letter live; each recipient unread | `mill send desk D --body-file F` (or `send roster R`, `--to-desk D`, `--room ROOM`) | `rpc.py:1448` `_h_send` -> `sp_mail.sql:235` `mill_mail_insert`, recipients `sp_mail.sql:15` `mill_mail_to_put` | sender output has `id` N; recipient `mill inbox` lists N |
| M2 | none | reply live; recipients unread, the replier's parent handled | `mill reply N --body-file F [--to-desk D]` | `rpc.py:1848` `_h_reply`; parent stamp `rpc.py:1998`; room-only desks set copied (`asked` 0) `sp_mail.sql:46` `mill_mail_to_copied` | output `replied_to` N; replier `mill inbox` no longer lists N; recipients list the new id |
| M3 | unread | handled | `mill mark N [N...]` | `rpc.py:4081` `_h_mark` -> `sp_opened.sql:9` `mill_mail_open` | output `"state": "handled"`; `mill inbox` drops N; `mill inbox --all` still shows it |
| M4 | unread | handled | `mill mail-thread N` (also `--full`, `--subtree`, `--after ID`) | `rpc.py:2193` (whole read) -> `rpc.py:2166` `_mark_shown` (unread rows only) | output `marked` lists the ids; `mill inbox` drops them |
| M5 | unread | unread (no change) | `mill inbox`, `mill mail-thread N --room` (no `--after`), a bare room name | `rpc.py:2193` (preview reads never mark) | output `marked` is empty; `mill inbox` still lists N |
| M6 | handled | handled (new stamp) | `mill mark N` or `mill reply N --body-file F` again | `sp_opened.sql:33-36` keeps the first `opened` (IFNULL / `opened IS NULL`); the log still writes `unread->handled` (`mail_activity.py:125-139`) | output `"state": "handled"`; nothing else visible |
| M7 | not a recipient | unread on N; handled on every letter under N | `mill add mail:N D` (self: any desk; another desk: sender, recipient, room member or Admin) | `rpc.py:3623` -> `sp_mail.sql:58` `mill_mail_to_node_put` | output `added`; D's `mill inbox` lists N and not its replies |
| M8 | recipient | removed from N and every letter under it | `mill remove mail:N D` | `rpc.py:3623` -> `sp_mail.sql:133` `mill_mail_to_node_delete` | output `removed`; D's `mill inbox --all` no longer lists those ids |
| M9 | live | deleted | none | `sp_mail.sql:292` `mill_mail_delete`; `agent_coord/server/records/mail.py:37` has no CLI caller | gap: not reachable from the CLI |

Refused, nothing changed:

- send with no recipient: `mail: no recipients`.
- mark of a letter the desk is not on: `mark: mail N is not in this desk's mailbox` (`rpc.py:4097`); `mark --state` is not a flag (`rpc.py:4089`).
- remove of a desk that is not a recipient, or one that would leave a letter with no recipient.

Disagreements:

- M4 and M6 describe moves that the log gets wrong. A mail-thread read writes no transition (the seeded edge `unread->handled thread_read` at `tables.sql:548` has no writer). A second mark writes `unread->handled` again; the seeded `handled->handled mark` edge is never used. The seeded `handled->answered answered` edge is also unused: `emit_answered` always writes `unread->answered` (`mail_activity.py:181-198`). Card **1451**, and the unwritten-edge count on card **1454**.
- `mill reply` logs `send_or_queue`, not the seeded `none->live reply` edge, because `_h_reply` calls `_h_send` (`rpc.py:1993`). `mail_activity.emit_reply` has no caller.
- The Wall's lean mail cast has no `opened` field, so it never invents unread state; desk unread comes from `floor.desk_unread` (`mail/mail.js:355`).
- A letter's text changes with `mill replace-body mail ID TEXT` (`mill_body_replace`). There is no step back to unread. Required receipt: `--receipt` sets `mail_to.receipt=1`; the first open pushes one `{kind: receipt}`.

## todo

A card has one status from the `todo.status` enum (`tables.sql:280`): `parked`, `open`, `claimed`, `shipped`, `done`. Retired is a second flag on top of any status (`activity.deleted` stamped, the card row kept). A retired card is hidden from every list and from every card command, because card commands find cards through `rec_todo.find`, which calls `mill_todo_select` (`agent_coord/server/records/todo.py:287`), and that read skips retired cards.

```mermaid
stateDiagram-v2
  %% transitions: todo
  [*] --> open: create todo [create]
  [*] --> parked: create todo --status parked [create_parked]
  parked --> open: unpark (needs a plan parent) [unpark]
  open --> claimed: claim, assign [claim, assign]
  claimed --> claimed: claim --take-over [take_over]
  claimed --> open: unclaim [unclaim]
  claimed --> shipped: pass [pass_ship]
  shipped --> done: pass --done [pass_done]
  done --> shipped: pass --back [pass_back]
  shipped --> claimed: pass --back (has volunteer) [pass_back]
  shipped --> open: pass --back (no volunteer) [pass_back]
  any --> retired: retire todo, from any status [retire]
  retired --> prior: reclaim todo (back to the status it had) [reclaim]
  any --> same: rename [rename]
  live --> deleted: probe-delete, test fixtures only [delete_probe]
```

| State | Kind | Written | Entry -> exit | Wall |
|---|---|---|---|---|
| parked | explicit (`todo.status`, `tables.sql:280`) | row; log `create_parked` | `create todo --status parked` (`rpc.py:2611`) -> `unpark` (`rpc.py:2693`; refused unless the card is parked, `rpc.py:2722`; the SP also refuses `card:unpark_status` under the row lock, `sp_todo.sql:219-222`) | floor issues list (`todo/todo.js:14-22`) |
| open | explicit | row; log | create, unpark, unclaim (`rpc.py:2774`), `pass --back` with no volunteer -> claim, assign | board |
| claimed | explicit, plus `claimed_at` | row; log `claim`, `assign`, `take_over` (`rpc.py:2488`, `rpc.py:2353`) | -> unclaim, pass (ship) | board; plan view paints it as "doing" (`todo-paint.js:506`) |
| shipped | explicit | row; log `pass_ship` (`rpc.py:2857`) | volunteer `pass` -> asker `pass --done`, or `pass --back` | board; **plan view paints it as done** (`todo-paint.js:505`), card **1457** |
| done | explicit | row; log `pass_done` | -> `pass --back` | hidden unless `--done` |
| retired | explicit (`activity.deleted`; the status is kept) | row; log `any->retired` (`sql/sp_todo.sql:437`) | `retire todo` (`rpc.py:1184`) -> `reclaim todo` (`rpc.py:1231`; log `retired->prior`, `sp_todo.sql:473`) | not shown |
| eta overdue, stale claim, started, progress | implicit (`eta_at`, `claimed_at` age, `started_at`, progress token) | row fields; no log | `mill todo R NEED --eta/--started/--progress` | card chips |
| text edited | explicit (`activity_history`, `tables.sql:316`) | history row; the seeded `any->same note` edge is not written | `replace-body` (stamp check in `sp_body.sql:88`, `:161`) | edit history |

| # | From | To | Command | Code | Check |
|---|------|----|---------|------|-------|
| T1 | none | open | `mill create todo R NEED [--detail T]` | `rpc.py:2611` `_h_open` -> `sp_todo.sql:15` `mill_todo_insert` (with a parent: `sp_todo.sql:63` `mill_todo_insert_attached`) | output `id`, `"status": "open"`; `mill todo R NEED` shows open |
| T2 | none | parked | `mill create todo R NEED --status parked` | `rpc.py:2633` (parked or open only) -> `sp_todo.sql:15` | `mill todo R NEED` shows parked |
| T3 | parked | open | `mill unpark R NEED [--parent-type todo --parent-id N]` | `rpc.py:2693` `_h_unpark` -> `sp_todo.sql:317` `mill_todo_update` | output `"status": "open"`; `mill todo R NEED` shows open |
| T4 | open | claimed (caller is volunteer) | `mill claim R NEED` | `rpc.py:2488` -> `sp_cmd.sql:115` `cmd_claim` (seat then card `FOR UPDATE`, `sp_cmd.sql:131-134`) | output `"status": "claimed"`; `mill todo R NEED` shows the caller as volunteer |
| T5 | open | claimed (named desk) | `mill assign R NEED D` (rights: [admin.md](../requirements/admin.md) (trust matrix)) | `rpc.py:2353` `_h_assign` -> `sp_todo.sql:317`; the SP re-checks under the lock (`card:assign_guard`, `sp_todo.sql:224-229`) | output `"volunteer": "D"`; `mill todo R NEED` shows D |
| T6 | claimed by another desk | claimed by caller | `mill claim R NEED --take-over` | `sp_cmd.sql:144` (refused without the flag), `sp_cmd.sql:147` (`card:stale_prior`) | output `prior_volunteer`; `mill todo R NEED` shows the caller |
| T7 | claimed | open (no volunteer) | `mill unclaim R NEED` (the volunteer) | `rpc.py:2774` -> `sp_cmd.sql:175` `cmd_unclaim` | output `"status": "open"`; `mill todo R NEED` shows no volunteer |
| T8 | claimed | shipped | `mill pass R NEED` (the volunteer) | `rpc.py:2817` -> `sp_cmd.sql:209` `cmd_pass` | output `"status": "shipped"`, `"was": "claimed"` |
| T9 | shipped | done | `mill pass R NEED --done` (the asker, or Admin) | `sp_cmd.sql:209` | output `"status": "done"`; `mill todo R` hides it, `mill todo R --done` lists it |
| T10 | done | shipped | `mill pass R NEED --back` (asker or volunteer) | `sp_cmd.sql:209` | output `"status": "shipped"` |
| T11 | shipped | claimed, or open when there is no volunteer | `mill pass R NEED --back` | `sp_cmd.sql:209` | output `status` claimed or open |
| T12 | any status | retired (status kept) | `mill retire todo R NEED --yes` (asker or Admin) | `rpc.py:1184` -> `sp_todo.sql:401` `mill_todo_retire` | output `"op": "retired"`; `mill todo R --done` no longer lists it |
| T13 | retired | the status it had | `mill reclaim todo R NEED --yes` (asker or Admin) | `rpc.py:1231` -> `sp_todo.sql:442` `mill_todo_reclaim` | output `"op": "reclaimed"`; `mill todo R NEED` shows the old status |
| T14 | any | same status | `mill replace-body todo N T`, `mill todo R NEED --done-when T` | `rpc.py:4469` `_h_replace_body`; `sp_body.sql:94` `mill_body_replace` | `mill todo R NEED` shows the new text; status unchanged |
| T15 | live | deleted | none (test-only `probe-delete` RPC, fixture rosters `t-<8 hex>`, the creator) | `agent_coord/server/probe_delete.py:113` -> `sp_todo.sql:328` `mill_todo_delete` | gap: not a mill subcommand |

Refused, nothing changed (the SP text is the refusal code):

- claim, assign or unclaim on parked, shipped or done: `card:moves:CMD:STATUS` (`sp_cmd.sql:58`); a parked card also names `mill unpark`.
- claim of a card another desk holds without `--take-over`: `card:claimed_by:D`; take-over that names a stale prior: `card:stale_prior` (`sp_cmd.sql:144`, `sp_cmd.sql:147`).
- create of a need that already exists (`rpc.py:2650`) or is retired (`rpc.py:2660`, card 927); reclaim is the path back.
- `unpark` of a card that is not parked (`rpc.py:2722`, and `card:unpark_status` under the lock).

No command parks a card after it is made. Parked is reachable only from create (T2). No command deletes a card (T15).

## hold

A hold row is one per resource name (`tables.sql:356`, unique `resource_id` at `:365`). Held means `desk_id` is set; free means it is NULL. The row is never deleted. A hold outlives the connect that took it and has no per-row timer in `sp_hold.sql` or `records/hold.py`, but the automatic stale sweep (`agent_coord/server/records/stale_sweep.py`, run by `score_tick.py` and `mill sweep-stale [--days N] [--dry-run]`) frees holds idle >= `--days` (default 7 days) whose holder is offline (`--dry-run` previews without mutating).

```mermaid
stateDiagram-v2
  %% transitions: hold
  no_row --> held: hold NAME (new name) [hold_grant]
  free --> held: hold NAME [hold_grant]
  held --> held: hold NAME by the holder, or with the key (hand-off) [hold_refresh]
  held --> free: drop NAME by a desk with the key, reset seat, retire desk [hold_drop, hold_force]
  any --> refused: hold NAME another desk holds [hold_refuse]
```

| State | Kind | Written | Entry -> exit | Wall |
|---|---|---|---|---|
| no row | implicit | none | first `mill hold NAME` -> held (log `no_row->held hold_grant`, `sql/sp_hold.sql:141`) | not shown |
| held | explicit (`hold.desk_id` set) | row; log | `hold` (`rpc.py:2988` -> `sp_hold.sql:34`) -> drop | the desk's holds list (`session/desk-paint.js:47`, `:118`) |
| held, key handed on | explicit | log `held->held hold_refresh` (`sp_hold.sql:134`) | `hold NAME --key KEY` | as held |
| free | explicit (`desk_id` NULL; the row stays) | row; log `hold_drop` (`sp_hold.sql:192`), or `hold_force` for an Admin drop with no key (`rpc.py:3086-3088`), or a reset or retire (`sp_hold.sql:218-230`) | `drop NAME --key KEY` (`rpc.py:3048` -> `sp_hold.sql:156`) | gone from the list |
| refused | implicit (log only) | log `any->refused hold_refuse` (`sp_hold.sql:144`, `:200`, `rpc.py:3069`) | a second take, or a wrong or spent key | not shown |
| expired, wait-acquired | never reached | none | `hold_activity.emit_expire` and `emit_wait_acquire` have no caller | not shown |

| # | From | To | Command | Code | Check |
|---|------|----|---------|------|-------|
| H1 | no row | held by caller | `mill hold NAME` | `rpc.py:2988` -> `sp_hold.sql:34` `mill_hold_upsert` (insert; actor seat, name, then hold `FOR UPDATE`, `:79-103`) | output `"held": true`; `mill hold --peek NAME` names the caller |
| H2 | free | held by caller | `mill hold NAME` | `sp_hold.sql:34` | same as H1 |
| H3 | held by D | held by caller (hand-off; card 1267) | `mill hold NAME --key KEY` | `sp_hold.sql:34` (`hold_refresh`, meta.from D) | output `"handoff": true` and a new `release_key`; the old key is refused |
| H4 | held | free | `mill drop NAME --key KEY` (any desk with the key) | `rpc.py:3048` -> `sp_hold.sql:156` `mill_hold_drop` | output `"released": true`; a second drop with the same key is refused |
| H5 | held by D | free | `mill reset seat D --yes`, `mill retire desk D --yes` (Admin), or automatic stale sweep (`mill sweep-stale` / `score_tick.py` for offline holds idle >= `--days`, default 7 days) | `sp_hold.sql:232` `mill_hold_release_desk`; `stale_sweep.py` -> `sp_hold.sql` `mill_hold_release_other` (`hold_force`) | `mill hold` no longer lists D's freed hold(s) |
| H6 | any | same | `mill hold --peek NAME`, `mill hold` | reads only | a peek at a name never held says so in `hint` |

Refused, nothing changed:

- hold of a name another desk holds: `"ok": false`, `"held": false`, `owner` names the holder, exit 1. A 1062 or 1213 on first insert becomes a refusal (`sp_hold.sql:86-103`).
- drop with a wrong or spent key is refused and the hold stays. A keyless drop is the Admin override.

Notes: the automatic stale sweep (`stale_sweep.py`) frees offline holds idle >= 7 days via `hold_force` (H5); an `expired` edge and `hold.expired_n` KPI (`hold_activity.py:24`, card **1454**) remain for telemetry. The release_key is minted on the client (`agent_coord/client/outbound/__init__.py:487`); the office stores only the hash (`MILL_HOLD_KH`). If the process dies after the grant commits and before the key is kept, Admin `drop` with no key is the recovery, by design.

## doing (the row)

CLI words: the type is `doing`, but no command is named `doing`. Card 1207: a doing is one `tw` run, written only by `tw` (`rpc.py:4278` `_h_tw_event` -> `sp_doing.sql:44` `mill_doing_task`). No other command writes a doing row; there is no `--doing` or `--waiting-on`. A desk reads its doings with `mill connected`. The `doing` table (`tables.sql:340`) has no state column. The state is the latest transition, and the terminal states are `finished`, `failed`, `stale` and `cleared` (`agent_coord/server/records/doing.py:51`).

The seat (table `seat`, one row per desk) is not an activity; it holds the token and the connect stamps. Connect transitions sit on their own anchor, `activity('doing', 10^15 + desk id)` (`connect_activity.anchor_id`), so they never land on a tw run's trail.

```mermaid
stateDiagram-v2
  %% transitions: doing
  seated --> connected: mill connect, first socket [connect]
  connected --> seated: last socket gone [disconnect]
  connected --> connected: second sit refused [busy]
  connected --> seated: mill connect --take [superseded]
  idle --> active: tw start [tw_start]
  active --> waiting: tw stall [tw_wait]
  waiting --> active: tw resume [tw_resume]
  active --> active: tw call [tw_call]
  waiting --> waiting: tw call [tw_call]
  active --> finished: tw exit [tw_finished]
  waiting --> finished: tw exit [tw_finished]
  active --> failed: tw crash, non-zero exit [tw_failed]
  waiting --> failed: tw crash, non-zero exit [tw_failed]
  active --> stale: swept at the task cap [tw_stale]
  waiting --> stale: swept at the task cap [tw_stale]
  any --> cleared: reset seat, retire desk, clock-out [clear]
```

| State | Kind | Written | Entry -> exit | Wall |
|---|---|---|---|---|
| idle (born, no start yet) | implicit (row with no transition) | row | `mill_doing_task` (`sp_doing.sql:44`) -> active | not shown |
| active | implicit (log only) | log `tw_start`, `tw_resume`, `tw_call` | tw start/resume (`doing.py:388-393`) | live doing text (`doing/doing-paint.js:114`) |
| waiting | implicit (log only) | log `tw_wait` | tw stall (quiet output) | the waiting state (`rd/rd-model.js:192`) |
| finished, failed | implicit (log only) | log `tw_finished`, `tw_failed` | tw exit/crash; also connect reconcile (`doing.py:180-213`) | history; the run is no longer live (`doing-paint.js:135`) |
| stale | implicit (log only) | log `tw_stale` | the desk has been offline `STALE_AFTER_S` = 24 h (`doing.py:72`); swept at the cap or by the tick (`doing.py:116-174`) | stale flag (`doing-paint.js:115`) |
| cleared | implicit (log only) | log `any->cleared clear` (`sp_doing.sql:79-100`) | desk reset, retire, or `mill_join_delete` (`sp_join.sql:127`, cause `clockout`) | gone |
| live while the desk is disconnected | implicit | none until reconcile or the 24 h sweep | last `/ws` down does not end the run | leftover doing text on a dead seat is never "working" (`session/desks-rows.js:75-77`) |

| # | From | To | Command | Code | Check |
|---|------|----|---------|------|-------|
| D1 | no seat | seated | `mill join --link-file LINKFILE` | `sp_join.sql:27` `mill_join_upsert` | `mill connected --who D` lists the desk |
| D2 | seated | connected: `seat.time_connect` stamped, `time_disconnect` cleared | `mill connect D` | `records/join.py:39` `note_connect`, `:60` `mark_socket` -> `sp_join.sql:223`, `:270`; log `seated->connected` (`connect_activity.py:108-118`) | stderr `mill connect:` line, then `"ready": true` |
| D3 | connected | seated: `seat.time_disconnect` stamped | stop the connect process (last socket) | `push.py:155-169` `Hub.discard` -> `mark_socket(up=False)`; log `connected->seated` (`records/join.py:60-80`) | the desk is away; holds and claims stay |
| Tsk1 | none | active | `tw CMD ...` (tw start) | `_h_tw_event` kind `start` (`rpc.py:4278`) -> `mill_doing_task` (`tw_start`), inside `request_tx` (`rpc.py:4385`) | `mill connected --who D` shows the run, `state` active, `watch_id` |
| Tsk2 | active | waiting | tw stall | `tw_wait` | `state` waiting |
| Tsk3 | waiting | active | tw resume | `tw_resume` | `state` active |
| Tsk4 | active or waiting | finished | tw exit 0 | `tw_finished` | gone from `doings`; `--history` shows `ended_by` finished |
| Tsk5 | active or waiting | failed | tw crash or non-zero exit | `tw_failed` | `ended_by` failed |
| Tsk6 | active or waiting | stale | only once the desk has been offline 24h+; swept when a new start would pass the task cap, and by the score-tick sweep | `doing.py:116` `sweep_stale_tasks`, `:151` `sweep_offline_desks`, `tw_stale` | `ended_by` stale |
| Tsk7 | any live run | cleared | `mill reset seat D --yes`, `mill retire desk D --yes` (Admin). `mill_join_delete` would clear with cause `clockout`, but no desk command calls `records/join.py:119` | `sp_join.sql:127`, `:157`; `sp_beta_name.sql:204` | `ended_by` cleared |
| Tsk9 | active or waiting | same state | a run's descendant runs a mill command through tw's per-run endpoint (card 1223) | `records/doing.py` `open_call` / `note_call` (`tw_call`) | `mill connected --run WATCH` lists the call |
| D11 | seated | reset: token cleared, webhook off, holds freed, doings cleared | `mill reset seat D --yes` (Admin) | `rpc.py:1293` -> `sp_join.sql:135` `mill_join_reset` | output `"op": "reset"` and `released` count |

Alive or stale in `mill connected` comes from the seat row's age (15 minutes).

The focus edges D4 to D10 (`doing_put`, `doing_newer`, `doing_wait`, `finish_*`, `wait_cycle`) were allowed edges with no writer after card 1207; card 1454 dropped them from `transition_edge`. D1 (join) and D11 (reset) write no transition row either: the reset ends live runs through `clear`. The connect rows (D2/D3) sit on their own anchor, `activity('doing', 10^15 + desk id)` (`connect_activity.anchor_id`), so they never land on a tw run's trail; `apply_1207` moves rows an older book wrote on `activity('doing', desk id)`.

Refused, nothing changed:

- `doing` or `waiting_on` on any command body is refused.
- connect for a desk with no seat: `mill connect: desk has not joined`.
- a start at the task cap when nothing is stale to sweep (`TASK_CAP` = 8, `doing.py:50`).

Doing has no delete; ended runs stay for `--history`. A tw run has no text yet (`doing.text` is `''`).

## tw (the client run)

| State | Kind | Written | Entry -> exit | Wall |
|---|---|---|---|---|
| refused, no sitting connect | implicit (client) | none | `tw CMD` outside a connect's shell | not shown |
| cap refused | implicit | none (a reply) | eight live runs and nothing stale to sweep (`doing.py:383-388`) | not shown |
| started, running, stalled, resumed, ended | explicit on the server as the doing states above | log | `tw.event` kinds start, stall, resume, exit, crash (`rpc.py:4278`, `rpc.py:4300`) | run tree (`/api/v1/doing?run=`, `doing-paint.js:11`) |
| match, overflow, retry | implicit | metrics only, no transition (`doing.py:510`) | `tw.event` | not shown |
| lost (the connect lost the run) | implicit | a crash event queued with cause `lost` (`agent_coord/client/tw/link.py:700-715`) | the link loses the run | as failed |
| nested | explicit (parent link, card 1239) | row meta | start with a parent watch id | run tree |

Ending a parent run does not end its children; each run has its own watch id. Unmerged card 1448 (connect-share) has not landed. When it lands, add any new run-to-connect session states here. 1448 does not change how doings or tw runs are cleaned up after a disconnect.

## wake

The `wake` row (`tables.sql:446`) stores `state` as free text. The values written are `queued`, `sent`, `missed`, `error`, `retry_armed` and `taken`. Lease states exist only as transitions keyed `lease:TOKEN` (`agent_coord/server/wake_lease.py:25`).

```mermaid
stateDiagram-v2
  %% transitions: wake
  [*] --> queued: a hint, mail or receipt is queued [wake_queue]
  queued --> sent: the POST succeeded [wake_sent]
  missed --> sent: the POST succeeded later [wake_sent]
  queued --> missed: nothing was listening [wake_owed]
  sent --> missed: put back [wake_owed]
  queued --> error: the POST failed [wake_fail]
  missed --> error: the POST failed [wake_fail]
  error --> retry_armed: a retry is armed [wake_retry]
  queued --> taken: the desk took it [wake_deliver]
  sent --> taken: the desk took it [wake_deliver]
  missed --> taken: the desk took it [wake_deliver]
  error --> taken: the desk took it [wake_deliver]
  retry_armed --> taken: the desk took it [wake_deliver]
  queued --> expired: 7-day roll-up [wake_expire]
  sent --> expired: 7-day roll-up [wake_expire]
  missed --> expired: 7-day roll-up [wake_expire]
  error --> expired: 7-day roll-up [wake_expire]
  retry_armed --> expired: 7-day roll-up [wake_expire]
  ring --> lease_live: the POST took the lease [wake_sent]
  lease_live --> done: wake-done [wake_done]
  lease_live --> idle: wake-done with a stale token [wake_stale]
  lease_live --> expired: the lease ran out [wake_expire]
  lease_live --> cleared: reset seat, retire desk [clear]
```

| State | Kind | Written | Entry -> exit | Wall |
|---|---|---|---|---|
| queued | explicit | row; log `none->queued` (`sql/sp_push.sql:74-76`) | `mill_push_put` (`sp_push.sql:11`) -> sent, missed or error | not shown |
| sent, missed, error | explicit | row; log (`sp_push.sql:77-85`, `sql/sp_cmd.sql:381-407`, `wake/fail_retry.py`) | the POST outcome; `sent->missed` when owed (`sp_cmd.sql:381`) | missed and error counts in the expire summary |
| retry_armed | explicit | row; log `error->retry_armed` (`wake/fail_retry.py`) | webhook retry | not shown |
| taken | explicit | row; log `->taken wake_deliver` (`sp_cmd.sql:424`, `sp_push.sql:117`, `sp_mail.sql:349`) | a connect sync or read hands it over | not shown |
| lease live | implicit (log only) | log `ring->lease_live` (`wake_lease.py:76-96`) | a POST takes the lease -> done, expired or cleared | the desk's reach is "wake" (`rd-model.js:189-192`) |
| lease done, expired, cleared | implicit (log only) | log (`wake_lease.py:111-150`) | `mill wake-done` (`rpc.py:4128`), the lease timeout, a clear | Stale wakes share (`rd-model.js:761`) |
| stale done | implicit | **none**: logged only (`wake/lease_done.py` (`lease_done`)) | `wake-done --lease OLD` | the score reads 0. Card **1452** |
| rolled up (expired summary) | explicit (cause `expired`, state `missed`) | row; **no log**, and untaken rows are deleted (`sp_push.sql:229-253`) | `mill_push_expire` | not shown. Card **1456** |

Disagreements: 19 wake edges have no writer, listed below. The `ring` state is the from-state of `ring->lease_live`, but no edge into `ring` is ever written. The `tables.sql:442` comment says hand-back does not delete, and the roll-up does delete. Cards **1454** and **1456**. Modelled in `verify/spin/wake.pml` (leases, retries, missed); `ATOMIC_EMIT=1` hides some emit races.

## score

A score is a definition row (`score`, `tables.sql:375`) plus a series of points (`score_point`, `tables.sql:404`). Trend and gap are worked out on read (`agent_coord/server/score_series.py:65`, `:85`), not stored. Retired is `activity.deleted` stamped; the row and the points stay. Desk CLI writes are refused (`rpc.py:3216-3218`, matching `skill.md:90`). Server ticks and Admin upserts write points (`agent_coord/server/score_tick.py:5`; `sp_score.sql:18` `mill_score_upsert`, `:84` `mill_score_admin_upsert`).

```mermaid
stateDiagram-v2
  %% transitions: score
  [*] --> live: score R NAME V [score_point]
  [*] --> defined: score R NAME --target T [score_define]
  defined --> live: score R NAME V [score_point]
  live --> live: score R NAME V, or a new target [score_point, score_retarget]
  defined --> retired: retire score [score_retire]
  live --> retired: retire score [score_retire]
  retired --> live: score R NAME V [score_revive]
  retired --> defined: score R NAME --target T, no points yet [score_revive]
```

Since card 1021 a desk cannot write a score (`_h_score` refuses it); the arrows are written by `records/score.py` `upsert`, `admin_upsert` and `delete` (the server tick and the probe), which log the move (card 1454). A brand-new score that starts with a point is logged by `records/doing.py` (`last_run`) only; a point on a live score is not logged (one per tick per KPI).


| State | Kind | Written | Entry -> exit | Wall |
|---|---|---|---|---|
| none | implicit | none | the first server point | not shown |
| defined (a target, no points) | explicit | row; no log | `mill_score_define` (`sp_score.sql:295`), server or Admin only | score tab |
| live | explicit (`score_point` rows) | row; log `score_point` only for tw-run metrics (`doing.py:497-507`) | server ticks and admin upserts | score tab |
| retired | explicit (`activity.deleted`) | row; no log | `mill_score_retire` (`sp_score.sql:363`); the next point revives it | left off the list |
| trend new, improving, worse, flat, met | implicit (`score_series.py:65-80`) | none | each read | score tab; the pulse strip uses its own words, better, flat and worse (`agent_coord/web/wall_logic/score.py:329`) |

| # | From | To | Command | Code | Check |
|---|------|----|---------|------|-------|
| S1 | none | live, one point | server tick or Admin `mill_score_point_add` (desk `mill score R NAME V` is refused) | `sp_score.sql:198`; refuse at `rpc.py:3216-3218` | a read shows `latest` V, `trend` new (or `met` when that is fixed, card **1455**) |
| S2 | none | defined, no points | `mill_score_define` | `sp_score.sql:295` | `mill score R NAME` shows `target`, no points |
| S3 | defined or live | live, one more point | `mill_score_point_add` | `sp_score.sql:198` | output `latest`, `gap`, `trend` |
| S4 | live | live, new target | `mill_score_define` | `sp_score.sql:295` | `mill score R NAME` shows the new `target` and `gap` |
| S5 | defined or live | retired | `mill_score_retire` (a desk that recorded a point, or Admin) | `sp_score.sql:363` | `mill score R NAME` refused `no score NAME on R` |
| S6 | retired | live or defined again | the next point or target | `sp_score.sql` clears `activity.deleted` | `mill score R NAME` shows it again, old points included |
| S7 | live | deleted | none (test-only `probe-delete` RPC; the install migration) | `probe_delete.py:113`, `sp_score.sql:135` `mill_score_delete` | gap: not a mill subcommand |

Trend words (`score_series.py:65`): `new` under two points, even when `gap` is `met` (the met check is at `:79-80`, after the early return at `:67`). Card **1455**. `improving` or `worse` by the last step; `flat` inside the flat band; `met` replaces flat or improving when the latest is at or past the target.

The S1-S6 rows above are server or Admin writes. A desk `mill score R NAME V` or `retire score` is refused and sets nothing.

## connect (seat and session)

| State | Kind | Written | Entry -> exit | Wall |
|---|---|---|---|---|
| no seat | implicit (no `seat` row, or `token_hash` NULL) | none | `mill join` -> seated (`sp_join.sql:27`; the `join` edge is never written) | not shown |
| seated, offline | explicit (`seat.token_hash` set, `time_disconnect` set) | row | last socket down (`push.py:166-169`) | away or stale row (`session/desks-rows.js:93-99`) |
| connected | explicit (`time_connect` set, `time_disconnect` NULL) plus the Hub room in memory (`push.py:391-397`) | row; log `seated->connected` | a /ws sit -> the last socket leaves (log `connected->seated`) | connected desk rows (`rd-model.js:192`) |
| busy, refused | implicit | log line only (`push.py:131-135`, close 4409) | a second connect while the seat is held | not shown |
| superseded | implicit | none for the old session (`push.py:136-149`) | `mill connect --take` | not shown. Card **1453** |
| reachable by wake | implicit (webhook armed, no socket) | `seat.endpoint_url`, `wake_on` | `join --webhook-url-file` | "wake" state (`rd-model.js:189-191`) |
| reset | explicit (`token_hash` cleared; holds freed, doings cleared) | row; holds and doings logged; the `reset_seat` edge is never written | Admin `mill reset seat` (`sp_join.sql:135`) | not shown |
| retired | explicit (`name.deleted`) | row | `mill retire` (`sp_beta_name.sql:173`) -> `reclaim` (`:218`) | not shown |

Unmerged card 1448: one connect per desk owns `/ws`; children are sessions under it (`MILL_SOCK`, `MILL_SESSION`, the pairing pass planned in card 1448, `SESSIONS_MAX` 64). When that lands, add those session states here. 1448 does not change cleanup of doings, holds, tw runs or claims after a disconnect.

## label

| State | Kind | Written | Entry -> exit | Wall |
|---|---|---|---|---|
| label name live | explicit (`name` type `label`) | row | `create label`, or first use where trust allows (`sp_beta_name.sql:70`) | Priorities view (`priorities/priorities-paint.js:11`) |
| trashed | explicit (`name.trashed`) | row | `mill delete` empties it and stamps the name (`sp_beta_name.sql:294`) -> `mill restore` (`:363`; contents not put back) | gone |
| retired | explicit (`name.deleted`) | row | `mill retire` -> Admin `reclaim` | gone |
| attached, ranked | explicit (`label` row and `ord`, `tables.sql:168`) | row (`updated` = the last re-rank); no log | `label TYPE ID NAME [--ord N]` (`sql/sp_label.sql:7`) -> `unlabel` (`:64`, row deleted) | ranked list |
| pinned (0), unplaced (65535) | explicit (`ord` value; a fresh row takes 65535, `sp_label.sql:20`) | row | `--ord` | ranked list |

## tree

| State | Kind | Written | Entry -> exit | Wall |
|---|---|---|---|---|
| plan live | explicit (`name` type `tree`; hidden plans are 10 hex) | row | `mill_tree_create` (`sql/sp_tree.sql:20`) | Trees outline (`todo/todo-paint.js:261-306`) |
| node placed | explicit (nested-set `lft`/`rgt`, `tables.sql:184`) | row; no log | `attach` (`rpc.py:3421` -> `sp_tree.sql:54`), `move` (`:119`) | outline rows |
| node removed | explicit (rows gone) | row; no log | `prune` (`sp_tree.sql:274`), `detach` (`:257`) | gone |
| read up to | explicit (`tree_read.last_id`) | row | a trail read (`sp_cmd.sql:442-452`) | not shown |
| trashed | explicit (`name.trashed`; `tree_read` rows deleted, `sp_beta_name.sql:351`) | row | `mill delete` -> `restore` | gone |

## roster

| State | Kind | Written | Entry -> exit | Wall |
|---|---|---|---|---|
| live | explicit (`name` type `roster`) | row | `create roster` (Admin under limited trust, `sp_beta_name.sql:88`) | roster lines (`session/service-paint.js:135`) |
| member | explicit (`member` row, `tables.sql:130`) | row; no log | `add roster` / `remove roster` (`sql/sp_member.sql:9`, `:42`) | desk lists |
| empty | implicit (no members) | none | the last member removed | not shown |
| trashed | explicit | row | `mill delete` (only Admin for an empty roster, `sp_beta_name.sql:339`) -> `restore` | gone |
| retired | explicit (`name.deleted`) | row | `mill retire` -> `reclaim` | gone |
| seeds (Office id 1, Admin id 2) | explicit | row | Admin (id 2) cannot be renamed (`sp_beta_name.sql:152` is the only rename guard; System id 0 also cannot). Office (id 1) may be renamed by Admin. Office and Admin cannot be deleted (`:184-185`) or reclaimed (`:225`, with System). | always shown |

## Unwritten edges

Of the 111 allowed edges, 59 have a live writer and 52 have none. Writers were counted by reading every `Reason.*` use outside `transition_enums.py`, plus every `INSERT INTO transition` and `CALL mill_transition_put` in `sql/`. The install backfill at `agent_coord/install/migrate:2824` and `:2897` is not counted. `emit_answered` writes only `unread->answered`, so `handled->answered answered` is unwritten. Card **1454** asks that each of these get a writer or be marked reserved.

- doing (9): `active->active doing_newer`, `active->finished finish_drop`, `finish_pass`, `finish_reply`, `active->waiting doing_wait`, `idle->active doing_put`, `no_seat->seated join`, `seated->reset reset_seat`, `waiting->waiting wait_cycle`.
- hold (3): `any->same hold_peek`, `held->expired hold_expire`, `refused->held hold_wait_acquire`.
- mail (11): `any->refused orphan_refuse`, `any->refused size_limit`, `handled->answered answered`, `handled->handled mark`, `handled->removed remove_recipient`, `live->deleted delete_probe`, `none->live reply`, `none->unread add_recipient`, `unread->handled thread_read`, `unread->removed remove_recipient`, `unread->unread preview`.
- score (8): `any->refused score_refuse`, `defined->live score_point`, `defined->retired score_retire`, `live->live score_retarget`, `live->retired score_retire`, `none->defined score_define`, `retired->defined score_revive`, `retired->live score_revive`.
- todo (2): `any->same note`, `live->deleted delete_probe`.
- wake (19): `any->coalesced wake_coalesce`, `any->sitting wake_sit`, `any->skipped wake_skip`, `fail->retry_armed wake_retry`, `idle->push_pending wake_queue`, `lease_live->idle wake_sitting`, `lease_live->idle wake_stale`, `lease_live->trail wake_trail`, `left->ring wake_ring`, `none->unread_owed wake_owed`, `push_pending->drained wake_deliver`, `push_pending->lease_live wake_fail`, `push_pending->lease_live wake_sent`, `retry_armed->drained wake_drain`, `retry_armed->idle wake_drain`, `sitting->left wake_leave`, `unread_owed->lease_live wake_fail`, `unread_owed->lease_live wake_sent`, `unread_owed->lost_unread wake_lost`.

## Hidden states from concurrency (card 1099, part 2)

The design under review is a desk shell, its subagents and their child processes sharing one sitting `mill connect`, with `tw` measuring the work. Unmerged card 1448 (connect-share) is the session model for that: one connect per desk owns `/ws`; children are sessions under it (`MILL_SOCK`, `MILL_SESSION`, the pairing pass planned in card 1448, cap 64); there is no pid ancestry. Session findings here are input for 1448. 1448 Part A would run one socket's RPC frames concurrently (cap 64). That makes card **1269** (every command concurrency-safe) a hard dependency, because today's office loop is serial (`asgi.py:701-720`: `receive_text` at 704, handle at 709, `send_text` at 716, before the next frame).

This section lists states the tables above do not show. For each item: the race or crash, the lock or constraint that prevents it, or that nothing does, and whether a ProMeLa model in `verify/spin/` covers it. A live scratch-office run of parallel processes was not stood up in this pass (it would have shared or disturbed other work on the box). The claims below are from the code, from existing tests named in the rows, and from card 1448's already-measured serial queue.

### When the parent connect dies

1448 does not change this cleanup. What the office does today still applies, for a clean exit and for SIGKILL.

| Item | After a clean last-socket down | After SIGKILL | what stops it | Modelled? |
|---|---|---|---|---|
| seat | `Hub.discard` (`push.py:155-169`) calls `mark_socket(up=False)` (`records/join.py:60-80`): `time_disconnect` is stamped, log `connected->seated` | the kernel closes the TCP fd; the office `receive_text` loop exits (`asgi.py:704-706`) and the same `finally: HUB.discard` path runs (`asgi.py:721-723`), once the close is seen | the discard path | not in the spin models |
| half-open `/ws` | n/a | if the close is not delivered, the office depends on uvicorn's WebSocket ping. `uvicorn_config` (`asgi.py:877-891`) does not set `ws_ping_interval` or `ws_ping_timeout`. The pack floor is `uvicorn[standard]>=0.32`, and uvicorn's `Config` defaults both to 20.0 seconds, so a missed pong should drop the socket in about 20-40 s. This was read from the dependency, not measured on a scratch office | uvicorn defaults only; not a mill setting | no |
| holds | stay held and outlive one connect; no per-row TTL, but the automatic stale sweep (`stale_sweep.py`, `score_tick.py`, `mill sweep-stale`, default >= 7 days, `--dry-run` previews) frees offline holds idle >= threshold | same | by design; Admin `reset seat` / retire, keyless Admin `drop`, or automatic stale sweep (`hold_force`, H5) frees them | `verify/spin/holds.pml` (take/drop), `verify/spin/sweep.pml` (stale sweep) |
| claims | the card stays `claimed` by the desk; volunteer is the desk, not the session | same | by design; `unclaim`, `claim --take-over`, or automatic stale sweep (`stale_sweep.py` / `mill sweep-stale`, default >= 7 days idle with no card update and no `tw_start`, regardless of volunteer connection; `--dry-run` previews) | `verify/spin/todo.pml`, `verify/spin/sweep.pml` |
| tw runs / doings | stay live. The next `mill connect` reconcile closes live runs the client no longer lists (`doing.py:180-213`, `tw_failed` with `cause=reconcile`). If the desk never reconnects, `sweep_stale_tasks` / `sweep_offline_desks` close them only after `STALE_AFTER_S` = 24 h offline (`doing.py:72`, `:116-174`) | same, after the seat is marked down | reconcile or the 24 h sweep, not the disconnect itself | `doing.pml` still describes the pre-1207 focus layer; it does not model this sweep |
| child writers after the parent is gone | today: `ws rpc: sitting socket closed` (`client/ws/close_reconnect.py:221`) or no sitting connect. Under 1448: `MILL_SOCK` connection refused or `session ended`; no side door | same once the parent fds are closed | 1448 design (input); today's exact parent-pid bridge (`ws/bridge_files.py:236-269`) | no |

A hold whose `release_key` was never kept (the client mints the key, `outbound/__init__.py:487`, and the office stores only the hash) is recovered by Admin keyless `drop`, by design. A nested tw run is not ended when its parent run ends (card 1239); it is ended by its own exit, by reconcile, or by the 24 h sweep.

### Prevented row races (not gaps, but the write must stay in the SP)

These are the check-then-act handlers to test under card 1269 once Part A runs frames concurrently. The Python pre-check is often a separate `call()` (and a separate commit, because ordinary RPCs are not wrapped in `request_tx`). The mutation is safe only when the stored procedure repeats the guard under `FOR UPDATE` in one transaction. The same list is appended on card **1269**.

| Command | Python check (can go stale) | Write guard | Safe under concurrent frames? | Modelled? |
|---|---|---|---|---|
| `claim` / `claim --take-over` | `_h_claim` / `_claim_once` reads the card first (`rpc.py:2488-2560`) | `cmd_claim` locks seat then card (`sp_cmd.sql:131-134`) and re-checks volunteer (`:144` `card:claimed_by`, `:147` `card:stale_prior`) | yes, if both callers go through `cmd_claim`. Test: `tests/server/records/test_claim_lock_867.py::test_a_second_claim_waits_on_the_row_lock_and_is_refused` | `todo.pml` (`ASSIGN_LOCKED`) |
| `unclaim`, `pass` | desk-facing pre-check | `cmd_unclaim` (`sp_cmd.sql:175`), `cmd_pass` (`:209`) lock seat then card `FOR UPDATE` (`:223-226` for pass) | yes | `todo.pml` |
| `assign` | `_h_assign` `find` then "must relinquish first" (`rpc.py:2361-2368`) then `rec_todo.update` | `mill_todo_write` re-checks under the lock: `card:assign_guard` when a volunteer is already set (`sp_todo.sql:224-229`) | the row is safe; the Python line can disagree with the SP refusal | `todo.pml` (T03) |
| `unpark` | `_h_unpark` `find`, maybe `rec_tree.add`, then status check (`rpc.py:2693-2734`) then `update` | `mill_todo_write` refuses `card:unpark_status` if the card is not parked or open (`sp_todo.sql:219-222`) | the status move is safe. **Partial write:** `rec_tree.add` and `mill_todo_update` are two `call()` commits (`records/db.py:671`) when the RPC is not in `request_tx`. A crash between them can leave the card parked but already attached. Card **1461** | `todo.pml` (`UNPARK_GUARD`) does not model the attach step |
| `mark` | `_h_mark` lists recipients, then `rec_opened.insert` (`rpc.py:4091-4100`) | `mill_mail_open` reads `mail_to` `FOR UPDATE` and keeps the first `opened` (`sp_opened.sql:27-36`), so two opens push one receipt | the stamp is safe. The transition log is not: `emit_mark` always writes `unread->handled` after the insert, and a `mail-thread` read writes no log. Card **1451** | `mail.pml` (`OPEN_LOCKED`, `FIRST_OPEN`, receipts <= 1) |
| `hold` / `drop` | none that decides the write | `mill_hold_upsert` / `mill_hold_drop` lock seat, name, then hold (`sp_hold.sql:79-103`, `:156`) | yes. Unique `hold.resource_id` (`tables.sql:365`, `idx_hold`) | `holds.pml` |
| `replace-body` | the client must pass the stamp it read (`rpc.py:4508-4512`) | `mill_body_replace` locks seat then the item and refuses `body:stale` unless `p_expected` matches (`sp_body.sql:132-161`); unique history stamp | yes | not in the spin set (`activity_history.pml` is the history row) |

Retries get no idempotency key (1448 adds none). A repeated `send` or `reply` creates a second letter. That is already on card 1269 item 4, not a new card.

### Applied, but the caller sees a failure

After `_run()` returns, the command's `call()` has already committed (`records/db.py:671`). If `--take` kicked the socket during the handler, `asgi.py:355-358` returns `SESSION_WS_REQUIRED` instead of the success envelope. If `send_text` fails, the loop breaks (`asgi.py:717-718`) and the client sees `ws rpc: sitting socket closed` (`client/ws/close_reconnect.py:221`). The write stands. Card **1462**. Under 1448, `--take` still kills the old sessions; this ack gap remains unless the office rolls the command back or the client retries as idempotent. Not modelled.

### The row moves, the log does not

Ordinary desk RPCs are not wrapped in `request_tx`. `call()` commits, then a Python `emit_*` may run in a second transaction and is swallowed (`except Exception: pass`), for example `emit_claim` at `rpc.py:2577-2589`. Hold transitions are written inside the SP, and `tw.event` is inside `request_tx` (`rpc.py:4385`), so those two stay aligned. A crash or a soft-fail emit leaves the row ahead of the log. Card **1463**. The spin models describe the logical move, not this split.

## Live session after reset or retire (card 882)

When Admin resets a desk while a client session is still running, the seat token is cleared and that desk's holds are freed in the same call. The old session's next command is refused at the door with `invalid or expired Bearer; mill connect DESK to rejoin` (resolve_bearer of the cleared token). The SQL message `hold: desk has no live seat` is only the F186 backstop for a request that already passed auth. A `mill drop` of the freed hold is not refused with that message: it answers `released: false` (`not held by you`, or `held by OTHER, not you` if another desk took it). When the desk retires instead, holds are freed and a later hold is refused because the name is retired (`name retired: mill reclaim...`). Mutual exclusion for other desks is restored by the free either way.

The coverage matrix, production counts and alternative-path list are in [state-coverage.md](state-coverage.md).

## Gap cards

| Card | Owner | Gap |
|---|---|---|
| 1451 | builder | A mail-thread read writes no transition, and a re-mark logs `unread->handled` |
| 1452 | builder | `wake_stale` is never written, so the Wall's Stale wakes score is always 0 |
| 1453 | builder | Connect sessions do not pair across `--take`, and busy is not logged |
| 1454 | builder | 52 allowed edges have no writer; the dead hold-expired KPI; the purge comment |
| 1455 | builder | A one-point score reads `new`, not `met` |
| 1456 | builder | The wake expire roll-up deletes and inserts wakes with no transition |
| 1457 | wall-ui | The plan view paints shipped as done |
| 1269 | auditor (standing card) | Every write must be atomic per row; this review's handler list is on that card |
| 1461 | builder | `unpark` can attach the card and then die before the status write (two commits) |
| 1462 | builder | A command can commit, then `--take` or a closed socket makes the caller see a failure |
| 1463 | builder | The transition emit is a second transaction after `call()` commits, and can be dropped |
| 1468 | builder | Six wake writers insert a transition with no edge check; edges that left the allowed list are not pruned (1 off-edge row, 113 vs 111 edges) |
| 1469 | builder | Replace-body un-reads a handled letter with no edge and no row |
| 1470 | builder | The row state and its newest log row disagree (21 holds), and nothing checks this in production |
| 1471 | builder | 20 edges with a writer have no test, and 8 more are partial (the emitter-only tests are card 1056) |
| 1472 | auditor | SPIN properties for the rows with none in the SPIN column |
