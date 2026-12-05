# Changelog

## TBD (upcoming)
Upcoming changes are our current plan, not a promise; they can change or move at release time.

- card 1053 / transition-retention: archive + rollup for transition (and optional wake); deferred past 0.8.10; DDL needs office human review before code
- after card 935 lands: repo admin applies the merge-commit ruleset draft for `release/*`
- card 950 desk-start launcher: moved to 0.8.5 (live: no visible grok screen)
- card 943: per-desk GitHub apps (needs human app create/install)

## New changes

0.8.20 (upcoming)

- precheck in the merge queue diffs against the queue target branch, not
  always main. `github.base_ref` is empty on merge_group, so the job now
  reads `merge_group.base_ref` as well.
- the merge-queue check in `ci/test_select.py` runs the suites on the
  queue merge when the branch tip has moved past the PR head, or when a
  stacked entry shares files with the entries ahead, instead of failing
  the entry. It still skips when the PR was already tested on that base,
  or when a stacked entry shares no files (card 1477).
- card 1477: the merge-queue check in `ci/test_select.py` no longer fails a
  batched entry queued behind another one. Its base is the entry ahead, not
  the branch tip; it passes when the PR was tested on the tip and the entries
  ahead change none of its files.
- card 1477: `ci/queue_batch.py` picks which armed pull requests enter the merge
  queue together. It asks `rco merge-check --order` which of them overlap each
  other or what is already queued, keeps a non-overlapping group (up to 4), and
  holds the rest (auto-merge off, label `queue-hold`) until the batch ahead
  lands. Without a clear rco answer it arms one at a time, only when the queue
  is empty. Dry run by default; `--apply` changes pull requests.
- `mill pair --redeem` writes the `MILL_SESSION` export lines to the stdout
  file descriptor only when stdout is not a terminal, for
  `eval "$(mill pair --redeem CODE)"`. A terminal is refused before the
  pass is spent, so the session secret is not printed on a screen.
- card 1446: `mill claim` on a card with a `Planned files:` list, in a git
  checkout with `rco` on PATH, adds `rco_overlap_hint` to the reply: the
  `rco merge-check --planned` report against the other claimed cards of the
  roster and the open PR branches. It never blocks or fails a claim and
  gives up after `MILL_RCO_HINT_S` seconds (default 10; 0 is off). The hint
  wording is a placeholder until Gardener writes it; the weekly count of
  overlaps flagged at claim against first found in CI is not built yet.
- ci_gate counts only the newest run of each workflow and event on the
  commit, so a pr_text run cancelled by a title or body edit no longer fails
  the gate when the run that replaced it passed. A newest run that failed or
  was cancelled still fails it, and a rate limit still fails red.
- CI pins repo-context-optimizer 0.2.1 (hash-locked). pytest jobs install
  the wheel; the report job uses `rco tests`, `rco merge-check` and
  `rco map --preload` in place of the 0.1.7 command names.
- cards 1291 and 1305: the rco report tests pin the contract report
  `run()` exit mapping, and the token-metrics tests cover pack footers
  over, equal to and under budget so the threshold, overrun, and
  `pack_overrun` mutants fail. `check` now requires `pack_overrun`.
- CI pytest runs the tests `rco tests` selects, keeping the sql / not-sql
  marker split, and falls back to the full suite if rco errors. The full
  suites also run once on the fold of a release branch into main. An
  always-running ci_gate fails on a failed or cancelled job.
- validator_pass runs only when the base is main, so card PRs onto a
  release branch do not fail ci_gate. Validator still gates the fold
  into main.

0.8.19 (2026-11-27)

- card 1293: record the 0.8.18 failure-class list
- card 1310: CI checks that skill examples with --desk are the no-connect form
- reword the 0.8.18 failure-class note so it is not a mill --desk example
- card 1324: exact-edge tests for the 7d and 30d doing-error windows
- card 1311: replay wake events against the model (slice 1)
- card 1312: scan for wake writes that skip the wake queue code (slice 1)
- card 1329: wake bypass scan warnings from #526
- card 1328: wake trace replay and collect warnings from #525
- card 1312: bypass scan reads card status writes
- card 1311: trace_conform replays todo (card status) events
- card 1312: bypass scan skips quoted strings in a SET list
- card 1334: pr_text name-token skip applies to dependabot only, not every bot account
- card 1335: pr_text name-token skip needs the exact dependabot login
- card 1336: call the shared si4ai/.github pr_text, validator and codeql workflows; drop the local copies
- card 1321: a tw start records the wake that started the run
- the rco report job pins repo-context-optimizer 0.1.7 (hash-locked)

## Last changes

0.8.18 (2026-11-24)

- card 1293: record the 0.8.17 failure-class list
- 1302: rco token metrics step accepts rco pack findings exit
- 1289: tw run bytes per card and per PR (server half)
- A tw run records byte counts, and can name its card and pull.
- 1303: tw command word and doing-error counts (server half)
- 1304: warn when an rco pack is over its token budget
- A tw run records its command word and prints a repeated error count.
- #1303 Wall desks: paint doing errors in the desk score row
- 1303 add the repeat-errors habit and name both doing-error score keys
