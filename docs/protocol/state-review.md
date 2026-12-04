# State review (card 1099)

This page has one table per mill type. Each table lists every state a row can be in, the command or server action that moves it, and whether the move is written down. It was read from the code at main `f6daf985`; the files it cites are the same at release/0.8.20 `b61d5c64`. It replaces the 0.7.19 line numbers in [activity-states.md](activity-states.md) for the types listed here, and it adds the types that page left out: wake, connect, tw, label, tree and roster.

How to read the columns:

- **Kind.** *Explicit* means a column or value stores the state. *Implicit* means the state is derived from other data, such as a missing row, an age, or the latest transition.
- **Written.** *row* means the table row changes. *log* means a `transition` row is written (`agent_coord/server/sql/tables.sql:468`). *none* means nothing records the state. *log only* means the state exists nowhere but the transition log.
- **Entry -> exit.** The command or server action that moves a row into the state and out of it.
- **Wall.** How the Wall shows the state, or *not shown*.

The allowed moves are listed in `agent_coord/server/transition_enums.py:185-303` (`ALLOWED_TRANSITIONS`) and seeded into `transition_edge` at `tables.sql:499-617`. Both lists hold the same 111 edges. A writer that tries an edge outside the list is refused (`agent_coord/server/sql/sp_transition.sql:46`). The `transition` and `transition_edge` tables accept six activity types: mail, todo, doing, hold, score and wake (`tables.sql:471`). Connect moves are logged under `doing`. Label, tree and roster are names (`name.type`, `tables.sql:67`) and have no transition log.

Paths are from the repo root. `rpc.py` is `agent_coord/server/api/mill/rpc.py`, and `sql/` is `agent_coord/server/sql/`.

## mail

A letter has two parts: the `mail` row (`tables.sql:214`) and one `mail_to` row per recipient (`tables.sql:239`).

| State | Kind | Written | Entry -> exit | Wall |
|---|---|---|---|---|
| letter live | explicit (the `mail` row exists) | row; log `none->live send_or_queue` (`mail_activity.py:59`) | `mill send` / `mill reply` (`rpc.py:1448`, `rpc.py:1848` -> `sql/sp_mail.sql:235`) -> deleted | Mail tab rows |
| letter deleted | explicit (`activity.deleted`) | row; no log | `mill_mail_delete` (`sp_mail.sql:292`) has no CLI path | not shown |
| unread (asked) | explicit (`mail_to.opened` NULL, `asked`=1) | row; log `none->unread send_or_queue` | send/reply, or `mill add mail:N D` (`rpc.py:3623` -> `sp_mail.sql:58`, no log) -> handled | per-desk unread count (`mail/mail-paint.js:11`) |
| copied | explicit (`asked`=0, `tables.sql:239`) | row | the desk is in the room but not named on the letter | not shown apart from unread |
| handled | explicit (`opened` stamped) | row; log `unread->handled mark` from `mill mark` only (`rpc.py:4105`) | `mill mark` (`rpc.py:4081`), `mill reply` (parent, `rpc.py:1998`), or a whole `mill mail-thread` read (`rpc.py:2166-2188`, **no log**) | the agent unread count drops; a human open on the Wall is a soft cue only (`mail-paint.js:13`) |
| answered | implicit (log only) | log `->answered` (`rpc.py:2003`) | `mill reply` on the parent | not shown |
| delivered, woken | implicit (log only) | log (`agent_coord/server/wake.py:1783-1784`) | a webhook POST carries the letter | not shown |
| receipt pending | explicit (`mail_to.receipt`=1, `opened` NULL) | row | `--receipt` on send/reply -> the first open pushes one `{kind: receipt}` (`sql/sp_opened.sql:9`) | receipt flag (`mail/mail.js:350`) |
| removed | explicit (the `mail_to` row is gone) | row; no log | `mill remove mail:N D` (`sp_mail.sql:133`) | the letter leaves the desk's list |

Disagreements:

- `activity-states.md:38` (M4) and `:40` (M6) describe moves that the log gets wrong. A mail-thread read writes no transition, and a second mark writes `unread->handled` again (`mail_activity.py:125-139`). Card **1451**.
- `mill reply` logs `send_or_queue`, not the seeded `none->live reply` edge, because `_h_reply` calls `_h_send` (`rpc.py:1993`). `mail_activity.emit_reply` has no caller.
- The Wall's lean mail cast has no `opened` field, so it never invents unread state; desk unread comes from `floor.desk_unread` (`mail/mail.js:355`).

## todo

| State | Kind | Written | Entry -> exit | Wall |
|---|---|---|---|---|
| parked | explicit (`todo.status`, `tables.sql:271`) | row; log `create_parked` | `create todo --status parked` (`rpc.py:2611`) -> `unpark` (`rpc.py:2693`; refused unless the card is parked, `rpc.py:2722`) | floor issues list (`todo/todo.js:14-22`) |
| open | explicit | row; log | create, unpark, unclaim (`rpc.py:2774`), `pass --back` with no volunteer -> claim, assign | board |
| claimed | explicit, plus `claimed_at` | row; log `claim`, `assign`, `take_over` (`rpc.py:2488`, `rpc.py:2353`) | -> unclaim, pass (ship) | board; plan view paints it as "doing" (`todo-paint.js:506`) |
| shipped | explicit | row; log `pass_ship` (`rpc.py:2857`) | volunteer `pass` -> asker `pass --done`, or `pass --back` | board; **plan view paints it as done** (`todo-paint.js:505`), card **1457** |
| done | explicit | row; log `pass_done` | -> `pass --back` | hidden unless `--done` |
| retired | explicit (`activity.deleted`; the status is kept) | row; log `any->retired` (`sql/sp_todo.sql:437`) | `retire todo` (`rpc.py:1184`) -> `reclaim todo` (`rpc.py:1231`; log `retired->prior`, `sp_todo.sql:473`) | not shown |
| eta overdue, stale claim, started, progress | implicit (`eta_at`, `claimed_at` age, `started_at`, progress token) | row fields; no log | `mill todo R NEED --eta/--started/--progress` | card chips |
| text edited | explicit (`activity_history`, `tables.sql:316`) | history row; the seeded `any->same note` edge is not written | `replace-body` | edit history |

Disagreements: the doc's T15 delete exists only through a test-only RPC, and `todo live->deleted delete_probe` has no live writer.

## hold

| State | Kind | Written | Entry -> exit | Wall |
|---|---|---|---|---|
| no row | implicit | none | first `mill hold NAME` -> held (log `no_row->held hold_grant`, `sql/sp_hold.sql:141`) | not shown |
| held | explicit (`hold.desk_id` set, `tables.sql:356`) | row; log | `hold` (`rpc.py:2988` -> `sp_hold.sql:34`) -> drop | the desk's holds list (`session/desk-paint.js:47`, `:118`) |
| held, key handed on | explicit | log `held->held hold_refresh` (`sp_hold.sql:134`) | `hold NAME --key KEY` | as held |
| free | explicit (`desk_id` NULL; the row stays) | row; log `hold_drop` (`sp_hold.sql:192`), or `hold_force` for an Admin drop with no key (`rpc.py:3086-3088`), or a reset or retire (`sp_hold.sql:218-230`) | `drop NAME --key KEY` (`rpc.py:3048` -> `sp_hold.sql:156`) | gone from the list |
| refused | implicit (log only) | log `any->refused hold_refuse` (`sp_hold.sql:144`, `:200`, `rpc.py:3069`) | a second take, or a wrong or spent key | not shown |
| expired, wait-acquired | never reached | none | `hold_activity.emit_expire` and `emit_wait_acquire` have no caller | not shown |

Disagreements: `docs/protocol/skill.md:73` says holds never expire, yet an `expired` edge and a `hold.expired_n` KPI (`hold_activity.py:24`) exist. Card **1454**.

## doing (the row)

A doing row is one tw run (card 1207). The `doing` table (`tables.sql:340`) has no state column. The state is the latest transition, and the terminal states are `finished`, `failed`, `stale` and `cleared` (`agent_coord/server/records/doing.py:51`).

| State | Kind | Written | Entry -> exit | Wall |
|---|---|---|---|---|
| idle (born, no start yet) | implicit (row with no transition) | row | `mill_doing_task` (`sql/sp_doing.sql:44`) -> active | not shown |
| active | implicit (log only) | log `tw_start`, `tw_resume`, `tw_call` | tw start/resume (`doing.py:388-393`) | live doing text (`doing/doing-paint.js:114`) |
| waiting | implicit (log only) | log `tw_wait` | tw stall (quiet output, `agent_coord/client/tw/notice.py:43`) | the waiting state (`rd/rd-model.js:192`) |
| finished, failed | implicit (log only) | log `tw_finished`, `tw_failed` (exit 0 vs other, crash) | tw exit/crash; also connect reconcile (`doing.py:180-213`) | history; the run is no longer live (`doing-paint.js:135`) |
| stale | implicit (log only) | log `tw_stale` | the desk has been offline `STALE_AFTER_S` = 24 h (`doing.py:72`); swept at the cap or by the tick (`doing.py:116-174`) | stale flag (`doing-paint.js:115`) |
| cleared | implicit (log only) | log `any->cleared clear` (`sp_doing.sql:79-100`) | desk reset, retire or clock-out (`sql/sp_join.sql:127`, `:157`; `sp_beta_name.sql:204`) | gone |
| live while the desk is connected but tw is gone | implicit | none | only the next connect's reconcile closes it | shows as live |

Disagreements: `doing.py:69-71` says a sweep runs only at the cap, but `sweep_offline_desks` (`doing.py:151`) also sweeps on the score tick. Nine legacy doing edges (`doing_put`, `finish_*` and others) have no writer. Card **1454**.

## tw (the client run)

| State | Kind | Written | Entry -> exit | Wall |
|---|---|---|---|---|
| refused, no sitting connect | implicit (client) | none | `tw CMD` outside a connect's shell | not shown |
| cap refused | implicit | none (a reply) | eight live runs (`TASK_CAP`, `doing.py:50`) and nothing stale to sweep (`doing.py:383-388`) | not shown |
| started, running, stalled, resumed, ended | explicit on the server as the doing states above | log | `tw.event` kinds start, stall, resume, exit, crash (`rpc.py:4278`, `rpc.py:4300`) | run tree (`/api/v1/doing?run=`, `doing-paint.js:11`) |
| match, overflow, retry | implicit | metrics only, no transition (`doing.py:510`) | `tw.event` | not shown |
| lost (the connect lost the run) | implicit | a crash event queued with cause `lost` (`agent_coord/client/tw/link.py:700-715`) | the link loses the run | as failed |
| nested | explicit (parent link, card 1239) | row meta | start with a parent watch id | run tree |

Card 1448 (connect-share) is open and has not landed. It changes how descendant processes reach a sitting connect. When it lands, add any new run-to-connect states here.

## wake

The `wake` row (`tables.sql:446`) stores `state` as free text. The values written are `queued`, `sent`, `missed`, `error`, `retry_armed` and `taken`. Lease states exist only as transitions keyed `lease:TOKEN` (`agent_coord/server/wake_lease.py:25`).

| State | Kind | Written | Entry -> exit | Wall |
|---|---|---|---|---|
| queued | explicit | row; log `none->queued` (`sql/sp_push.sql:74-76`) | `mill_push_put` (`sp_push.sql:11`) -> sent, missed or error | not shown |
| sent, missed, error | explicit | row; log (`sp_push.sql:77-85`, `sql/sp_cmd.sql:381-407`, `wake.py:1555`) | the POST outcome; `sent->missed` when owed (`sp_cmd.sql:381`) | missed and error counts in the expire summary |
| retry_armed | explicit | row; log `error->retry_armed` (`wake.py:1597-1607`) | webhook retry | not shown |
| taken | explicit | row; log `->taken wake_deliver` (`sp_cmd.sql:424`, `sp_push.sql:117`, `sp_mail.sql:349`) | a connect sync or read hands it over | not shown |
| lease live | implicit (log only) | log `ring->lease_live` (`wake_lease.py:76-96`) | a POST takes the lease -> done, expired or cleared | the desk's reach is "wake" (`rd-model.js:189-192`) |
| lease done, expired, cleared | implicit (log only) | log (`wake_lease.py:111-150`) | `mill wake-done` (`rpc.py:4128`), the lease timeout, a clear | Stale wakes share (`rd-model.js:761`) |
| stale done | implicit | **none**: logged only (`wake.py:1066`, `:1087-1092`) | `wake-done --lease OLD` | the score reads 0. Card **1452** |
| rolled up (expired summary) | explicit (cause `expired`, state `missed`) | row; **no log**, and untaken rows are deleted (`sp_push.sql:229-253`) | `mill_push_expire` | not shown. Card **1456** |

Disagreements: 19 wake edges have no writer, among them `coalesced`, `sitting`, `skipped`, `push_pending`, `unread_owed` and `lost_unread`. The `ring` state is the from-state of `ring->lease_live`, but no edge into `ring` is ever written. The `tables.sql:442` comment says hand-back does not delete, and the roll-up does delete. Cards **1454** and **1456**.

## score

| State | Kind | Written | Entry -> exit | Wall |
|---|---|---|---|---|
| none | implicit | none | the first server point | not shown |
| defined (a target, no points) | explicit (`score` row, `tables.sql:375`) | row; no log | `mill_score_define` (`sql/sp_score.sql:295`), server or Admin only | score tab |
| live | explicit (`score_point` rows, `tables.sql:404`) | row; log `score_point` only for tw-run metrics (`doing.py:497-507`) | server ticks and admin upserts (`agent_coord/server/score_tick.py:5`) | score tab |
| retired | explicit (`activity.deleted`) | row; no log | `mill_score_retire` (`sp_score.sql:363`); the next point revives it | left off the list |
| trend new, improving, worse, flat, met | implicit (derived, `agent_coord/server/score_series.py:65-80`) | none | each read | score tab; the pulse strip uses its own words, better, flat and worse (`agent_coord/web/wall_logic/score.py:329`) |

Disagreements:

- Desk writes are refused (`rpc.py:3216-3218`, matching `skill.md:90`). The S1-S6 rows in `activity-states.md:235-240` still describe desk `mill score R NAME V` and `retire score`.
- With one point, the trend reads `new` even when the target is met. Card **1455**.

## connect (seat and session)

| State | Kind | Written | Entry -> exit | Wall |
|---|---|---|---|---|
| no seat | implicit (no `seat` row, or `token_hash` NULL) | none | `mill join` -> seated (`sql/sp_join.sql:27`; the `join` edge is never written) | not shown |
| seated, offline | explicit (`seat.token_hash` set, `time_disconnect` set) | row | last socket down (`agent_coord/server/push.py:166-169`) | away or stale row (`session/desks-rows.js:93-99`) |
| connected | explicit (`time_connect` set, `time_disconnect` NULL) plus the Hub room in memory (`push.py:391-397`) | row; log `seated->connected` (`agent_coord/server/connect_activity.py:108-118`) | a /ws sit -> the last socket leaves (log `connected->seated`, `records/join.py:60-80`) | connected desk rows (`rd-model.js:192`) |
| busy, refused | implicit | log line only (`push.py:131-135`, close 4409) | a second connect while the seat is held | not shown |
| superseded | implicit | none for the old session (`push.py:136-149`) | `mill connect --take` | not shown. Card **1453** |
| reachable by wake | implicit (webhook armed, no socket) | `seat.endpoint_url`, `wake_on` | `join --webhook-url-file` | "wake" state (`rd-model.js:189-191`) |
| reset | explicit (`token_hash` cleared; holds freed, doings cleared) | row; holds and doings logged; the `reset_seat` edge is never written | Admin `mill reset seat` (`sp_join.sql:135`) | not shown |
| retired | explicit (`name.deleted`) | row | `mill retire` (`sql/sp_beta_name.sql:173`) -> `reclaim` (`:218`) | not shown |

Card 1448 (connect-share) is open and has not landed. It may add per-caller sessions on one connect. When it lands, add those session states here.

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
| seeds (Office id 1, Admin id 2) | explicit | row | cannot be renamed, deleted or reclaimed (`sp_beta_name.sql:152`, `:184-185`, `:225`) | always shown |

## Unwritten edges

Of the 111 allowed edges, 60 have a live writer and 51 have none. Writers were counted by reading every `Reason.*` use outside `transition_enums.py`, plus every `INSERT INTO transition` and `CALL mill_transition_put` in `sql/`. The install backfill at `agent_coord/install/migrate.py:2824` and `:2897` is not counted. Card **1454** asks that each of these get a writer or be marked reserved.

- doing (9): `active->active doing_newer`, `active->finished finish_drop`, `finish_pass`, `finish_reply`, `active->waiting doing_wait`, `idle->active doing_put`, `no_seat->seated join`, `seated->reset reset_seat`, `waiting->waiting wait_cycle`.
- hold (3): `any->same hold_peek`, `held->expired hold_expire`, `refused->held hold_wait_acquire`.
- mail (10): `any->refused orphan_refuse`, `any->refused size_limit`, `handled->handled mark`, `handled->removed remove_recipient`, `live->deleted delete_probe`, `none->live reply`, `none->unread add_recipient`, `unread->handled thread_read`, `unread->removed remove_recipient`, `unread->unread preview`.
- score (8): `any->refused score_refuse`, `defined->live score_point`, `defined->retired score_retire`, `live->live score_retarget`, `live->retired score_retire`, `none->defined score_define`, `retired->defined score_revive`, `retired->live score_revive`.
- todo (2): `any->same note`, `live->deleted delete_probe`.
- wake (19): `any->coalesced wake_coalesce`, `any->sitting wake_sit`, `any->skipped wake_skip`, `fail->retry_armed wake_retry`, `idle->push_pending wake_queue`, `lease_live->idle wake_sitting`, `lease_live->idle wake_stale`, `lease_live->trail wake_trail`, `left->ring wake_ring`, `none->unread_owed wake_owed`, `push_pending->drained wake_deliver`, `push_pending->lease_live wake_fail`, `push_pending->lease_live wake_sent`, `retry_armed->drained wake_drain`, `retry_armed->idle wake_drain`, `sitting->left wake_leave`, `unread_owed->lease_live wake_fail`, `unread_owed->lease_live wake_sent`, `unread_owed->lost_unread wake_lost`.

## Gap cards

| Card | Owner | Gap |
|---|---|---|
| 1451 | builder | A mail-thread read writes no transition, and a re-mark logs `unread->handled` |
| 1452 | builder | `wake_stale` is never written, so the Stale wakes score is always 0 |
| 1453 | builder | Connect sessions do not pair across `--take`, and busy is not logged |
| 1454 | builder | 51 allowed edges have no writer; the dead hold-expired KPI; the purge comment |
| 1455 | builder | A one-point score reads `new`, not `met` |
| 1456 | builder | The wake expire roll-up deletes and inserts wakes with no transition |
| 1457 | wall-ui | The plan view paints shipped as done |
