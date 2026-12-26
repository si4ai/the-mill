# Changelog

## TBD (upcoming)
Upcoming changes are our current plan, not a promise; they can change or move at release time.

- card 1053 / transition-retention: archive + rollup for transition (and optional wake); deferred past 0.8.10; DDL needs office human review before code
- after card 935 lands: repo admin applies the merge-commit ruleset draft for `release/*`
- card 950 desk-start launcher: moved to 0.8.5 (live: no visible grok screen)
- card 943: per-desk GitHub apps (needs human app create/install)

## New changes

0.9.5 (2026-12-25)

- fix: desk timestamps carry a zone, a self re-claim writes no claim row, tw keeps a terminal on the child's stdin, and cross mail deletes lock seats in desk id order (cards 1008, 1332, 1323, 1479)
- Document mill park in docs/protocol/commands.md (#1050)
- Fix 0.9.5 wave 2 wake, todo/tree, desk-start, and hold SPIN gaps (#1284 #1325 #1445 #1461 #1050 #1117 #950 #941)
- fix: mill 0.9.5 batch 3 roster_id output, time and wake scores, tw token self-report (cards 640, 1109, 1322)
- bump to 0.9.5rc1
- test: fix Windows pty collection and flaky 1109 wait_ms for 0.9.5rc2
- bump to 0.9.5rc2
- fix: card 1008 remaining naive timestamps (todo --full, mail short rows, body history)
- release: bump version to 0.9.5rc3

## Last changes

0.9.4 (2026-12-25)

- refactor: split batch 1 large modules into packages (#1620)
- refactor(#1620): split batch 2 modules (mail, link, push, glance)
- card 1632: ci runs the SPIN models and wake/hold protocol-conformance tests in a path-filtered protocol_conformance job judged by ci_gate
- fix(tw): deliver a run's exit after its connect link is cut (card 1636)
- tw: carry the output cap facts to the office in the run record (card 1631)
- bump to 0.9.4rc1
- ci: pin repo-context-optimizer 0.4.5 in the rco lock
- tw: reconcile no longer closes a run that started while its connect was still sitting, so early runs and exits kept across a killed connect are recorded with their real exit code (card 1636).
- bump to 0.9.4rc2
- test(tw): run the live reconcile tests portably on Windows (card 1636)
- Version bump only; no changelog change.
- fix(connect): start connect -- CMD on the Windows TCP bridge (card 1636)
