# Changelog

## TBD (upcoming)
Upcoming changes are our current plan, not a promise; they can change or move at release time.

- card 1053 / transition-retention: archive + rollup for transition (and optional wake); deferred past 0.8.10; DDL needs office human review before code
- after card 935 lands: repo admin applies the merge-commit ruleset draft for `release/*`
- card 950 desk-start launcher: moved to 0.8.5 (live: no visible grok screen)
- card 943: per-desk GitHub apps (needs human app create/install)

## New changes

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

## Last changes

0.8.22 (2026-12-11)

- ci: repin the shared si4ai/.github workflows and drop the copilot setup workflow
- ci: merge main into release/0.8.22
- ci: single job-based ci_gate on the shared planner (0.8.22)
- ci: actionlint and macOS no-SQL into main (0.8.22)
- ci: role-trailer report, windows at the tag rerun, repin.
- tw: nested parent stored, link from the session, -- accepted, python found (cards 1522 1525 1531 1532)
- score: the refusal for an unknown score lists scores (card 1524)
- tw: a mill call with a large reply is not refused as run ended (card 1527)
- refusals: the failure line names the verb, not the leading flags (card 1530)
- install sql: --dry-run lists the steps; --apply on a matching book is a no-op (cards 1528 1529)
- tw: the command word reaches the office; exit repeat count is per card (cards 1523 1526)
- ci: release.yml accepts a pre-release tag vX.Y.ZrcN from the release branch, for the rc step from 0.8.23
- docs: rc sequence needs a validator pass; when a pass carries over
- fold blockers: rc tag rule test writes LF; missing-program line goes through the redactor (card 1535)
- tests: skip the release-verify tag rule test on Windows; show bash output in its assertions (card 1536)
- tw: rg and grep exit 1 is no match, not an error; a bare card number gets a usage error (cards 1551 1552)
- changelog: regenerate the 0.8.22 block for #658, #659 and #660
- tests: tag rule test runs on Windows with the bash from Git for Windows (card 1556)
- tests: a short pytest basetemp so unix socket paths fit on macOS (card 1558)
- tw: a desk socket too long for a unix socket falls back to a short private path (card 1559)
- tw: the short-path socket fallback is unix only; Windows keeps the natural path (card 1560)
- macOS: liveness, the start token and the tw sample come from ps where there is no /proc (card 1561)
