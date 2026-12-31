# Changelog

## TBD (upcoming)
Upcoming changes are our current plan, not a promise; they can change or move at release time.

- card 1053 / transition-retention: archive + rollup for transition (and optional wake); deferred past 0.8.10; DDL needs office human review before code
- after card 935 lands: repo admin applies the merge-commit ruleset draft for `release/*`
- card 950 desk-start launcher: moved to 0.8.5 (live: no visible grok screen)
- card 943: per-desk GitHub apps (needs human app create/install)

## New changes

0.9.6 (2026-12-31)

- docs: slim mill-desk skill.md to 7,731 B (card 1629)
- wake: coalesce non-urgent mail into configurable batch window (card 1658)
- mail: add pointer-first payload budget hints and guidance (card 1660)
- cli: add global --format md|json (--md / --json) phase 1 rollout (card 1664)
- fix(doing): index the history, now and task lookups (cards 1676, 1677)
- fix: resolve the desk id once before wake peek and waiting (card 1675)
- release: bump version to 0.9.6rc1
- fix(doing): read the run card through the activity index (cards 1676, 1677)
- release: bump version to 0.9.6rc2
- fix: mill connected live list reads run hops by the activity index; refusals always carry text; md hold since keeps seconds and zone; mail-budget doc packaged; MILL_WAKE_COALESCE_SEC documented.
- release: bump version to 0.9.6rc3

## Last changes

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
