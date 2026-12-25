# The tw record (card 1502)

When the command a `tw` run wraps ends, tw prints one record as the last line on stderr and sends the same
record to the office on the run's end hop. The wrapped command's stdout, stderr and exit code are unchanged.
tw never reads or merges a wrapped tool's own data, and card 1303 still holds: the record carries the command
word only, never an argument, a path or a value.

## Line form

```
tw-record {"v":1,"watch_id":"tw-0123456789abcdef","command":"pytest","start":"2026-12-10T19:30:08.120Z",...}
```

The prefix is `tw-record ` (with the space). The rest of the line is one compact ASCII JSON object. A reader
takes lines that start with the prefix and parses the remainder. If the wrapped stderr stopped in the middle of
a line, tw writes one newline first, so the record always starts its own line.

## Fields (v 1)

| field | meaning |
|---|---|
| `v` | record version, 1 |
| `watch_id` | the run id tw prints on its first stderr line |
| `command` | the card 1303 command word (`git push`, `pytest`, `rg`), or `other` |
| `start`, `end` | tw's own clock, ISO UTC with milliseconds |
| `duration_ms` | `end` minus `start` |
| `exit_code` | the exit code tw returns (128 plus the signal for a killed run) |
| `ended_by` | `finished` (exit 0, not killed) or `failed`, the office's own rule |
| `cause` | `stopped`, `killed`, or null |
| `card`, `pr` | the `--card` and `--pr` links, or null |
| `bytes_in`, `bytes_out` | bytes sent to and read from the command |
| `desk` | the desk the run belongs to |
| `session` | the paired session name (`s-xxxx`) the run rides, `root` for the connect's own shell, or null |
| `parent_watch_id` | the run this one is nested under, or null |
| `version` | the pack version of the tw that ran it |
| `capped` | card 1631: true when the caller saw the capped head/tail summary, false otherwise (absent from an older tw) |
| `shown_bytes` | card 1631: output bytes the caller saw (absent from an older tw) |
| `cap_bytes` | card 1631: the output cap in force for the run, 0 when capping was off (absent from an older tw) |

Card 1579: tw up to 0.8.23rc1 named this field `exit`. The office still takes that older record and stores it as `exit_code`.

## In the office

The end hop stores the record (cleaned again, the office sets `desk`). `mill connected --history` and
`mill connected --run` read each run's fields from its transitions, so a run from an older tw still shows its
command word, card, stamps, exit and bytes; only `version`, `session` and the card 1631 cap facts
(`capped`, `shown_bytes`, `cap_bytes`) need the record. The score
`doing.task.ms_by_command` (read it with `mill score Office doing.task.ms_by_command`) sums the run time by command
word over the last 30 days for each desk, longest first. The score value holds 64 characters, so only the longest
commands that fit are listed.

## Output cap and repeat line (cards 1613 and 1631)

The log file keeps the command's complete stdout and stderr. By default the caller sees at most 16384 bytes
of that output. Up to the cap, the output passes through unchanged (the first 2048 bytes live, the rest
when the command ends). Over the cap, tw prints the first 2048 bytes, one marker line on stderr, and the
last 4096 bytes, each tail piece on the stream it came from:

```
tw: output capped: 102400 bytes, 1600 lines; 96358 bytes (1500 lines) from the middle left out; full log: PATH
```

The tail starts at a line start when a newline falls in its first half. A cap below 6144 bytes splits into
one third head and two thirds tail.

The cap is tunable without code changes (card 1631). `MILL_TW_CAP_BYTES=N` sets it for the desk's runs, and
`MILL_TW_CAP_BYTES=0` turns capping off. `tw --cap-bytes N [--card N] CMD ARGS` sets it for one run and wins
over the environment variable; `--cap-bytes 0` turns capping off. `tw --full [--card N] CMD ARGS`
prints the whole output and wins over both. `--full` and `--cap-bytes N` are leading tw flags, like `--card`
and `--pr`; after the command word they belong to the command. A value that is not a non-negative integer
is refused with exit 2.

Each finished run records `capped`, `shown_bytes`, `cap_bytes` and the raw `out_bytes` in the desk's local
runs file, and sends `capped`, `shown_bytes` and `cap_bytes` in its record, so `mill connected --history`
and `mill connected --run` show whether the run was capped.

When an earlier finished run of this desk (the last 20 are kept) ran the same command line and both runs
failed, or both printed the same output over 16384 bytes, tw prints one line before the record:

```
tw: repeat: this same command failed 2 time(s) before on this desk (last tw-0123456789abcdef, exit 1)
```

The record stays the last stderr line.

## Token self-report (card 1322)

A desk that knows its token or usage cost for a run sets `MILL_TW_TOKENS=N` (a non-negative integer)
before `tw`. When the platform exposes no per-run figure, it sets `MILL_TW_TOKENS_NA=REASON`, a short
reason token such as `not_exposed`. The record then carries `tokens` or `tokens_na`. With neither set,
the record carries neither, and the run counts as missing, never as zero. A bad value is ignored.

The office stores the report on the run's end hop, beside the wake link of card 1321 when the run was
woken. After each ended run it writes per-desk scores over the last 30 days:
`doing.task.tokens` (sum of reported counts), `doing.task.tokens_reported_n`, `doing.task.tokens_na_n`,
`doing.task.tokens_missing_n` and `doing.task.tokens_runs_n`.

## Time and wake scores (card 1109)

After each ended run the office also writes, per desk, over the last 30 days:
`doing.task.tw_share`, `doing.task.wait_share` and `doing.task.idle_share` (whole percent of the span
from the desk's first to its last tw state change; active tw time, stalled time while no run is
active, and the idle gaps between runs), `doing.task.wait_ms`, `wake.round_trip_ms` (median ms from a
wake lease ring to the first tw start that names that lease), `wake.taken_ms` (median ms from queued
to taken) and `wake.empty_share` (percent of ended leases whose wake-done says wasted).
These are facts on display, not gates.
