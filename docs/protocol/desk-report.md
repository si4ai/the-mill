# Desk report: how each desk works its cards

Card 1450, slice 1. One read, two doors: `mill report desk` (CLI) and `GET /api/v1/desk-report` (the Wall).
Both call the same function (`rpc.desk_report_view`), so they answer alike. The Wall page for this view is
built against this page.

The report is read-only. It writes nothing, adds no table or column and no stored procedure: every number is a
count over rows the office already writes (the tables are listed under Sources). It is not a grade. It shows
what each desk did with its cards so a person can judge a live office at a glance.

## Endpoint

`GET /api/v1/desk-report` behind the same door as every other Wall GET. JSON in, JSON out, one object.

| param | values | default | meaning |
|---|---|---|---|
| `window` | `1d`, `7d`, `30d` | `7d` | The last 1, 7 or 30 days, counted back from `until`. |
| `desks` | comma list, up to 100 desk names | every desk with activity | Only these desks. A named desk is always listed, with zeros when it did nothing. |
| `cards` | `0` or `1` | `0` | `1` adds `cards_total` and `card_rows` under each desk. |
| `card_limit` | `1` to `200` | `50` | With `cards=1`: at most this many cards a desk, newest first. |

Any other param is a 400. A blank `desks=` is the same as leaving it out (like every Wall list route).

## CLI

`mill report desk [--who DESK[,DESK]] [--window 1d|7d|30d] [--cards] [--card-limit N]`

`--who` is `desks`, `--cards` is `cards=1`, `--card-limit` is `card_limit` and needs `--cards`. The reply is the
same JSON object as the endpoint, printed in the usual mill envelope (`result` holds it).

## Response

Times are UTC, `YYYY-MM-DDTHH:MM:SSZ`. Counts are integers. Minutes are numbers with one decimal.

Top level:

| field | type | meaning |
|---|---|---|
| `window` | string | The window used (`1d`, `7d` or `30d`). |
| `since` | string | Start of the window. |
| `until` | string | The office clock when the report was read. |
| `n` | integer | Desks in the list before the cap. |
| `truncated` | boolean | True when `n` is above 200 and only the first 200 are in `desks`. |
| `desks` | array | One row per desk, in the order under Sorting. |

Each row of `desks`:

| field | type | meaning |
|---|---|---|
| `desk` | string | The desk name. |
| `cards.claimed` | integer | Claims in the window: `claim` and `take_over` by this desk, and `assign` to this desk. |
| `cards.passed` | integer | Passes (`pass`, the ship step) by this desk in the window. A card passed twice counts twice. |
| `cards.still_claimed` | integer | Cards this desk holds right now (status claimed). Not windowed. |
| `cards.passed_back` | integer | `pass --back` steps in the window on cards this desk shipped last. |
| `cards.claim_to_pass_minutes` | object | `n` (passes measured), `median` and `p90` (nearest rank); both null when `n` is 0. |
| `cards.eta.hit` | integer | Passes at or before the card's `eta_at`. |
| `cards.eta.missed` | integer | Passes after the card's `eta_at`. |
| `cards.eta.unset` | integer | Passes on a card with no `eta_at`. |
| `cards.eta.hit_rate` | number or null | `hit / (hit + missed)` to two decimals; null when none was judged. |
| `tw_runs.started` | integer | tw runs this desk started in the window. |
| `tw_runs.finished` | integer | Of those, ended finished. |
| `tw_runs.failed` | integer | Of those, ended failed (any non-zero exit, a crash, or closed by reconcile or sweep). |
| `tw_runs.stale` | integer | Of those, ended stale. |
| `tw_runs.cleared` | integer | Of those, cleared by a reset or retire. |
| `tw_runs.still_running` | integer | Of those, with no end yet. |
| `tw_runs.failed_kinds` | array | Up to 5 of `{kind, runs}`, most runs first (ties in the kind order below). Kinds: `usage` (exit 4), `git_fatal` (exit 128), `other_nonzero`, `left_open` (stale, or closed by reconcile or sweep). Empty when none. |
| `holds_now` | integer | Holds this desk keeps right now. Not windowed. |
| `letters_sent` | integer | Letters this desk sent in the window. |
| `live.reach` | string | `connect`, `wake` or `offline`, as in `GET /api/v1/doing`. |
| `live.alive` | boolean | The desk's heartbeat flag, as in `GET /api/v1/doing`. |
| `live.running_runs` | integer | Its live tw runs now (`n` of the same view). |
| `live.sessions` | integer | Child sessions under its live connect now (card 1448). 0 when it is not sitting. |
| `cards_total` | integer | With `cards=1`: all this desk's cards in the report, before `card_limit`. |
| `card_rows` | array | With `cards=1`: the cards, newest first. Fields below. |

Each row of `card_rows` is a card this desk passed in the window or holds now:

| field | type | meaning |
|---|---|---|
| `card` | integer | The card id. |
| `roster` | string | The card's roster. |
| `need` | string | The card's need slug (empty when the card has none). |
| `status` | string | The card's status now (`claimed`, `shipped`, `done`, ...). |
| `claimed_at` | string or null | When the claim that this pass (or this hold) belongs to began. |
| `passed_at` | string or null | The newest pass in the window; null for a card held and not passed. |
| `claim_to_pass_minutes` | number or null | Minutes from `claimed_at` to `passed_at`. |
| `eta_at` | string or null | The card's `eta_at` now. |
| `eta_result` | string | `hit`, `missed`, `unset` (passed, no ETA) or `open` (not passed in the window). |
| `passed_back` | integer | `pass --back` steps in the window on this card. |
| `tw_runs` | object | This desk's runs on this card that started in the window: `started`, `finished`, `failed`, `stale`, `cleared`, `still_running`, `run_minutes` (start to end, ended runs only), `bytes_in`, `bytes_out`. Only runs that named the card (`tw --card`). |

## Definitions

- **Claim to pass.** From the newest move of the card to claimed before the pass (`claim`, `assign`, `take_over`,
  or a `pass --back` to claimed) to the pass. A take-over, an assign or a pass back starts a new claim, so the
  time is not carried over from the first claimer.
- **ETA.** The card's `eta_at` as it stands when the report is read. Both clocks are UTC.
- **Passed back.** The step is taken by the asker, so the count goes to the desk that shipped the card last (the
  newest `pass_ship` before the `pass_back`). A pass back with no ship on record is not counted.
- **tw runs.** A run belongs to the window by its start. It belongs to a card only when its start carried the
  card (`tw --card N`); runs that did not name a card count in the desk totals and in no card row.
- **Letters.** Rows in `mail` the desk sent, by the book clock (the same as UTC on a host set to UTC).
- **Fixtures.** Moves and runs tagged `fx` and cards or letters on a roster named `fx-...`, `cold-test...` or
  `t-<8 hex>` are left out, the rule the card score uses.

## Sorting and paging

- `desks`: most `cards.passed` first, then most `tw_runs.started`, then desk name (case-folded). Capped at 200
  rows with `truncated`; narrow it with `desks=`.
- `card_rows`: newest first by `passed_at`, else `claimed_at`, ties by card id (largest first). `cards_total` says
  when `card_limit` cut the list. There is no page cursor: raise `card_limit` (up to 200).

## Empty and error cases

- No activity in the window and no `desks`: `{"n": 0, "desks": [], "truncated": false, ...}`, status 200.
- A named desk that exists and did nothing: its row with zeros, empty `failed_kinds`, `median` and `p90` null,
  `eta.hit_rate` null, `live` filled in. With `cards=1`: `cards_total` 0 and `card_rows` `[]`.
- Refusals are `400` with `{"error": "GET /api/v1/desk-report: ..."}`: a bad `window`, a bad `card_limit`, `cards`
  other than 0 or 1, a stray param, a bad `desks` list, or a desk name that is not a desk (`no desk NAME`). The CLI
  prints the same text as `report desk: ...` and exits 1; a missing kind (`mill report`) exits 2.
- A failed read is `500` with `{"error": ...}`, like the other Wall reads.

## Not here yet (slice 2)

Sessions are not stored: card 1448 keeps the child sessions of a live connect in memory, so `live.sessions` is a
count now and the report cannot split past work by session. Commands, waits and failures per session and per
card need the session stamped on each call, letter, card move and hold; that is a change to what is written and
is not part of this slice.

## Sources

| field | rows read |
|---|---|
| `cards.claimed`, `passed`, `passed_back`, `claim_to_pass_minutes` | `transition` (`activity_type` todo; `reason` claim, assign, take_over, pass_ship, pass_back; `at`, `desk_id`, `meta.to`, `meta.fx`) |
| `cards.still_claimed`, `card_rows` | `todo` (`status`, `assigned_id`, `roster_id`, `meta.slug`, `meta.eta_at`), `activity.deleted`, `name` |
| `cards.eta` | `todo.meta.eta_at` against the pass `transition.at` |
| `tw_runs` | `transition` (`activity_type` doing; `tw_start` with `meta.card`, `meta.cmd`; end rows `tw_finished`, `tw_failed`, `tw_stale`, `clear` with `meta.exit_code`, `meta.cause`, `meta.bytes_in`, `meta.bytes_out`) |
| `holds_now` | `hold` (`desk_id` not null) |
| `letters_sent` | `mail` (`desk_id`, `created`, `roster_id`) |
| `live` | the `mill connected` view (`GET /api/v1/doing`): seat heartbeat, `reach`, live runs, card 1448 sessions |

## Sample response

`GET /api/v1/desk-report?desks=builder&cards=1&card_limit=2`. The numbers come from the test scenario in
`tests/server/records/test_desk_report_1450.py` (four cards claimed, three passed, one passed back, five tw
runs); desk, roster and need names are replaced by role names and the list is cut to two cards, so
`cards_total` is 4 and `card_rows` has 2.

```json
{
  "window": "7d",
  "since": "2026-11-28T03:36:23Z",
  "until": "2026-12-05T03:36:23Z",
  "n": 1,
  "truncated": false,
  "desks": [
    {
      "desk": "builder",
      "cards": {
        "claimed": 4,
        "passed": 3,
        "still_claimed": 2,
        "passed_back": 1,
        "claim_to_pass_minutes": {
          "n": 3,
          "median": 60.0,
          "p90": 90.0
        },
        "eta": {
          "hit": 1,
          "missed": 1,
          "unset": 1,
          "hit_rate": 0.5
        }
      },
      "tw_runs": {
        "started": 5,
        "finished": 1,
        "failed": 3,
        "stale": 0,
        "cleared": 0,
        "still_running": 1,
        "failed_kinds": [
          {
            "kind": "usage",
            "runs": 2
          },
          {
            "kind": "git_fatal",
            "runs": 1
          }
        ]
      },
      "holds_now": 1,
      "letters_sent": 1,
      "cards_total": 4,
      "card_rows": [
        {
          "card": 1450,
          "roster": "the-mill",
          "need": "fix-login-error",
          "status": "shipped",
          "claimed_at": "2026-12-05T00:36:23Z",
          "passed_at": "2026-12-05T01:06:23Z",
          "claim_to_pass_minutes": 30.0,
          "eta_at": "2026-12-05T02:36:23Z",
          "eta_result": "hit",
          "passed_back": 0,
          "tw_runs": {
            "started": 2,
            "finished": 1,
            "failed": 1,
            "stale": 0,
            "cleared": 0,
            "still_running": 0,
            "run_minutes": 15.0,
            "bytes_in": 11,
            "bytes_out": 22
          }
        },
        {
          "card": 1451,
          "roster": "the-mill",
          "need": "add-retry",
          "status": "claimed",
          "claimed_at": "2026-12-04T03:36:23Z",
          "passed_at": null,
          "claim_to_pass_minutes": null,
          "eta_at": null,
          "eta_result": "open",
          "passed_back": 0,
          "tw_runs": {
            "started": 0,
            "finished": 0,
            "failed": 0,
            "stale": 0,
            "cleared": 0,
            "still_running": 0,
            "run_minutes": 0.0,
            "bytes_in": 0,
            "bytes_out": 0
          }
        }
      ],
      "live": {
        "reach": "offline",
        "alive": true,
        "running_runs": 1,
        "sessions": 0
      }
    }
  ]
}
```

A test reads the first json block under this heading and checks that its keys match a real response.
