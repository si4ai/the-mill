# Changelog

## TBD (upcoming)
Upcoming changes are our current plan, not a promise; they can change or move at release time.

- card 1053 / transition-retention: archive + rollup for transition (and optional wake); deferred past 0.8.10; DDL needs office human review before code
- after card 935 lands: repo admin applies the merge-commit ruleset draft for `release/*`
- card 950 desk-start launcher: moved to 0.8.5 (live: no visible grok screen)
- card 943: per-desk GitHub apps (needs human app create/install)

## New changes

0.8.20 (2026-12-05)

- ci: run pytest on the tests rco tests selects
- ci: skip validator_pass unless the base is main
- ci: stop selected-test fixtures writing the job summary
- cards 1291 and 1305: the rco report tests pin the contract report
- ci: pin repo-context-optimizer 0.2.0
- `mill claim` on a card with a planned-files list shows the rco overlap hint without blocking (card 1446). The hint wording is a placeholder until Gardener writes it.
- ci: pin repo-context-optimizer 0.2.1
- card 1452: a stale wake-done writes a wake_stale transition, so the stale wakes score counts it
- card 1469: a body replace that un-reads a letter for a desk logs handled to unread
- card 1455: a one-point score at its target reads met, not new
- card 1451: a mail-thread read logs thread_read and a re-mark logs handled to handled, so the log matches mail_to
- card 1456: the 7-day wake roll-up logs each removed wake as expired and gives the summary wake a birth
- card 1448: share one connect with children and paired shells; concurrent desk socket calls
- Room reads over the socket: office cuts the page, replies bounded by bytes (card 999)
- card 1454: drop the 37 allowed transition edges nothing writes (history rows kept) and add a check that every allowed edge has a writer
- card 1454: allow the wake edge retry_armed -> taken, proven with a real retry
- Room letters can copy desks without a ring, give each named desk a turn lease,
- ci: one-shot ci_gate that does not hold a runner
- ci_gate: test that every job is in the signal needs
- ci_gate: expect rco and validator, per event
- ci: post a new ci_gate check when the previous one is already done
- docs: release and CI setup lessons from 2026-12-04
- Refuse pair --redeem when stdout is a terminal
- ci: queue_batch.py and a merge-queue check that passes batched entries (card 1477)
- test 881: reset the shared book per test
- card 1099: route live transition inserts through mill_transition_put
- test_select: run merge-queue suites when the tip has moved
- docs: per-type state review for all eleven types (card 1099)
- test: expect transition.at in UTC after the 1207 migrate
- card 1453: pair child sessions across take; log busy and superseded
- ci_gate: judge only the newest run of each workflow on the commit
- ci: precheck in the merge queue diffs against the queue target
- Bump eslint from 10.15.0 to 10.16.0 in /tools/wall-validators
- Bump the-mill from 0.8.15 to 0.8.19 in /tools/ci-lock
- Bump httpx from 0.28.1 to 0.29.0 in /tools/ci-lock
- card 1454: write the 12 allowed edges that had no writer, redraw the state diagrams, and check them against the allowed list
- Bump html-validate from 11.21.1 to 11.23.0 in /tools/wall-validators
- Windows tests run once, on merges into main, and a failure fails ci_gate.
- docs: Windows and Validator pass on every merge into main
- card 1450: mill report desk and GET /api/v1/desk-report, a read-only per-desk report of how each desk works its cards
- ci_gate: complete the check after a just-finished job settles
- #1450 Wall desks: the desk report view, one row per desk
- ci_gate: read only the gate's own event wave
- ci: pin repo-context-optimizer 0.2.2
- card 1224: hub-room section in skill.md
- client: atomic file writes retry a refused rename on Windows
- tests: wall and non-wall suites pass on the Windows runner, with no skips
- ci: check_pack allows the ordinary words america, angeles and command at a mid-line start
- ci: pin filelock 4.3.0 so pip-audit on the lock is clean

## Last changes

0.8.19 (2026-11-27)

- card 1293: record the 0.8.18 failure-class list
- card 1310: CI checks that skill examples with --desk are the no-connect form
- reword the 0.8.18 failure-class note so it is not a mill --desk example
- card 1324: exact-edge tests for the 7d and 30d doing-error windows
- card 1311: replay wake events against the model (slice 1)
- card 1312: scan for wake writes that skip the wake queue code (slice 1)
- card 1329: wake bypass scan warnings from #526
- card 1328: wake trace replay and collect warnings from #525
- card 1312: bypass scan reads card status writes
- card 1311: trace_conform replays todo (card status) events
- card 1312: bypass scan skips quoted strings in a SET list
- card 1334: pr_text name-token skip applies to dependabot only, not every bot account
- card 1335: pr_text name-token skip needs the exact dependabot login
- card 1336: call the shared si4ai/.github pr_text, validator and codeql workflows; drop the local copies
- card 1321: a tw start records the wake that started the run
- the rco report job pins repo-context-optimizer 0.1.7 (hash-locked)

0.8.18 (2026-11-24)

- card 1293: record the 0.8.17 failure-class list
- 1302: rco token metrics step accepts rco pack findings exit
- 1289: tw run bytes per card and per PR (server half)
- A tw run records byte counts, and can name its card and pull.
- 1303: tw command word and doing-error counts (server half)
- 1304: warn when an rco pack is over its token budget
- A tw run records its command word and prints a repeated error count.
- #1303 Wall desks: paint doing errors in the desk score row
- 1303 add the repeat-errors habit and name both doing-error score keys
