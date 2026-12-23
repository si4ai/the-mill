# Changelog

## TBD (upcoming)
Upcoming changes are our current plan, not a promise; they can change or move at release time.

- card 1053 / transition-retention: archive + rollup for transition (and optional wake); deferred past 0.8.10; DDL needs office human review before code
- after card 935 lands: repo admin applies the merge-commit ruleset draft for `release/*`
- card 950 desk-start launcher: moved to 0.8.5 (live: no visible grok screen)
- card 943: per-desk GitHub apps (needs human app create/install)

## New changes

0.9.0 (2026-12-23)

- license: change from mit to apache-2.0 as of 0.9.0 for an explicit patent grant and smoother enterprise adoption

## Last changes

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
