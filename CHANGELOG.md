# Changelog

## TBD (upcoming)
Upcoming changes are our current plan, not a promise; they can change or move at release time.

- card 1053 / transition-retention: archive + rollup for transition (and optional wake); deferred past 0.8.10; DDL needs office human review before code
- after card 935 lands: repo admin applies the merge-commit ruleset draft for `release/*`
- card 950 desk-start launcher: moved to 0.8.5 (live: no visible grok screen)
- card 943: per-desk GitHub apps (needs human app create/install)

## New changes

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

## Last changes

0.8.21 (2026-12-10)

- Dependabot PRs no longer fail the PR squash-message name-token check.
- Dependabot refreshes of the CI locks keep setuptools and pip; fastapi floor is 0.165.1.
- connect: name the exit reason when this shell's connect exited
- card 1507: tw runs a command with hundreds of arguments and says why when the link refuses a run
- card 1505: tw keeps its per-run socket inside the unix path limit under a deep mill home
- tests: clear the live desk session variables in every test (card 1511)
- Dependency bumps from the open Dependabot PRs on release/0.8.21.
- docs, tests: tw keeps the last line; a doubled -q hides the pytest totals (card 1514)
- connected: say what --who and --desk each mean in the help and the refusal (card 1517)
- #1502 tw run record: history and run read each run's own fields
- #1508 tw link: a sitting connect sends hops by its own bridge; #1509 run reads take UTC stamps as they are
- card 1504: replace-body no longer refuses "read it first" after a read made while the connect was starting; every body:* refusal is one line naming its cause and next step
- card 1515: tw: `connect -- CMD` waits until this connect's tw link serves the desk before it starts CMD.
- connected: `mill connected --history` pages the runs before reading each run's card and end, so it no longer slows with the run count (card 1512).
- connect: `mill connect DESK -- CMD` leaves CMD's stdout to CMD, HINT lines print as JSON, and the busy-seat refusal names mill pair (cards 1510, 1513, 1516).
- send and reply: an identical retry inside 3 minutes returns the stored letter instead of making a second one; a busy seat no longer prints the backchannel line.
- ci: run the shared hidden-code scanner from si4ai/.github; drop the local copies of check_hidden_code.py and docs_only.py.
- changed: CI skips a selected test job that already passed on an identical fingerprint; ci_gate reads every attempt
- Fixed: the retry folder works on Windows, and the card 1502 and 1507 tw tests expect the platform newline and the Windows exit code.
