# Changelog

## TBD (upcoming)
Upcoming changes are our current plan, not a promise; they can change or move at release time.

- card 1053 / transition-retention: archive + rollup for transition (and optional wake); deferred past 0.8.10; DDL needs office human review before code
- after card 935 lands: repo admin applies the merge-commit ruleset draft for `release/*`
- card 950 desk-start launcher: moved to 0.8.5 (live: no visible grok screen)
- card 943: per-desk GitHub apps (needs human app create/install)

## New changes

0.9.3 (2026-12-24)

- refactor: split wave 1 large modules into packages (#1620)
- ci: pin repo-context-optimizer 0.4.3 in the rco lock
- feat(wake): add precision-biased wake-noise filter
- test(tw): keep the record last when a connect hop note follows
- bump to 0.9.3rc1

## Last changes

0.9.2 (2026-12-24)

- ci: add nightly macos-check workflow outside the blocking pipeline
- ci: drop trailing tests arg in selected pytest runs and bump rco to 0.4.0 (#1624)
- tw: tunable 16 KB output cap with 2 KB/4 KB summary and metadata (#1631)
- bump to 0.9.2rc1
