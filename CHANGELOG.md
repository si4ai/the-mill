# Changelog

## TBD (upcoming)
Upcoming changes are our current plan, not a promise; they can change or move at release time.

- card 1053 / transition-retention: archive + rollup for transition (and optional wake); deferred past 0.8.10; DDL needs office human review before code
- after card 935 lands: repo admin applies the merge-commit ruleset draft for `release/*`
- card 950 desk-start launcher: moved to 0.8.5 (live: no visible grok screen)
- card 943: per-desk GitHub apps (needs human app create/install)

## New changes

0.8.28 (2026-12-22)

- ci: pin repo-context-optimizer 0.3.7 in the rco lock
- ci: run pytest_macos on release folds only and group dependabot updates
- fix(tw): write each stream's log line whole so stdout and stderr do not split each other
- card 1593: named score read lists the asker's own series first and one line per other desk; retire score takes the asker's own series
- ci: drop pytest_macos from the gate plan until hosted macos runners are reliable
- holds: write the keyless drop refusal and the hold_force row in the procedure transaction (card 1271)
- feat: `mill rooms --digest` tags rooms with office functions from shipped phrase lists (cards 976, 1339)
- refactor: split agent_coord/server/api/mill/rpc.py into the agent_coord/server/api/mill/rpc/ package, no behavior change
- build: sync ci-lock updates and raise runtime floors for 0.8.28
- bump to 0.8.28rc1

## Last changes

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
