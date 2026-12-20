# Changelog

## TBD (upcoming)
Upcoming changes are our current plan, not a promise; they can change or move at release time.

- card 1053 / transition-retention: archive + rollup for transition (and optional wake); deferred past 0.8.10; DDL needs office human review before code
- after card 935 lands: repo admin applies the merge-commit ruleset draft for `release/*`
- card 950 desk-start launcher: moved to 0.8.5 (live: no visible grok screen)
- card 943: per-desk GitHub apps (needs human app create/install)

## New changes

0.8.25 (2026-12-20)

- ci: pin repo-context-optimizer 0.3.1 in the rco lock
- connect DESK -- CMD pairs with a same-user holder on this box (cards 1519 1595)
- bump to 0.8.25rc1

## Last changes

0.8.24 (2026-12-18)

- build(deps): bump eslint from 10.16.0 to 10.17.0 in /tools/wall-validators
- build(deps): bump pyyaml from 6.0.3 to 6.0.4 in /tools/ci-lock
- build(deps): bump py-serializable from 2.1.0 to 2.2.0 in /tools/ci-lock
- build(deps): bump platformdirs from 4.13.5 to 4.14.10 in /tools/ci-lock
- build(deps): bump markdown-it-py from 4.2.0 to 4.3.0 in /tools/ci-lock
- pair --redeem tells a missing connect socket apart from a bad code, and mill status honors a paired session (card 1595).
- tw counts pytest exit 5 (no tests collected) as a usage error, not a nonzero exit (card 1597).
- mill connected shows the tw --card id on live doings and counts tw runs on paired sessions (card 1596).
- build(deps): bump cryptography from 50.0.2 to 51.0.1 in /tools/ci-lock
- build(deps): bump html-validate from 11.25.0 to 11.28.0 in /tools/wall-validators
- version bump to 0.8.24rc1, no changelog change.
