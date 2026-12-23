---
name: verify-spin-wake-holds
description: Model-check the mill wake path, holds, 0.8.0 activities (mail, todo, doing, score, name), and the card 1125 activity_history design, with SPIN. Use when a change touches agent_coord/server/wake.py, push.py, the /ws handler in asgi.py, records/push.py, sp_push.sql, sp_hold.sql, records/hold.py, the hold/drop handlers, client/ws/, the reset and retire routines, or the 0.8.0 activity writers (sp_todo.sql, sp_cmd.sql, sp_doing.sql, sp_opened.sql, sp_score.sql, sp_beta_name.sql, fn_name.sql, mill/rpc/), or when someone asks whether the mill can deadlock, livelock, lose a wake, or break an activity invariant.
---

# Verify the mill with SPIN

## Does my change touch the modelled code?

Covered code (the sync commits are in `run.sh`: `SYNC` for wake and holds, `SYNC_080` for the 0.8.0 activities):

| Model | Code |
| :--- | :--- |
| `wake.pml` | `agent_coord/server/wake.py` (`_fire`, `_gate_open`, `_gate_take`, `lease_synced`, `_coalesced`, `_send_trailing`, `trail`, `lease_done`, `post_desk`); `agent_coord/server/api/mill/rpc/trail.py` (`_h_wake_done`); `agent_coord/server/push.py` (`emit`, `fanout`, `Hub.add`, `take_sync`, `connect_sync_frame`); `agent_coord/server/asgi.py` (`ws_endpoint`: add, sync, send; `_ws_handle_client_text` reply); `agent_coord/server/records/push.py`; `agent_coord/server/sql/sp_push.sql`; `agent_coord/client/ws/` (busy seat, card 834) |
| `holds.pml` | `agent_coord/server/sql/sp_hold.sql`; `agent_coord/server/records/hold.py`; `agent_coord/server/api/mill/rpc/holds.py` (`_h_hold`, `_h_drop`); `agent_coord/client/http.py` (`_refused_hold`); `agent_coord/server/sql/sp_join.sql` (`mill_join_reset`) and `sp_beta_name.sql` (`sp_name_retire`), which free a desk's holds (card 842) |
| `todo.pml` | `sp_todo.sql` (`mill_todo_write`, retire, reclaim); `sp_cmd.sql` (`cmd_claim`, `cmd_unclaim`, `cmd_pass`); `api/mill/rpc/cards.py` (`_h_assign`, `_h_unpark`) |
| `doing.pml` | `sp_doing.sql` (`mill_doing_put`, `mill_doing_finish`, `mill_doing_end`); `sp_join.sql` (join, reset, heartbeats); `sp_hold.sql` (take, drop, release desk); `sp_todo.sql` / `sp_cmd.sql` (card moves that write doing); `sp_beta_name.sql` (retire); `api/mill/rpc/` (`_doing_finish`, `_doing_after`) |
| `mail.pml` | `sp_opened.sql` (`mill_mail_open`); `sp_mail.sql` (send, reply, add, remove) |
| `score.pml` | `sp_score.sql` (score, target, retire, revive, Wall writers) |
| `name.pml` | `sp_beta_name.sql` (`sp_name_retire`, `sp_name_reclaim`); `fn_name.sql` (`MILL_NAME_PUT`); `sp_join.sql` (`mill_join_upsert`, `mill_join_reset`) |

`run.sh` prints `note: covered code changed since SYNC` (or `SYNC_080`) when any covered file differs from the pin.

`activity_history.pml` is a design model of the card 1125 MVP (targeted at 0.8.14). Nothing is built, so it has no covered-code pin and no `SYNC` entry. Rerun A01-A09 and X01-X15 when the activity_history design changes. Once the build lands, add a pin and the covered writers (the replace-body procedure, the claim path, mail open and the todo and mail reads).

## Run

    verify/spin/run.sh            # every check, about five to eight minutes
    verify/spin/run.sh W07        # one check, with its trail
    verify/spin/run.sh --strict   # any violation fails

Needs `spin` 6.5.x (`apt-get install spin`) and gcc. Exit 0 means every
check matched its expectation in the table inside `run.sh`. Known findings
and deliberate mutations are listed there as `violated`; they are findings
or mutants, not passes.

## Read a result

- `pass`: no counterexample in the whole state space of that configuration.
- `violated`: `run.sh ID` prints the trail. Read it as steps of the code:
  each line names a model line, and each model step carries a comment with
  the code line it stands for.
- A check that differs from its expectation: first decide whether the code
  changed (a real bug or a fixed finding) or the model is wrong. A model bug
  usually shows as a trail with a step the code cannot take. Fix the model, not
  the expectation, unless the code really changed.

## Pins

| Pin | In `run.sh` | What it is |
| :--- | :--- | :--- |
| `SYNC` | wake and holds | the commit the wake and hold models last matched |
| `DOC_080` | 0.8.0 design | `docs/requirements/beta/activity-states-080.md` (PR #226) |
| `SYNC_080` | 0.8.0 code | release/0.8.0 lane B head the activity models last matched |

When the models describe the code at a new commit, move the pin in `run.sh`
and the commit named in `README.md` forward. Only then.

## Change the models when the code changes on purpose

1. Edit the model step that stands for the changed code; keep one atomic
   block per indivisible code step (one lock hold, one stored procedure).
2. Run `run.sh`. Update an expectation only when the code change explains it
   (for example a fix that turns a FINDING into `pass`), and say so in the
   commit. Keep the old-shape mutant (`-DSwitch=0` or a `MUT_*` define)
   failing so the property still guards something.
3. Keep the mutations (M01-M21) failing; a mutation that passes means the
   property no longer guards anything.
4. Key the 0.8.0 models on transition ids (T4, D8, H5, ...), not on the
   spelling of the act. Acts and CLI verbs can rename; the ids stay.
5. When the models describe the code at a new commit, move `SYNC` or
   `SYNC_080` and the commit named in `README.md` forward. Only then.

## Expected results (summary)

Wake and holds: see the results table in `README.md` (W01-W25, L01-L06,
H01-H13, M01-M07, M21). Findings 1-3 and 9-10 are fixed on main; W23, W24,
W25 and L05 keep the old orders failing.

0.8.0 activities at `SYNC_080` (the 0.8.0 release, 8a80dc1): every check in
the `T*`, `D*`, `E*`, `S*`, `N*`, `R*` and `M08`-`M20` rows of `run.sh`
matches its expectation. Switches default to the code; a `-DSwitch=0` or
`MUT_*` row is the pre-fix shape and must stay `violated`. One finding stays
open at the pin: N03 (join locks the name row, but re-checks it with a plain
read, which under REPEATABLE READ sees the snapshot from before the lock;
N04 passes under READ COMMITTED).

Live wake modes (card 1144, V01-V24): the `LIVE` block of `wake.pml` (F1, F2,
F7) reads main at 8bae076 and ec280da (#416, `TW_GUARD=1`); the `READ_DROP`
block of `holds.pml` reads F3 at ec280da. Both blocks are off by default, so
the other checks are unchanged. Open at ec280da: V05 (wasted-wake count,
modelled), V07 (busy on its own exited connect), V12 (unclear: a send into a
socket the office has not closed), V14 and V15 (`pending()` counts rows sent
live), V23 (a second-shell sync printed after a drop reply). See `README.md`.

Card 1267 runs (K01-K31, M25-M37): the `RUNS` block of `holds.pml`, off by
default. `OWNER=0` is today's desk-owned hold (release/0.8.16 head 77ed251):
K01-K04 are `violated` (two runs of one desk both own the hold, a same-desk
drop frees the other run's hold, no TTL, a soft-fail refusal row). `OWNER=2`
is the card's release-key design as PR #490 (head 047b9f5, not merged) builds
it: K15-K17, K20, K21, K27, K28, K31 pass; K18, K19 are reachability goals;
K22 and K29 are by design; K23 (per-desk stale rule), K25 and K26 (a receiver
that relies on a letter copy without `mill hold X --key K`) are findings; K30 (a refused
keyless drop's row soft-failed before card 1271; fixed, K31 is the code) is modelled; K24 is the counterfactual #490
rules out; M32-M37 are its mutations. `OWNER=1` (K05-K14, M25-M31) is the
run-token design of letter 6649, kept as the comparison. When #490 lands, add
its procedures to the `holds.pml` row above, flip the `OWNER` default to 2,
and keep `OWNER=0` rows as the old shape. `verify/hold-code` anchors the same
code line by line. Liveness claims run in
the `liveltl:NAME` mode.

Card 1125 activity_history MVP design (no code pin): every A01-A09 and X01-X15 row matches its expectation. A07 and A08 are expected violations; X01-X15 are mutations that must stay violated. See `README.md`.
