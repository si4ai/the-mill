# Changelog

## TBD (upcoming)
Upcoming changes are our current plan, not a promise; they can change or move at release time.

- card 1053 / transition-retention: archive + rollup for transition (and optional wake); deferred past 0.8.10; DDL needs office human review before code
- after card 935 lands: repo admin applies the merge-commit ruleset draft for `release/*`
- card 950 desk-start launcher: moved to 0.8.5 (live: no visible grok screen)
- card 943: per-desk GitHub apps (needs human app create/install)

## New changes

0.8.27 (2026-12-21)

- docs: add generic webhook wake pattern docs and helper
- feat: hub-steered reply routing for planned rooms (card #1224)
- refactor: split agent_coord/server/records/floor.py into records/floor package
- refactor: split agent_coord/server/wake.py into server/wake package
- feat: auto-pair fresh shells to a sitting mill connect
- refactor: split agent_coord/client/ws.py into client/ws package
- Card 1613: cap tw output to the caller at 16384 bytes
- refactor: split agent_coord/install/migrate.py into install/migrate package
- refactor: split agent_coord/server/middleware.py into server/middleware package
- Split install host.py into the agent_coord/install/host/ package
- refactor: split agent_coord/__main__.py into the agent_coord/cli/ package
- feat: collapse mill inbox rooms block into summary line (card #1612)
- chore: remove dead code, stale docs, and duplicate anchor scripts
- feat: add per-item wake re-ring damping for hints and receipts (card #1615)
- feat: auto-mark FYI letters and close no-op wakes in mill-wake-check (card #1614)
- bump to 0.8.27rc1

## Last changes

0.8.26 (2026-12-21)

- mill-desk skill: planning habit to close or retire finished, superseded, not-a-bug, or stale cards.
- build(deps): bump semver from 7.8.5 to 7.8.6 in /tools/wall-validators
- ci: pin repo-context-optimizer 0.3.3 in the rco lock
- ci: run hidden_code_report on pull_request only
- tw: mill connected works under tw, and mill status names the paired session (cards 1605 1606)
- pair: mill pair --env pairs a same-user shell on this box with no hand-passed code (card 1607)
- bump to 0.8.26rc1
