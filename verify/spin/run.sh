#!/usr/bin/env bash
# run.sh - run every SPIN check of the wake path, holds (card 1267 runs included), 0.8.0 activity models, and the card 1125 activity_history MVP design model, with fixed flags.
#
# Each check has an expected result: pass, or violated (a known finding or a
# mutation that must fail). The run exits nonzero when any check differs from
# its expectation, when spin or the C compiler fails, or when a search is not
# exhaustive (depth limit hit, out of memory). --strict also exits nonzero on
# any violation, expected or not.
#
#   verify/spin/run.sh            all checks
#   verify/spin/run.sh --strict   all checks; any violation fails the run
#   verify/spin/run.sh W06        one check by id (prints its trail)
#   OUT=DIR verify/spin/run.sh    keep pan output and trails in DIR
#
# Needs spin (6.5.x) and a C compiler. Searches are exhaustive: no BITSTATE.
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
STRICT=0; ONLY=""
for a in "$@"; do case "$a" in --strict) STRICT=1;; -h|--help) sed -n 2,16p "$0"; exit 0;; *) ONLY="$a";; esac; done
command -v spin >/dev/null || { echo "run.sh: spin not found (apt-get install spin, or build github.com/nimble-code/Spin)"; exit 2; }
CC="${CC:-gcc}"; command -v "$CC" >/dev/null || { echo "run.sh: no C compiler ($CC)"; exit 2; }
OUT="${OUT:-$(mktemp -d)}"; mkdir -p "$OUT"
DEPTH=300000

# The commit at which the wake and hold models were last confirmed to describe the
# code: PR #322's head (0.8.4 main plus card 889). Main at 0.8.5 differs in
# covered files by rpc/ (cards 974/979, and #892: reset and retire call
# gate_clear, not modelled yet), asgi.py (#985 seat touch, not wake code) and a
# push.py comment.
SYNC=c1c1d87
COVERED="agent_coord/server/wake/ agent_coord/server/push/ agent_coord/server/asgi/
agent_coord/server/records/push.py agent_coord/server/sql/sp_push.sql
agent_coord/server/sql/sp_hold.sql agent_coord/server/records/hold.py
agent_coord/server/api/mill/rpc/ agent_coord/client/http/
agent_coord/client/ws/ agent_coord/__main__.py agent_coord/cli/ agent_coord/server/sql/sp_join.sql agent_coord/server/sql/sp_name.sql agent_coord/server/sql/sp_beta_name.sql"
ROOT="$(git -C "$HERE" rev-parse --show-toplevel 2>/dev/null || true)"
if [ -n "$ROOT" ] && git -C "$ROOT" cat-file -e "$SYNC^{commit}" 2>/dev/null; then
  # shellcheck disable=SC2086
  changed=$(cd "$ROOT" && git diff --name-only "$SYNC" -- $COVERED | tr '\n' ' ')
  [ -n "$changed" ] && echo "note: covered code changed since $SYNC: $changed- recheck the models (SKILL.md)"
fi

# The 0.8.0 activity models (todo, doing, mail, score, name) describe the design in
# docs/requirements/beta/activity-states-080.md at DOC_080 and the code at SYNC_080
# (the 0.8.0 release, main 8a80dc1). Move both when that code changes.
DOC_080=c2a91f9
SYNC_080=8a80dc1
COVERED_080="agent_coord/server/sql/sp_todo.sql agent_coord/server/sql/sp_cmd.sql
agent_coord/server/sql/sp_doing.sql agent_coord/server/sql/sp_join.sql agent_coord/server/sql/sp_hold.sql
agent_coord/server/sql/sp_opened.sql agent_coord/server/sql/sp_score.sql agent_coord/server/sql/sp_beta_name.sql
agent_coord/server/sql/fn_name.sql agent_coord/server/api/mill/rpc/"
if [ -n "$ROOT" ] && git -C "$ROOT" cat-file -e "$SYNC_080^{commit}" 2>/dev/null; then
  # shellcheck disable=SC2086
  changed=$(cd "$ROOT" && git diff --name-only "$SYNC_080" -- $COVERED_080 | tr '\n' ' ')
  [ -n "$changed" ] && echo "note: 0.8.0 covered code in this checkout differs from $SYNC_080: $changed- recheck todo, doing, mail, score, name"
fi

# id | model | defines | mode | expect | what it shows
CHECKS='
W01|wake|-DN=2 -DSESSIONS=1 -DMAXFAIL=2|safety|pass|one wake per lease; no invalid end state (main)
W02|wake|-DN=3 -DSESSIONS=1 -DMAXFAIL=0 -DMULTI=0|safety|pass|same, three items, one connect per run (more runs out of memory)
W03|wake|-DN=2 -DSESSIONS=2 -DMAXFAIL=1 -DUNREAD=0|safety|pass|same, two connects of the desk
W04|wake|-DN=3 -DSESSIONS=1 -DMAXFAIL=0 -DMULTI=0|no_loss|pass|no taken row is lost, one connect at a time, three items
W05|wake|-DN=2 -DSESSIONS=2 -DMAXFAIL=0 -DUNREAD=0|no_loss|pass|main (831 fix shipped): a superseded connect (--take) loses no rows
W06|wake|-DN=2 -DSESSIONS=2 -DREFUSE=1 -DMAXFAIL=0 -DUNREAD=0|no_loss|pass|connect -r (4409) never supersedes, so nothing is lost
W07|wake|-DN=2 -DMAXFAIL=0|live|pass|card 887 fix (PR #218): lease check and record in one hold: every item delivered
W08|wake|-DN=2 -DMAXFAIL=2 -DATOMIC_EMIT=1|live|pass|#300 (827 live since 0.8.3): two POSTs in a row fail, the retry chain delivers
W09|wake|-DN=2 -DMAXFAIL=0 -DATOMIC_EMIT=1|live|pass|no loss and no races: every item delivered
W10|wake|-DN=2 -DMAXFAIL=0 -DATOMIC_EMIT=1 -DRECEIPT=1|live|violated|BY DESIGN: a receipt never rings; it waits for a connect
W11|wake|-DN=2 -DMAXFAIL=2 -DRESTART=1|safety|violated|minor: a wall restart forgets the window; a 2nd POST inside the lease
W12|wake|-DN=2 -DATOMIC_EMIT=1 -DRETRIES=2 -DMAXFAIL=2|live|pass|#300: one POST plus 2 retries outlasts 2 lost POSTs in a row (the code makes 12 to 64 in about 1 h)
W13|wake|-DN=2 -DATOMIC_EMIT=1 -DRETRIES=2 -DMAXFAIL=3|live|violated|#300: 3 lost in a row outlast 1 POST + 2 retries (the bound, not a finding)
W14|wake|-DN=2 -DLEASE=0 -DPUTFIRST=1 -DRING_ON_LEAVE=1 -DMAXFAIL=0|live|pass|pre-886 gate, fix 832: queue first, mark sent after a live send, ring on leave: no strand
W15|wake|-DN=3 -DLEASE=0 -DPUTFIRST=1 -DRING_ON_LEAVE=1 -DMAXFAIL=0|live|pass|same, three items
W16|wake|-DN=2 -DLEASE=0 -DPUTFIRST=1 -DRING_ON_LEAVE=1 -DRETRIES=2 -DMAXFAIL=2|live|pass|#300 + fix 832, real interleaving, lossy receiver
W17|wake|-DN=2 -DPUTFIRST=1 -DRING_ON_LEAVE=1 -DRETRIES=2 -DMAXFAIL=255|live|violated|EXPECTED: a receiver down forever; no bounded retry helps
W18|wake|-DN=2 -DSESSIONS=2 -DMAXFAIL=0 -DACK_AFTER_SEND=1 -DUNREAD=0|no_loss|pass|fix 831: read, send, then delete: a superseded connect loses nothing
W19|wake|-DN=3 -DLEASE=0 -DSESSIONS=2 -DMAXFAIL=1 -DACK_AFTER_SEND=1 -DPUTFIRST=0 -DRING_ON_LEAVE=0 -DUNREAD=0|no_loss|pass|fix 831 alone, three items, a lossy receiver (both fixes at N=3: the search ran out of memory)
W20|wake|-DN=2 -DSESSIONS=2 -DMAXFAIL=1 -DACK_AFTER_SEND=1 -DPUTFIRST=1 -DRING_ON_LEAVE=1 -DUNREAD=0|safety|pass|both fixes: still one wake per window, no invalid end state
W21|wake|-DN=2 -DSESSIONS=2 -DMAXFAIL=0 -DACK_AFTER_SEND=1 -DPUTFIRST=1 -DRING_ON_LEAVE=1 -DUNREAD=0|no_loss|pass|both fixes, two connects: nothing lost
W22|wake|-DN=2 -DLEASE=0 -DSESSIONS=2 -DMAXFAIL=0 -DACK_AFTER_SEND=1 -DPUTFIRST=1 -DRING_ON_LEAVE=1 -DUNREAD=0|live|pass|both fixes, two connects, pre-886 gate: every item delivered
W23|wake|-DN=2 -DSESSIONS=2 -DMAXFAIL=0 -DACK_AFTER_SEND=0 -DUNREAD=0|no_loss|violated|pre-831 order (take, then send): a superseded connect loses taken rows
W24|wake|-DN=2 -DLEASE=0 -DMAXFAIL=0 -DPUTFIRST=0 -DRING_ON_LEAVE=0|live|violated|pre-832 order (POST, then queue): perfect receiver, still stranded
W25|wake|-DN=2 -DMAXFAIL=0 -DHOLD1=0|live|violated|pre-887 order (#216): peek sees the lease, wake-done ends it, the record finds none: no POST
L01|wake|-DN=2 -DMAXFAIL=0|no_stale_done|pass|card 888 fix (PR #218): wake-done --lease TOKEN ends only its own lease
L02|wake|-DN=2 -DMAXFAIL=1 -DLEASE=0 -DMULTI=1 -DONE_RUN=1|safety|violated|pre-886 design: a connect frees the gate mid-run, a second POST lands (the storm)
L03|wake|-DN=2 -DMAXFAIL=1|safety|pass|lease: no new POST while the last lease is held (done or timeout ends it)
L04|wake|-DN=2 -DMAXFAIL=0 -DATOMIC_EMIT=1|live|pass|lease with emits atomic: done or timeout, every item delivered
L06|wake|-DN=2 -DMAXFAIL=0 -DLAPSE_FIRING=1|no_stale_done|pass|card 890: a lease lapses while its POST is in flight and a newer lease starts; the run still holds the token of its own take
L05|wake|-DN=2 -DMAXFAIL=0 -DTOKEN=0|no_stale_done|violated|no token (older client): a run that outlives its lease ends the lease of the next run
M06|wake|-DN=2 -DMAXFAIL=0 -DATOMIC_EMIT=1 -DMUT_DONE_ANY|live|violated|mutation of the lease: wake-done sends no trailing POST
M07|wake|-DN=2 -DMAXFAIL=0 -DMUT_RUN_CURRENT|no_stale_done|violated|mutation of card 888: the run binds the lease current at its start, not the token its POST carried
M21|wake|-DN=2 -DMAXFAIL=0 -DLAPSE_FIRING=1 -DMUT_LATE_TOKEN|no_stale_done|violated|mutation of card 890: the POST body reads the lease current at send time, not the token its take returned
M01|wake|-DN=2 -DMUT_SPLIT_GATE|safety|violated|mutation: peek-then-set gate gives two wakes in one window
M02|wake|-DN=2 -DATOMIC_EMIT=1 -DRETRIES=2 -DMAXFAIL=2 -DMUT_827_NOGEN|live|violated|mutation: an old chain that runs out cancels a newer chain
M04|wake|-DN=2 -DPUTFIRST=1 -DRING_ON_LEAVE=1 -DMAXFAIL=0 -DMUT_SENT_EARLY|live|violated|mutation of fix 832: mark sent at hand-off, no ring when no socket took it
W26|wake|-DN=2 -DMAXFAIL=0 -DSITTING_DONE=0|ltl:no_dup_done|violated|pre-#322 (main 0.8.4): wake-done inside the connect POSTs its trailing wake to the sitting desk
W27|wake|-DN=2 -DMAXFAIL=0|ltl:no_dup_done|pass|#322 (card 889): wake-done while sitting ends the lease and sends no trailing POST
M24|wake|-DN=2 -DMAXFAIL=0 -DMUT_SIT_NOGUARD|ltl:no_dup_done|violated|mutation of #322: no sitting guard, wake-done POSTs its trailing wake to the sitting desk (keeps W27 from being vacuous)
W28|wake|-DN=2 -DMAXFAIL=0|handled|pass|#297 + #322: every item delivered and every letter opened, a run may leave letters unread once
W29|wake|-DN=2 -DMAXFAIL=0 -DSITTING_DONE=0|handled|pass|#297 before #322: also delivered (the extra trailing POST costs a wake, not an item)
W30|wake|-DN=2 -DMAXFAIL=1 -DATOMIC_EMIT=1|handled|violated|FINDING: a failed wake for unread mail alone is never retried (retry reads only the push queue)
W31|wake|-DN=2 -DMAXFAIL=1 -DATOMIC_EMIT=1 -DRETRY_UNREAD=1|handled|pass|proposed: retry while unread mail remains: delivered
M22|wake|-DN=2 -DMAXFAIL=2 -DATOMIC_EMIT=1 -DRETRY827=0|live|violated|pre-#300 _fire: both POSTs fail, no later try
M23|wake|-DN=2 -DMAXFAIL=0 -DMUT_NO_RERING|handled|violated|mutation of #297: a letter left unread after its push row drained never rings again
V01|wake|-DLIVE=1 -DN=1 -DWK=1 -DTW=1|ltl:no_empty_wake|violated|F1 before #416 (main 8bae076): a tw exit hop of its own finite connect, nothing pending, rings a webhook wake (post_desk exempted every watch_id frame)
V02|wake|-DLIVE=1 -DN=1 -DWK=1 -DTW=1 -DTW_GUARD=1|ltl:no_empty_wake|pass|F1, #416 (card 1141): a tw exit or crash goes through the empty skip; no wake with nothing waiting
V03|wake|-DLIVE=1 -DN=2 -DWK=1|ltl:no_empty_wake|pass|F1, no tw: a connect exit (Hub.discard, ring_waiting) never rings with nothing pending, two items
V04|wake|-DLIVE=1 -DN=1 -DWK=1 -DMUT_NO_EMPTY_SKIP|ltl:no_empty_wake|violated|mutation: no empty skip in post_desk and ring_waiting (keeps V02 and V03 from being vacuous)
V05|wake|-DLIVE=1 -DN=1 -DWK=1 -DTRACK=1|ltl:wake_counted|violated|F1 count, MODELLED (not measured): note_rpc marks the live tracker acted for any session of the desk and mark_lease overwrites an unstamped tracker, so a wake is miscounted (main and #416)
V06|wake|-DLIVE=1 -DN=1 -DWK=1 -DTRACK=1 -DWASTE_FIX=1|ltl:wake_counted|pass|proposed (card 1140 a, b): stamp a lapsed lease, only the run holding the token marks it acted; one item
V07|wake|-DLIVE=1 -DN=1 -DWK=2 -DZOMBIE=1|ltl:no_self_busy|violated|F2 FINDING: the own exited connect of the desk still sits until the office sees the close; a same-desk reconnect after the 1 s + 2 s settle is refused busy
V08|wake|-DLIVE=1 -DN=1 -DWK=2 -DZOMBIE=1 -DSETTLE_OWN=1|ltl:no_self_busy|pass|proposed: a refused connect keeps retrying while the holder is its own exited connect
V09|wake|-DLIVE=1 -DN=1 -DWK=1 -DZOMBIE=1|ltl:no_busy_ring|pass|F2: a busy refusal never rings a wake with nothing waiting (the wake-done of a refused run rings only for held work)
V10|wake|-DLIVE=1 -DN=1 -DWK=1 -DZOMBIE=1 -DMUT_NO_EMPTY_SKIP -DMUT_TRAIL_ANY|ltl:no_busy_ring|violated|mutation: no empty skip and a trailing POST with nothing waiting (keeps V09 from being vacuous)
V11|wake|-DLIVE=1 -DN=1 -DWK=1 -DZOMBIE=1|handled|pass|F2: with a seat-free delay, every item is still delivered and opened when a frame sent into the dead socket fails
V12|wake|-DLIVE=1 -DN=1 -DWK=1 -DZOMBIE=1 -DZOMBIE_SEND_OK=1|handled|violated|F2, UNCLEAR in the code: if send_text into the not-yet-closed socket returns, the row is marked sent, nothing rings, and the item waits for the next connect
V13|wake|-DLIVE=1 -DN=1 -DWK=1 -DTW=1 -DSELFG=1|ltl:no_self_wake|violated|F7 before #416: the own tw exit hop of the run starts a wake with no outside work
V14|wake|-DLIVE=1 -DN=1 -DWK=1 -DTW=1 -DTW_GUARD=1 -DSELFG=1|ltl:no_self_wake|violated|F7 FINDING on #416: pending() counts rows already sent live, so a tw exit after a live item rings a wake for work the desk has
V15|wake|-DLIVE=1 -DN=2 -DWK=1 -DSELFG=1|ltl:no_self_wake|violated|F7 FINDING, no tw: the wake-done trailing POST (_send_trailing, pending()) rings for a row sent live
V16|wake|-DLIVE=1 -DN=2 -DWK=1 -DPENDING_OWED=1 -DSKIP_TAKE_ATOMIC=1 -DSELFG=1|ltl:no_self_wake|pass|proposed: count only rows not sent live, and re-check empty under the gate lock: no self wake, two items
V17|wake|-DLIVE=1 -DN=1 -DWK=1 -DTW=1 -DTW_GUARD=1 -DPENDING_OWED=1 -DSKIP_TAKE_ATOMIC=1 -DSELFG=1|ltl:no_self_wake|pass|same with tw exit hops on #416
V18|wake|-DLIVE=1 -DN=1 -DWK=1 -DTW=1 -DSELFG=1|ltl:no_self_loop|violated|F7 before #416: a run a self wake started rings another self wake (the loop)
V19|wake|-DLIVE=1 -DN=1 -DWK=1 -DTW=1 -DTW_GUARD=1 -DSELFG=1|ltl:no_self_loop|pass|F7, #416: no self wake chain beyond one per lease (V18 is its old-shape mutant)
V20|wake|-DLIVE=1 -DN=1 -DWK=1 -DTW=1 -DTW_GUARD=1 -DPENDING_OWED=1 -DSKIP_TAKE_ATOMIC=1|handled|pass|the proposed fixes lose nothing: every item delivered and opened
Q01|wake|-DROOM=1|ltl:no_copy_ring|pass|card 1464 B: a room letter copied to a desk never rings it (mail_to.asked 0, reason room)
Q02|wake|-DROOM=1|ltl:one_ring|pass|card 1464 B/E: the named desk is woken once for the letter, also when it was mid-run (held, then one follow-up)
Q03|wake|-DROOM=1|liveltl:named_woken|pass|card 1464 B/E: the named desk is always woken, mid-run or idle
Q04|wake|-DROOM=1|ltl:opener_once|pass|card 1224: a lapsed turn rings the opener once
M38|wake|-DROOM=1 -DMUT_COPY_RINGS|ltl:no_copy_ring|violated|mutation of card 1464 B: a copy POSTs as if named (keeps Q01 from being vacuous)
M39|wake|-DROOM=1 -DMUT_UNREAD_COPY|ltl:no_copy_ring|violated|mutation of card 1464 B: ring-on-leave counts an unread copy (keeps Q01 from being vacuous)
M40|wake|-DROOM=1 -DMUT_TRAIL_TWICE|ltl:one_ring|violated|mutation of card 1464 E: wake-done sends two follow-ups (keeps Q02 from being vacuous)
M41|wake|-DROOM=1 -DMUT_DROP_HELD|liveltl:named_woken|violated|mutation of card 1464 E: wake-done drops the held letter, zero follow-ups (keeps Q03 from being vacuous)
M42|wake|-DROOM=1 -DMUT_EXPIRE_TWICE|ltl:opener_once|violated|mutation of card 1224: a second sweep rings the opener again (keeps Q04 from being vacuous)
H01|holds|-DDESKS=2 -DPOLICY=0|mutex|pass|mutual exclusion, 2 desks
H02|holds|-DDESKS=3 -DPOLICY=1|mutex|pass|mutual exclusion, 3 desks
H03|holds|-DDESKS=3 -DPOLICY=0 -DROUNDS=1|safety|pass|the mill never blocks: no invalid end state
H04|holds|-DDESKS=2 -DPOLICY=0|np|violated|FINDING: keep-and-retry in a cycle: desks spin forever (deadlock as a busy loop)
H05|holds|-DDESKS=3 -DPOLICY=0|np|violated|same, 3 desks in a cycle
H06|holds|-DDESKS=2 -DPOLICY=1|np|violated|FINDING: drop-all-and-retry can livelock
H07|holds|-DDESKS=2 -DPOLICY=2|np|pass|one global lock order: no deadlock or livelock
H08|holds|-DDESKS=3 -DPOLICY=2|np|pass|same, 3 desks
H09|holds|-DDESKS=2 -DPOLICY=2|starve|violated|FINDING: no queue: a desk can lose every race (starvation)
H10|holds|-DDESKS=2 -DPOLICY=2 -DROUNDS=1|starve|pass|finite work: every desk gets its locks
H11|holds|-DDESKS=2 -DPOLICY=2 -DDIE=1|np|violated|FINDING: no TTL: a dead desk nobody resets keeps its holds forever
H12|holds|-DDESKS=2 -DPOLICY=2 -DDIE=1 -DRESET=1|np|pass|card 842: reset or retire of a dead desk frees its holds; the others progress
H13|holds|-DDESKS=2 -DPOLICY=2 -DDIE=1 -DRESET=1|mutex|pass|card 842: the release keeps mutual exclusion
H14|holds|-DDESKS=2 -DPOLICY=2 -DADMIN_DROP=1|mutex|violated|card 941: Admin force-drop of a live hold breaks mutex by design
H15|holds|-DDESKS=2 -DPOLICY=2 -DDIE=1 -DADMIN_DROP=1 -DADMIN_DROP_DEAD=1|mutex|pass|card 941: Admin force-drop of a dead hold keeps mutex
M05|holds|-DDESKS=2 -DPOLICY=2 -DDIE=1 -DRESET=1 -DMUT_RESET_KEEPS|np|violated|mutation of card 842: reset that keeps the holds leaves the others stuck
M03|holds|-DDESKS=2 -DPOLICY=0 -DMUT_HOLD_NOLOCK|mutex|violated|mutation: no FOR UPDATE breaks mutual exclusion
V21|holds|-DREAD_DROP=1|ltl:sync_fresh|pass|F3: a sync whose hold read starts after the drop commit never shows the hold (each read commits, so a fresh snapshot)
V22|holds|-DREAD_DROP=1 -DMUT_SNAPSHOT_CARRY|ltl:sync_fresh|violated|mutation: the hold read reuses the first snapshot of the frame (REPEATABLE READ, no commit between reads)
V23|holds|-DREAD_DROP=1|ltl:sync_after_reply|violated|F3 REACHABLE: a connect sync in a second shell, read before the drop commits, prints after the drop reply and shows the dropped hold
V24|holds|-DREAD_DROP=1 -DSAME_SHELL=1|ltl:sync_after_reply|pass|F3: in one shell (connect after the drop reply) the sync never shows the dropped hold
K01|holds|-DRUNS=1 -DOWNER=0|ltl:one_owner|violated|card 1267 COUNTEREXAMPLE (today): two runs of one desk both own the hold (the second take is refreshed, same id)
K02|holds|-DRUNS=1 -DOWNER=0|ltl:keep|violated|card 1267 today: a losing run of the same desk drops the hold the other run still uses (drop checks the desk only)
K03|holds|-DRUNS=1 -DOWNER=0 -DDIE=1|liveltl:dead_frees|violated|card 1267 today: no TTL, a dead run keeps its hold forever (as H11)
K04|holds|-DRUNS=1 -DOWNER=0|ltl:refusals_logged|violated|modelled design before card 1267: the refusal transition is written after the hold commit and soft-fails (fixed by card 1271)
K05|holds|-DRUNS=1 -DOWNER=1|ltl:one_owner|pass|run-token design (letter 6649): at most one live run believes it owns the hold (same desk or not)
K06|holds|-DRUNS=1 -DOWNER=1|ltl:keep|pass|run-token design (letter 6649): a slow live run never loses a hold it keeps renewing (one-shot borrows between commands)
K07|holds|-DRUNS=1 -DOWNER=1 -DDIE=1|liveltl:dead_frees|pass|run-token design (letter 6649): the hold of a dead run frees after the TTL
K08|holds|-DRUNS=1 -DOWNER=1|ltl:refusals_logged|pass|run-token design (letter 6649): every refused take is logged in the same transaction
K09|holds|-DRUNS=1 -DOWNER=1 -DDIE=1|ltl:one_owner|pass|run-token design (letter 6649): single owner also with dead runs and TTL expiry
K10|holds|-DRUNS=1 -DOWNER=1 -DDIE=1|ltl:keep|pass|run-token design (letter 6649): TTL expiry never takes a hold from a live run
K11|holds|-DRUNS=1 -DOWNER=1 -DDIE=1|safety|pass|run-token design (letter 6649): no invalid end state (take never waits)
K12|holds|-DRUNS=1 -DOWNER=1|ltl:no_same_refusal|violated|run-token design, reachable: a same-desk refusal (two runs of one desk) is logged as same-desk
K13|holds|-DRUNS=1 -DOWNER=1|ltl:no_cross_refusal|violated|run-token design, reachable: a cross-desk refusal is logged as cross-desk
K14|holds|-DRUNS=1 -DOWNER=1 -DADMIN=1|ltl:keep|violated|run-token design, by design (trust matrix): an Admin force-drop takes the hold of a live run; the run learns only from refreshed:false on its next take
M25|holds|-DRUNS=1 -DOWNER=1 -DMUT_SPLIT_TAKE|ltl:one_owner|violated|mutation of the run-token design: read-then-write take (not atomic) gives two owners (keeps K05 from being vacuous)
M26|holds|-DRUNS=1 -DOWNER=1 -DMUT_TAKE_DESK|ltl:one_owner|violated|mutation of the run-token design: the take checks the desk, not the run (the rule today)
M27|holds|-DRUNS=1 -DOWNER=1 -DMUT_DROP_DESK|ltl:one_owner|violated|mutation of the run-token design: the drop checks the desk, not the run; a losing run frees the hold of the winner
M28|holds|-DRUNS=1 -DOWNER=1 -DMUT_RENEW_BY_COMMAND_ONLY|ltl:keep|violated|mutation of the run-token design: only an explicit take renews; a slow live run loses its hold to the TTL (keeps K06 from being vacuous)
M29|holds|-DRUNS=1 -DOWNER=1 -DMUT_OWNER_IS_BORROW|ltl:keep|violated|mutation of the run-token design: the owner is the one-shot borrow; the hold ends with the borrow
M30|holds|-DRUNS=1 -DOWNER=1 -DDIE=1 -DMUT_NO_TTL|liveltl:dead_frees|violated|mutation of the run-token design: no expiry (keeps K07 from being vacuous)
M31|holds|-DRUNS=1 -DOWNER=1 -DMUT_LOG_AFTER|ltl:refusals_logged|violated|mutation of the run-token design: the refusal log is written after the commit and may fail (keeps K08 from being vacuous)
K15|holds|-DRUNS=1 -DOWNER=2|ltl:one_owner|pass|card 1267 key design: at most one live run believes it owns the hold (a held take is refused, same desk included)
K16|holds|-DRUNS=1 -DOWNER=2|ltl:keep|pass|card 1267 key design: a live run (slow or not) never loses a hold it holds the key for; a losing run cannot drop it on its way out
K17|holds|-DRUNS=1 -DOWNER=2|ltl:refusals_logged|pass|card 1267 key design: every refused take is recorded in the same transaction
K18|holds|-DRUNS=1 -DOWNER=2|ltl:no_same_refusal|violated|card 1267 key design, reachable: a same-desk collision is now a refusal, recorded as same-desk
K19|holds|-DRUNS=1 -DOWNER=2|ltl:no_cross_refusal|violated|card 1267 key design, reachable: a cross-desk refusal is recorded as cross-desk
K20|holds|-DRUNS=1 -DOWNER=2 -DDIE=1|ltl:one_owner|pass|card 1267 key design: single owner also when runs die holding the key
K21|holds|-DRUNS=1 -DOWNER=2 -DDIE=1|safety|pass|card 1267 key design: no invalid end state (a take never waits)
K22|holds|-DRUNS=1 -DOWNER=2 -DDIE=1|liveltl:dead_frees|violated|card 1267 key design, by design: no expiry; a hold whose key died with its run stays held until an override
K23|holds|-DRUNS=1 -DOWNER=2 -DDIE=1 -DSTALE=1|liveltl:dead_frees|violated|FINDING (key design): the stale rule is per desk (seat_connected), so a dead run keeps its hold while another run of the same desk lives
K24|holds|-DRUNS=1 -DOWNER=2 -DKEYLESS_OWN=1|ltl:keep|violated|A6 counterfactual: if a keyless drop by the own desk freed the hold, the losing run would free the hold of the winner again (as K02); #490 makes it the override (KEYLESS_OWN 0, K16)
K25|holds|-DRUNS=1 -DOWNER=2 -DHANDOFF=1|ltl:keep|violated|key design: a receiver that relies on a key copied by letter, without mill hold X --key K first, loses the hold to the cleanup drop of the sender (the docs must say: take with --key first)
K26|holds|-DRUNS=1 -DOWNER=2 -DHANDOFF=1 -DREKEY=2|ltl:keep|violated|key design: a receiver that relies on the copy at once and re-keys later still leaves the window open
K27|holds|-DRUNS=1 -DOWNER=2 -DHANDOFF=1 -DREKEY=1|ltl:keep|pass|PR #490 hand-off: the receiver relies on the hold once mill hold X --key K answered handoff (K spent, new kh, holder moved, one transaction); the copy of the sender frees nothing
K28|holds|-DRUNS=1 -DOWNER=2 -DHANDOFF=1 -DREKEY=1|ltl:one_owner|pass|PR #490 hand-off: still one owner
K29|holds|-DRUNS=1 -DOWNER=2 -DADMIN=1|ltl:keep|violated|key design, by design (trust matrix): an Admin keyless drop takes the hold of a live run; its key is then spent
K30|holds|-DRUNS=1 -DOWNER=2|ltl:drop_refusals_logged|violated|modelled before card 1271: a refused keyless drop was recorded after the decision and soft-failed, so a refused drop could go unrecorded
K31|holds|-DRUNS=1 -DOWNER=2 -DDROP_LOG_TX=1|ltl:drop_refusals_logged|pass|fix for K30, the code now (card 1271): the keyless refusal row is written in the drop transaction, as #490 does for keyed drops and takes
M32|holds|-DRUNS=1 -DOWNER=2 -DMUT_SPLIT_TAKE|ltl:one_owner|violated|mutation of the key design: read-then-write take gives two owners (keeps K15 from being vacuous)
M33|holds|-DRUNS=1 -DOWNER=2 -DMUT_SAME_DESK_REFRESH|ltl:one_owner|violated|mutation of the key design: a same-desk take refreshes, as today (keeps K15 from being vacuous)
M34|holds|-DRUNS=1 -DOWNER=2 -DMUT_DROP_DESK|ltl:keep|violated|mutation of the key design: the drop checks the desk, not the key (keeps K16 from being vacuous)
M35|holds|-DRUNS=1 -DOWNER=2 -DHANDOFF=1 -DREKEY=1 -DMUT_KEY_STATIC|ltl:keep|violated|mutation of the key design: one key per resource, not per take; an old copy still frees the hold (keeps K27 from being vacuous)
M36|holds|-DRUNS=1 -DOWNER=2 -DMUT_LOG_AFTER|ltl:refusals_logged|violated|mutation of the key design: the refusal row is written after the commit and may fail (keeps K17 from being vacuous)
M37|holds|-DRUNS=1 -DOWNER=2 -DHANDOFF=1 -DREKEY=1 -DMUT_HANDOFF_SAME_KEY|ltl:keep|violated|mutation of #490: the hand-off moves the holder but writes no new kh; the copy of the sender still frees the hold (keeps K27 from being vacuous)
T01|todo|-DCHECK_EDGES|inv|pass|0.8.0 todo at 8a80dc1: every committed move is an edge (guards under the card lock; T8 from open with a volunteer)
T02|todo|-DCHECK_EDGES -DUNPARK_GUARD=0|inv|violated|mutation (pre-F186): unpark has no status guard; a claimed, shipped or done card goes open
T03|todo|-DCHECK_EDGES -DASSIGN_LOCKED=0|inv|violated|mutation (pre-F186): assign checks an unlocked read, then writes blind
T04|todo|-DCHECK_EDGES -DDELETED_GUARD=0|inv|violated|mutation (pre-F186): no deleted check under the card lock
T05|todo||ltl:act_last|pass|invariant 4: activity.act is the act of the last committed step
T06|todo|-DMIGRATED=1|inv|pass|migration seed carries the volunteer in peer_id (invariants 3, 5, 6)
T07|todo|-DMIGRATED=1 -DSEED_VOL=0|inv|violated|mutation: a seed row for a shipped or done card without its volunteer
R01|todo||ltl:reach_card|violated|REACHABLE (goal 1): filed -> claimed -> shipped -> done
M08|todo|-DMUT_WAS_NOLOCK|inv|violated|mutation: the card write reads the old status before the lock (invariant 5)
M09|todo|-DMUT_STATUS_ONLY|inv|violated|mutation (#214 draft filter): no move row for a volunteer change (invariant 3)
M10|todo|-DMUT_ACT_LATE|ltl:act_last|violated|mutation: the activity act lands after the card lock is released (invariant 4)
D01|doing||inv|pass|0.8.0 doing, holds, reset, retire at 8a80dc1: invariants 1, 2, 3, 10-13, 15 at commit (desk 0: 2 shells x 2 commands)
D02|doing|-DSHELLS0=1 -DK=3|inv|pass|same, desk 0: 1 shell x 3 commands
D03|doing|-DSHELLS0=1 -DK=3 -DHOLD_SEAT_FIRST=0|safety|violated|mutation (pre-F183): take or drop (hold, then seat) vs reset or retire (seat, then holds) deadlock
D04|doing|-DSHELLS0=1 -DK=3|safety|pass|hold paths lock the seat first: no deadlock
D05|doing|-DCHECK_FIN -DFINISH_SPLIT=1|inv|violated|mutation (pre-F186): the finish is a second transaction; it can end a focus written after the move
D06|doing|-DCHECK_FIN|inv|pass|no finish row: the move ends only the focus current at its move (invariant 12)
D07|doing|-DSHELLS0=1 -DK=3 -DLIVE_CHECK=0|ltl:retire_clean|violated|mutation (pre-F186): a request authenticated before the retire takes a hold or sets a focus after it
D08|doing|-DSHELLS0=1 -DK=3|ltl:retire_clean|pass|a live token re-checked under the seat lock (any live token, as coded: LIVE_GEN=0), seat first: a retired desk stays clean
R02|doing|-DSHELLS0=1 -DK=3 -DREACH|ltl:reach_hold|violated|REACHABLE (goal 2): a hold passes desk 0 -> free -> desk 1
R03|doing|-DSHELLS0=1 -DK=3 -DREACH|ltl:reach_focus|violated|REACHABLE (goal 3): desk 0 idle -> active -> waiting -> idle
M11|doing|-DSHELLS0=1 -DK=3 -DMUT_NO_SEATLOCK|inv|violated|mutation: a focus write without the seat lock points seat.doing_id at an older row (invariants 1, 11)
M12|doing|-DSHELLS0=1 -DK=3 -DMUT_MOVE_FOCUS|inv|violated|mutation: a move row moves the focus (invariant 2)
M13|doing|-DSHELLS0=1 -DK=3 -DFINISH_SPLIT=1 -DMUT_FINISH_NEWEST|inv|violated|mutation (0.7.19 test): finish reads the newest row, the move row: a drop never finishes (invariant 12)
M14|doing|-DSHELLS0=1 -DK=3 -DMUT_END_ANY_EMPTY|inv|violated|mutation (0.7.19 mill_doing_end): an empty move row on the item reads as finished
M15|doing|-DSHELLS0=1 -DK=3 -DMUT_HEARTBEAT_BUMP|inv|violated|mutation (pre-0.8.0): a heartbeat writes an anchor row and bumps activity (invariant 13)
M16|doing|-DSHELLS0=1 -DK=3 -DMUT_RETIRE_KEEPS|inv|violated|mutation: retire frees no hold (invariant 15)
E01|mail||safety|pass|0.8.0 mail at 8a80dc1: first open kept, opening leaves activity alone, one receipt per row (invariants 7, 8)
E02|mail|-DFIRST_OPEN=0|safety|violated|mutation (0.7.19): a second open re-stamps opened (invariant 7)
E03|mail|-DOPEN_LOCKED=0 -DFIRST_OPEN=0 -DSKIP_INV7|safety|violated|mutation (pre-F186): two concurrent opens both read v_prev NULL and push two receipts
E04|mail|-DQUIET_OPEN=0|safety|violated|mutation (0.7.19): an open bumps the activity of the letter (invariant 8)
M17|mail|-DOPEN_LOCKED=0 -DMUT_RC_MATCHED|safety|violated|mutation: unlocked v_prev + matched-row ROW_COUNT allows two receipts even with IFNULL
S01|score||safety|pass|0.8.0 score S1-S6, Wall writer included: act is the last step, retired iff the last step was S5, no doing rows
M18|score|-DMUT_REVIVE_KEEPS|safety|violated|mutation: S6 leaves activity.deleted set
N01|name||safety|pass|self check under the seat lock: only Admin or the desk with its current token retires it (invariant 14)
N02|name|-DSELF_LOCK=0|safety|violated|mutation (pre-F186): the self check is a plain read; a reset in between, and a revoked token still retires the desk
N03|name||ltl:retired_no_token|violated|FINDING (open at 8a80dc1): join locks the name row, but its re-check is a plain read; under REPEATABLE READ (the MySQL default) it reads the snapshot from before the lock, and a retire in between leaves a retired desk with a token
N04|name|-DRC=1|ltl:retired_no_token|pass|same join under READ COMMITTED (as tables.sql states): the re-check after the lock sees the retire; a retired desk holds no token
N05|name|-DJOIN_NAME_LOCK=0 -DRC=1|ltl:retired_no_token|violated|mutation (pre-F186): no name-row lock, only the plain read in MILL_NAME_PUT: a retired desk keeps a token at any isolation
M19|name|-DMUT_SELF_ANY|safety|violated|mutation: the self check forgets target = caller (invariant 14)
M20|name|-DMUT_RECLAIM_ANY|safety|violated|mutation: reclaim forgets the Admin check
A01|activity_history||safety|pass|card 1125 MVP: P1 one-SELECT read, P2 rights, P3 no lost update, P4 history = log, P7 receipts; replace, in-lock claim line, bare claim
A02|activity_history|-DAPPEND=0|safety|pass|replace-only (card 1125, 8:19 AM PST: no note append): same properties
A03|activity_history|-DCLOSE=1|safety|pass|retire: replace refused afterwards, body frozen (P5)
A04|activity_history|-DFAIL=1|safety|pass|forced error after the history insert rolls back both (done_when 5)
A05|activity_history|-DCHECK_P6|safety|pass|P6: a replace built on the current text is never refused stale (strict clock)
A06|activity_history|-DCLOCK=1|safety|pass|MILL_NOW() may repeat or step back: UNIQUE (type, activity_id, old_updated) still stops every lost update
A07|activity_history|-DCLOCK=1 -DUNIQUE=0|safety|violated|FINDING: body_updated alone is not a version when the clock repeats; the UNIQUE key is load-bearing
A08|activity_history|-DCLOCK=1 -DCHECK_P6|safety|violated|FINDING (minor): a repeated stamp makes UNIQUE refuse a replace built on the current text
A09|activity_history|-DCLOSE=1 -DFAIL=1 -DMAXTRY=3|safety|pass|larger: retire, forced errors, three tries per editor
X01|activity_history|-DMUT_APPEND_RMW|safety|violated|mutation: the claim/note line is appended to an earlier unlocked read (P3)
X02|activity_history|-DMUT_CLAIM_RMW|safety|violated|mutation: a claim rewrites the body from its earlier read, as today (P3)
X03|activity_history|-DMUT_NOCAS|safety|violated|mutation: replace ignores body_updated, last writer wins (P3)
X04|activity_history|-DMUT_CAS_SPLIT|safety|violated|mutation: replace compares body_updated before the item lock (P3)
X05|activity_history|-DMUT_READ_SPLIT|safety|violated|mutation: a read takes body and body_updated from two selects (P1)
X06|activity_history|-DMUT_HIST_SPLIT -DFAIL=1|safety|violated|mutation: the history row commits in its own transaction (P4)
X07|activity_history|-DMUT_OPEN_CLEAR|safety|violated|mutation: a body write clears mail_to.opened, a second receipt (P7)
X08|activity_history|-DMUT_FRESH_READ|safety|violated|mutation: replace-body re-reads body_updated in the call, not the last read (P3)
X09|activity_history|-DMUT_NULL_NE|safety|violated|mutation: compare cur <> base; NULL never reads as stale (P3)
X10|activity_history|-DMUT_NULL_EQ -DCHECK_P6|safety|violated|mutation: compare cur = base; a never-edited item is always stale (P6)
X11|activity_history|-DMUT_ANY_RIGHTS|safety|violated|mutation: no rights check (P2)
X12|activity_history|-DCLOSE=1 -DMUT_EDIT_RETIRED|safety|violated|mutation: replace on a retired item applies (P5)
X13|activity_history|-DMUT_APPEND_NOBUMP -DUNIQUE=0|safety|violated|mutation: the append leaves body_updated as it was, a replace from before it passes (P3)
X14|activity_history|-DMUT_APPEND_NOBUMP|safety|violated|same with the UNIQUE key: on a never-edited item old_updated is NULL and NULLs never collide, so the append is still lost (P3)
X15|activity_history|-DMUT_NOREAD_NULL|safety|violated|mutation: no last read is sent as NULL; on a never-edited item a desk replaces text it never read (P3)
S89|sweep||ltl:reach_sweep|violated|reachability: the sweep does unclaim a stale card and free an idle offline hold, so the checks above are not vacuous
S90|sweep||ltl:hold_online_kept|violated|FINDING 0.9.8 (card 1616): the holder reconnects after the second sweep seat_connected check and before mill_hold_release_other, which does not check the seat: a hold whose holder is connected is freed
S91|sweep||ltl:hold_idle_only|violated|FINDING 0.9.8: mill_hold_release_other checks the holder name, not the idle age or the grant: the first sweep frees the hold, the same desk takes it again, the second sweep frees the fresh hold
S92|sweep||ltl:hold_same_grant|violated|FINDING 0.9.8: same trail as S91: the sweep frees a grant made after its scan, because the same desk holds it again
S93|sweep||ltl:hold_expect_holder|pass|mill_hold_release_other refuses when the holder is not the expected holder (holder changed): the sweep never frees a hold of another desk
S94|sweep||ltl:claim_active_kept|violated|FINDING 0.9.8: cmd_unclaim checks status and volunteer, not todo.updated or recent tw_start: a card updated after the scan is still unclaimed
S95|sweep||ltl:claim_same_claim|violated|FINDING 0.9.8: after the scan the card is taken over and taken over back by the scanned volunteer: cmd_unclaim unclaims the newer claim
S96|sweep||ltl:claim_expect_vol|pass|cmd_unclaim refuses a card claimed by another desk (card:who_may_unclaim): the sweep never unclaims a claim of another desk
S97|sweep|-DDRY=1|ltl:dry_no_change|pass|--dry-run returns after the two scans: no card and no hold changes
S98|sweep||ltl:card_consistent_p|pass|after the sweep the card is open with no volunteer, or unchanged: never claimed with no volunteer or open with one
S99|sweep||ltl:hold_one_owner|pass|the sweep frees a hold or leaves it: a hold never has two holders
M90|sweep|-DMUT_SCAN_CONNECTED|ltl:hold_online_kept|violated|mutation: the hold scan keeps holds whose holder is connected (keeps the offline filter of the scan visible)
M91|sweep|-DMUT_HOLD_NO_EXPECT|ltl:hold_expect_holder|violated|mutation: release_other frees the hold whoever holds it now (keeps S93 from being vacuous)
M92|sweep|-DMUT_CLAIM_ANY_VOL|ltl:claim_expect_vol|violated|mutation: cmd_unclaim skips who-may-unclaim (keeps S96 from being vacuous)
M93|sweep|-DDRY=1 -DMUT_DRY_WRITES|ltl:dry_no_change|violated|mutation: dry_run does not return before the writes (keeps S97 from being vacuous)
'


fail=0; n=0; t0=$(date +%s)
printf '%-4s %-9s %-9s %-6s %12s %7s %6s  %s\n' id expect got mode states depth secs what
while IFS='|' read -r id model defs mode expect what; do
  [ -z "$id" ] && continue
  [ -n "$ONLY" ] && [ "$ONLY" != "$id" ] && continue
  n=$((n+1)); d="$OUT/$id"; rm -rf "$d"; mkdir -p "$d"; cp "$HERE/$model.pml" "$d/"
  ( cd "$d"
    # shellcheck disable=SC2086
    spin $defs -a "$model.pml" > spin.txt 2>&1 || exit 3
    case "$mode" in
      safety) flags="-DNOCLAIM -DSAFETY"; run="-m$DEPTH";;
      no_loss|mutex|no_stale_done) flags="-DSAFETY"; run="-m$DEPTH -N $mode";;
      live) flags="-DNFAIR=3"; run="-a -f -m$DEPTH -N all_delivered";;
      handled) flags="-DNFAIR=3"; run="-a -f -m$DEPTH -N all_handled";;
      starve) flags="-DNFAIR=3"; run="-a -f -m$DEPTH -N no_starve0";;
      np) flags="-DNP -DNOCLAIM -DNFAIR=3"; run="-l -f -m$DEPTH";;
      inv) flags="-DNOCLAIM -DSAFETY"; run="-m$DEPTH -E";;       # assertions only (a lock cycle is D03's)
      ltl:*) flags="-DSAFETY"; run="-m$DEPTH -N ${mode#ltl:}";;  # a safety claim named after ltl:
      liveltl:*) flags="-DNFAIR=3"; run="-a -f -m$DEPTH -N ${mode#liveltl:}";;  # a liveness claim, weak fairness
    esac
    # The 0.8.0 models store states compressed (their vectors are larger).
    case "$model" in holds) ;; *) flags="$flags -DCOLLAPSE";; esac
    # shellcheck disable=SC2086
    "$CC" -O2 $flags -o pan pan.c > cc.txt 2>&1 || exit 4
    s=$(date +%s.%N)
    # shellcheck disable=SC2086
    ./pan $run > pan.txt 2>&1
    awk -v a="$(date +%s.%N)" -v b="$s" 'BEGIN{printf "%.2f", a-b}' > secs.txt
    if grep -q "errors: [1-9]" pan.txt; then
      # shellcheck disable=SC2086
      spin $defs -t -p -g "$model.pml" > trail.txt 2>&1 || true
    fi ) ; rc=$?
  if [ $rc -ne 0 ]; then echo "$id: spin or cc failed (rc $rc), see $d"; fail=1; continue; fi
  if grep -qE "max search depth too small|out of memory|BITSTATE" "$d/pan.txt"; then
    echo "$id: search not exhaustive, see $d/pan.txt"; fail=1; fi
  # pan killed (e.g. by the OOM killer) prints no result line: a tool failure, not a violation.
  if ! grep -q "errors: [0-9]" "$d/pan.txt"; then
    echo "$id: pan gave no result (killed?), see $d/pan.txt"; fail=1; continue; fi
  if grep -q "errors: 0" "$d/pan.txt"; then got=pass; else got=violated; fi
  states=$(grep -m1 "states, stored" "$d/pan.txt" | awk '{print $1}')
  depth=$(grep -m1 "depth reached" "$d/pan.txt" | sed 's/.*depth reached \([0-9]*\).*/\1/')
  secs=$(printf '%.2f' "$(cat "$d/secs.txt")")
  mark=""
  if [ "$got" != "$expect" ]; then mark=" <-- differs from expectation"; fail=1; fi
  if [ "$STRICT" = 1 ] && [ "$got" = violated ]; then fail=1; fi
  printf '%-4s %-9s %-9s %-6s %12s %7s %6s  %s%s\n' "$id" "$expect" "$got" "$mode" "$states" "$depth" "$secs" "$what" "$mark"
  if [ -n "$ONLY" ] && [ -f "$d/trail.txt" ]; then echo "--- trail ($d/trail.txt)"; grep -E "^ *[0-9]+:|CYCLE" "$d/trail.txt" | grep -v "proc  0 " ; fi
done <<< "$CHECKS"
echo "checks: $n, seconds: $(( $(date +%s) - t0 )), output: $OUT"
[ "$n" -gt 0 ] || { echo "run.sh: no check named $ONLY"; exit 2; }
exit $fail
