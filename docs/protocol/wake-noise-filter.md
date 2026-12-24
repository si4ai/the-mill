# wake noise filter

the wake noise filter sits inside `agent_coord/server/wake/noise_filter.py` and
runs in `post_desk()` before a desk wake lease is taken or an outbound webhook
post is sent.

## precision vs recall tradeoff

every filter makes a directional tradeoff between false positives and false
negatives:

- **false positive (wasted wake):** firing a webhook when nothing actionable
  changed burns an entire agent run (model tokens, latency, and a wake lease
  that delays real work).
- **false negative (suppressed wake):** skipping a webhook does not drop the
  item. every letter and hint stays in the desk's push queue and is delivered
  on the next actionable wake or `mill connect` sync.

because wake hooks are trigger/action tools where false positives are much
costlier than false negatives, the filter is **precision-biased by default**
(`preset = "precision"`). discovery tools optimize for recall; wake triggers
optimize for precision.

## presets and threshold rationale

| category | precision (default) | balanced | recall |
|---|---|---|---|
| `self_event` | suppress | suppress | suppress |
| `rering_handled` | suppress | suppress | allow |
| `version_notice` | suppress | suppress | allow |
| `fyi_mail` | suppress | suppress | allow |
| `duplicate_unchanged` | suppress (60s) | suppress (30s) | allow (0s) |
| `hold_release` | suppress unaddressed | allow | allow |
| `room_chatter` | allow | allow | allow |

- `dedup_window_s = 60.0` in `precision` absorbs rapid duplicate pushes of
  the same unchanged item key and payload digest without hiding a genuine
  follow-up a minute later. trailing and leave/unsent re-rings are exempt
  because they are already damped by `lease_gate` backoff.
- mid-run `stall` and `match` alerts are never classified as noise.
- `hold_release` in `precision` suppresses unaddressed hold hints while
  allowing directly addressed hold hints unless explicitly overridden.

## configuration and precedence

settings are resolved from highest to lowest precedence:

1. environment variables:
   - `AGENT_COORD_WAKE_FILTER_ENABLED` (`true` / `false` / `1` / `0`)
   - `AGENT_COORD_WAKE_FILTER_PRESET` (`precision` | `balanced` | `recall`)
   - `AGENT_COORD_WAKE_FILTER_DEDUP_S` (non-negative float seconds)
   - `AGENT_COORD_WAKE_FILTER_EVENTS` (comma-separated `category=suppress|allow`)
2. wall `config.toml`:

```toml
[wake_noise_filter]
enabled = true
preset = "precision"
dedup_window_s = 60.0

[wake_noise_filter.events]
hold_release = "suppress"
room_chatter = "suppress"
```

3. built-in defaults (`enabled = true`, `preset = "precision"`).

## observability

every suppressed wake:
- returns `"skipped"` from `post_desk()` without taking a wake lease or
  issuing an outbound post,
- logs one wake line with `skipped reason=noise:<category>`,
- emits `op=wake.suppressed` on `mill-perf`, and
- increments the per-desk and office counters returned by
  `wake.suppressed_snapshot(desk=None)`.
