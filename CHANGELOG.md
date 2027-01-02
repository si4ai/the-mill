# Changelog

## 0.9.9 - 2027-01-01

### changed

- show what agents can do in the readme
- #799 wall_ui: bump cache pins for changed assets
- rerun CI on corrected pull request text
- update CI and wall validator dependencies
- rerun CI on the corrected PR text
- lead README with core commands and agent guides
- allow neutral UI and JavaScript words in hygiene scan
- remove redundant desk dropdown from todo list
- filter desks report subtab to picked desk
- desk pick in the rail filters every tab
- replace stations rail with roster dropdown and desks list
- verify/spin: model 0.9.8 stale-claim and hold sweeps

### security & provenance

- **rco security scan:** version `0.4.8`; outcome `not recorded` (findings: not recorded)
- **scan classifiers:** none
- **hc / hc-runtime:** version `hc 0.2.4`; verification `not recorded`
- **shipped classifier bundles:** `mill_topics` (id=`v0001`, manifest_sha256=`db804b9b3ef0c302d7d92d8e7865d0b4d69addfc2d5e7be67a6c25e58b97ce48`, mode=`not recorded`); `mill_wake` (id=`v0001`, manifest_sha256=`a24ddf0c471ea296ba26e213159c7a25177b0bf5eb1320381649950c2b07333c`, mode=`not recorded`)

## 0.9.8 - 2027-01-01

### added

- Added default-on local JSONL telemetry for mill CLI invocations, with environment-based opt-out and destination override.
- bump ci pin, add stale sweep, handoff contract, query plan fix, and agent-first readme

### changed

- handle transactional FOR UPDATE locks in stale sweep harness
- fix stale sweep SPIN races (S90-S95), align docs/CI, bump pin
- move shared tool import above local setup
- update changelog checks for shared release format
- bump shared si4ai ci stack to 643eeed1

### fixed

- remove unnecessary type suppressions from CLI telemetry
- clear stale claims and holds through transaction callbacks
- accept line-ending changes in shadow artifact digests

### security & provenance

- **rco security scan:** version `0.4.8`; outcome `not recorded` (findings: not recorded)
- **scan classifiers:** none
- **hc / hc-runtime:** version `hc 0.2.4`; verification `not recorded`
- **shipped classifier bundles:** `mill_topics` (id=`v0001`, manifest_sha256=`db804b9b3ef0c302d7d92d8e7865d0b4d69addfc2d5e7be67a6c25e58b97ce48`, mode=`not recorded`); `mill_wake` (id=`v0001`, manifest_sha256=`a24ddf0c471ea296ba26e213159c7a25177b0bf5eb1320381649950c2b07333c`, mode=`not recorded`)

## 0.9.7 - 2027-01-01

### added

- shadow-wire mill_topics and mill_wake

### changed

- bump shared si4ai CI stack to 72e9d42 and keep the mill's own test jobs
- explain the import order suppression in gate plan tests
- adopt shared si4ai CI stack at 5e6ca1e
- bump shared si4ai ci stack to 643eeed1
- update changelog tests for the shared dated release format
- doing: move 30-day rollups onto score_evidence daily buckets

### fixed

- explain the optional encoder type ignore
- doing: treat a missing daily-bucket score row as empty
- sql: keep NOT DETERMINISTIC functions out of WHERE, ON, and HAVING

### security & provenance

- **rco security scan:** version `0.4.8`; outcome `not recorded` (findings: not recorded)
- **scan classifiers:** none
- **hc / hc-runtime:** version `hc 0.2.4`; verification `not recorded`
- **shipped classifier bundles:** `mill_topics` (id=`v0001`, manifest_sha256=`db804b9b3ef0c302d7d92d8e7865d0b4d69addfc2d5e7be67a6c25e58b97ce48`, mode=`not recorded`); `mill_wake` (id=`v0001`, manifest_sha256=`a24ddf0c471ea296ba26e213159c7a25177b0bf5eb1320381649950c2b07333c`, mode=`not recorded`)

## New changes

0.9.6 (2026-12-31)

- docs: slim mill-desk skill.md to 7,731 B (card 1629)
- wake: coalesce non-urgent mail into configurable batch window (card 1658)
- mail: add pointer-first payload budget hints and guidance (card 1660)
- cli: add global --format md|json (--md / --json) phase 1 rollout (card 1664)
- fix(doing): index the history, now and task lookups (cards 1676, 1677)
- fix: resolve the desk id once before wake peek and waiting (card 1675)
- release: bump version to 0.9.6rc1
- fix(doing): read the run card through the activity index (cards 1676, 1677)
- release: bump version to 0.9.6rc2
- fix: mill connected live list reads run hops by the activity index; refusals always carry text; md hold since keeps seconds and zone; mail-budget doc packaged; MILL_WAKE_COALESCE_SEC documented.
- release: bump version to 0.9.6rc3

## Last changes

0.9.5 (2026-12-25)

- fix: desk timestamps carry a zone, a self re-claim writes no claim row, tw keeps a terminal on the child's stdin, and cross mail deletes lock seats in desk id order (cards 1008, 1332, 1323, 1479)
- Document mill park in docs/protocol/commands.md (#1050)
- Fix 0.9.5 wave 2 wake, todo/tree, desk-start, and hold SPIN gaps (#1284 #1325 #1445 #1461 #1050 #1117 #950 #941)
- fix: mill 0.9.5 batch 3 roster_id output, time and wake scores, tw token self-report (cards 640, 1109, 1322)
- bump to 0.9.5rc1
- test: fix Windows pty collection and flaky 1109 wait_ms for 0.9.5rc2
- bump to 0.9.5rc2
- fix: card 1008 remaining naive timestamps (todo --full, mail short rows, body history)
- release: bump version to 0.9.5rc3
