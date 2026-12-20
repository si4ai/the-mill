# Changelog

## TBD (upcoming)
Upcoming changes are our current plan, not a promise; they can change or move at release time.

- card 1053 / transition-retention: archive + rollup for transition (and optional wake); deferred past 0.8.10; DDL needs office human review before code
- after card 935 lands: repo admin applies the merge-commit ruleset draft for `release/*`
- card 950 desk-start launcher: moved to 0.8.5 (live: no visible grok screen)
- card 943: per-desk GitHub apps (needs human app create/install)

## New changes

- mill connect DESK -- CMD shares a same-user connect on this box that holds the seat, as a paired session, instead of being refused busy (card 1519).
- pair --redeem names the searched folder when no local connect socket is found (card 1595).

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

## Last changes

0.8.23 (2026-12-11)

- docs: a Validator Pass carries over only for changelog files and version-swap lines (card 1570).
- ci: a release tag runs the Validator pass gate before the PyPI publish (card 1569).
- tests: connect stop test waits until the link has the watch id (card 1572).
- ci: repin the shared si4ai/.github workflows and actions to 15c4e46, the Validator check needs a Pass only on the merged pull request (card 1571).
- tw: hops post over the connect's own socket; refused rows move aside; stall logged; bounded nonzero exit (cards 1575, 1577)
- cli: clean install sql line, pair hint, small score hint, labeled tw pid, mill: prefix (cards 1579, 1580)
- sql: a text-valued score reads its reading as latest (card 1578)
- ci: pin repo-context-optimizer 0.2.4 in the rco hash lock
- version bump to 0.8.23rc1, no changelog change.
- tw: the record names the exit code exit_code (card 1579)
- tw outbox: transport errors never move a hop to hop_dead (card 1575)
- version bump to 0.8.23rc2, no changelog change.
- connect: the focus line names roster; a connected --desk refusal on a desk with an address-named office alias says why and points at mill local (card 1586).
- score: a bare name reads the asker's own series; the roster list drops the tw error blocks; a text series shows its reading as its one point (card 1586).
- tw outbox: an office refusal a sender raises counts as a refusal and moves to hop_dead after three tries (card 1586).
- docs: the install doc says pip install --user needs --break-system-packages on a PEP 668 box (card 1586).
- version bump to 0.8.23rc3, no changelog change.
- score: a named read returns the asker's own series on a score several desks record (numeric, text and doing.task.end_reason); the procedure mill_score_points returns one series per desk (card 1586).
- docs: the named score read falls back to the newest-updated desk's series (card 1586)
