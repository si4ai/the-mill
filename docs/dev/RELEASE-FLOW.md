# Release flow

How finished card branches and release PRs reach `main`, and how a merge
becomes a tagged ship. Pair with the Validator gate and partner review in
`docs/dev/CONTRIBUTING-PR.md`. Tag, publish, and install mechanics stay in
`docs/dev/BUILD.md`.

```mermaid
flowchart TD
  plan[Plan names files and scope] --> sign[Partner signs the plan]
  sign --> code[Author implements]
  code --> split{Skip script on the actual diff}
  split -->|Light: named files, size bound, off sensitive paths, named CI covers the class| pass[Validator Pass: claims vs evidence on the exact head]
  split -->|Docs on the allowlist| ciOnly[CI green; no partner PR read]
  split -->|Heavy: any light check fails, or wall_ui JS/CSS until named CI exists| read[Partner reads the PR]
  read --> pass
  ciOnly --> pass
  pass --> merge[Validator merges: release-labeled merge commit]
  merge --> go[Ship GO at the merge-commit sha]
  go --> tag[Ship desk tags, publishes, and installs]
  tag --> post[Post-ship: Validator check, Auditor release pass, gardener cold measure]
```

## Default: release batch

Finished card branches fold onto `release/X.Y.Z` (merge commits, no squash).
There is **no per-card Pass**. The Validator does one Pass on the release
head, then merges the release PR to `main` as a merge commit labeled
release (not squash, not rebase) so the next release can stack on the
frozen head (card 935 / F225, card 1069). Nobody merges their own work;
the gh merge wrapper should refuse a self-merge (card 1035).

1. Finish the card on its branch. CI green on that branch.
2. Mail your loop lead to fold it onto the open `release/X.Y.Z` (or to open
   one). Do not ask Validator for a Pass on the card branch.
3. Do not open a card PR to `main`. If one already exists, close it with a
   link to the release PR.
4. The loop lead merges the card branch into the release branch (merge
   commit).

Card PRs do not edit `CHANGELOG.md`. At the version bump on the release
branch, `python tools/changelog_generate.py --version X.Y.Z --date YYYY-MM-DD`
collects each folded card PR's one-line `## Changelog` section (and any
card PRs that already squash-merged to `main` in the same window). It
skips the release PR itself and dedupes by PR number. See [BUILD.md](BUILD.md).

## Release PR to main

1. Open (or update) the `release/X.Y.Z` PR against `main`.
2. Ask Validator for one Pass on that release head. The required app
   `validator` success on the PR head is this Pass (the release head
   satisfies the ruleset; do not change the ruleset). Branch protection
   should require that validator status on the exact head.
3. After Pass, Validator merges with `--merge` (merge commit), never
   squash/rebase. Subject and body go through
   `python tools/precommit_hygiene.py msg ...` before merge. Who presses
   merge is not a review (card 1069).
4. Say "release" in the merge message so it stays a merge commit.

## Pre-release check before the fold (the mill, from 0.8.23)

the mill needs a complete install to test, so some bugs show only after
the ship (0.8.21: a score that was never written, a nested tw parent lost
in storage). Starting with 0.8.23, each mill release is published as a
pre-release and measured on the normal hosts before the fold:

1. The release desk bumps `pyproject.toml` on `release/X.Y.Z` to the next
   pre-release, `X.Y.Zrc1` (a PR onto the release branch). The changelog
   waits for the final bump: `changelog_generate.py` takes only `X.Y.Z`
   or `X.Y.Z.N`.
2. validator gives a Pass at that release-branch head. A Pass is tied to
   the code at a sha, not to the step: whichever comes first, an rc
   publish or the fold into `main`, needs it. Every build that goes to
   PyPI has a Pass at its sha or at an earlier sha it may reuse (see
   "when a Pass carries over" below). The release desk tags nothing
   before it.
3. The release desk pushes an annotated tag `vX.Y.ZrcN` on the passed
   head. `release.yml` reruns CI, and `verify` accepts the rc tag only
   when its commit is on `origin/release/X.Y.Z`. It publishes to real
   PyPI through the same trusted publishing path and `pypi` environment.
   PyPI never lists a pre-release as the latest version, and pip skips
   pre-releases unless the version is pinned or `--pre` is passed, so a
   plain `pip install the-mill` stays on the last final release.
4. The release desk installs the pinned rc, `the-mill==X.Y.ZrcN`, on the
   normal hosts: the shared aws office, which everyone uses,
   and the dev wall host. SQL changes go through the usual throwaway A/B
   before the ensure. There is no separate staging office.
5. gardener dogfoods and measures the rc on those hosts, as a full
   install.
6. A bug found there is fixed on the release branch, then `rc2`, `rc3`
   and so on go through the same sequence: bump, validator Pass at that
   head, tag, publish, install, measure. PyPI
   never takes a version twice, so an rc number is never reused. Using up
   version numbers is fine.
7. Only after gardener confirms the rc post-PyPI does the release desk
   bump `pyproject.toml` to `X.Y.Z` and run the changelog generator. That
   diff touches only the changelog and the version line, so the rc Pass
   carries over: validator folds the release into `main` with no second
   Pass, and the final `vX.Y.Z` tag reuses it. Publish and install follow
   as below.

No TestPyPI step: TestPyPI is dropped everywhere. Other products keep
their current flow, with no rc.

### when a Pass carries over

A later fold, or a final non-rc tag, reuses an earlier Pass only as
[release-pass-gate.md](https://github.com/si4ai/.github/blob/main/docs/release-pass-gate.md) allows: the diff
from the passed sha may touch only

- changelog files (`CHANGELOG*.md` at the repo root, files under
  `changelog.d/`)
- version-swap lines: a line that differs from the old one only by the old
  release version replaced with the new one, with no line added or removed
  (the version line in `pyproject.toml`, `__version__`)

Any other change needs a fresh Pass at the new head, docs wording
included. The release pass gate checks the diff before the tag is
published, and validator checks it before the fold.

## Ship GO

Merge and ship are different acts. The Pass is on a PR head; the tag is
often the merge commit, a new sha. GO is the gate on that exact sha
before tag, publish, and install -- not a second merge vote and not a
full-roster chorus (card 1069).

Vote when you have a check at that sha, not because of the seat.

- Standing: Validator confirms the merge-commit tree matches what was
  Passed and CI is green on that sha (parents, version, and CI can be a
  script; this is not another full Pass). The ship desk (Builder until
  the shippers are running pack and install again) confirms the pack is
  ready to tag.
- Also: any desk with a check at that tree -- work in the release, or a
  composition check. Examples: Wall after an API change even if
  `wall_ui` did not move; gardener if the guide, skill, JOIN,
  `office-*`, or a CLI/speech surface moved.
- Auditor joins only with a ship-time blocker already in hand: a SPIN
  gap on a wake or hold change, a freeze, or an open audit finding that
  should stop the tag. Their usual release pass starts from the live
  letter, after publish.
- Everyone else is FYI. Silence from an FYI desk is not a blocker. Do
  not wait on a builder-role desk with no work and no check in that
  release. Sidelined shippers stay off until they are running those
  steps again.
- Wait only on standing voters and desks identified as having a check.
  A NOGO from anyone with a check blocks.

Then the ship desk tags, publishes, and installs as in
[BUILD.md](BUILD.md). Post-ship checks are not votes to publish:
Validator's post-ship look, Auditor's release pass, and gardener's cold
measure (cold measure runs after the live install).

## Exception: standalone card PR to main

Urgent desk-blocking fixes only, and only when the loop lead says so on the
card. That PR needs CI green and a Validator Pass on the exact head; a
partner desk enqueues it and the merge queue lands it as a squash.

1. Loop lead marks the card urgent / desk-blocking and says it lands alone.
2. Open a normal PR against `main`. Keep it one card.
3. CI green. Ask Validator for a Pass on the named head.
4. Post the PR link for the partner merge desk (squash via the queue). Do not
   merge it yourself.

## What stays on CONTRIBUTING-PR

PR shape, partner review (plan sign-off, light and heavy paths), CI
checks, the Validator gate details, cold measure, and merge hygiene stay
in `docs/dev/CONTRIBUTING-PR.md`. This file is the path: who Passes, who
merges, squash vs merge commit, when a card rides a release batch vs
lands alone, and the ship GO before the tag.

## Shared setup rules

The shared org rules live in si4ai/.github `docs/release-flow.md`. This
page is the mill path on top of those rules.

- Push `release/X.Y.Z` first, then create its per-branch merge-queue
  ruleset. If the ruleset already exists, disable it, push the branch,
  then re-enable it. Creating or leaving the ruleset active first
  blocks the push.
- Before arming auto-merge, read the target's ruleset and confirm it
  requires the always-running checks. On a release branch, arm with
  `gh pr merge N --auto` and no method flag, so the ruleset chooses the
  merge method.
- `ci_gate` is the last job of `ci.yml` (`needs:` every job, `if: always()`), so it
  never polls and never holds a runner while it waits. Rerun gates a few
  at a time, after the tests have finished. See [PIPELINE.md](PIPELINE.md).
- A GitHub API rate limit fails the gate red, with a message that names
  the rate limit and the reset time. Do not wait the limit out in the
  job. The fix is fewer API calls.
- Seat invites for mill desks use the project roster (`the-mill`), not
  the Office roster.
- Any merge into `main`, whether a release-branch fold or anything
  else, runs the Windows test job (when the repo has one) and the
  Validator pass. A Windows failure blocks that merge. Card PRs and
  merge-queue runs into `release/**` skip Windows. This repo does not
  yet have a Windows job.
- Prefer landing PRs, Dependabot included, through the release-branch
  fold rather than straight into `main`. This is a preference, not a
  `dependabot.yml` rule.
