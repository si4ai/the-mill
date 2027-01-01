"""O(1) daily-bucket writes and O(30) daily-bucket reads in score_evidence.

Reuses the existing score (desk_id = 0, System seat) and score_evidence tables
with zero schema or index changes:
- Anchor rows live on desk_id = 0 with kpi names:
    rollup.cmd.<desk_id>   (command_rollup per desk)
    rollup.tok.<desk_id>   (token_rollup per desk)
    rollup.run.card        (run_rollup office-wide by card)
    rollup.run.pr          (run_rollup office-wide by pr)
    rollup.time.<desk_id>  (time_shares per desk)
    rollup.wake.<desk_id>  (wake_round_trip per desk)
  Because desk_id = 0 is never a member of any roster, these rows never appear
  in mill_score_select or mill_score_points.
- Daily buckets use UTC midnight timestamps (YYYY-MM-DD 00:00:00) and are
  automatically purged after 30 days by mill_score_evidence_purge.
- A sentinel row at timestamp 1970-01-01 00:00:00 (preserved forever by
  mill_score_evidence_purge) marks that one-time cold-start/upgrade backfill
  from the last 30 days of transition rows has completed for that score_id.
"""
from __future__ import annotations

import json
import statistics
from datetime import date, datetime, timedelta
from typing import Any, Callable

SENTINEL_TS = "1970-01-01 00:00:00"
MAX_BUCKET_DAYS = 30
WAKE_SAMPLE_CAP = 200
RUN_ROLLUP_KEYS = ("card", "pr")


def cmd_kpi(desk_id: int) -> str:
    return f"rollup.cmd.{int(desk_id)}"


def tok_kpi(desk_id: int) -> str:
    return f"rollup.tok.{int(desk_id)}"


def run_kpi(by: str) -> str:
    return f"rollup.run.{by}"


def time_kpi(desk_id: int) -> str:
    return f"rollup.time.{int(desk_id)}"


def wake_kpi(desk_id: int) -> str:
    return f"rollup.wake.{int(desk_id)}"


def _parse_json(raw: Any) -> dict[str, Any]:
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8", "replace")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return {}
    return raw if isinstance(raw, dict) else {}


def _nonneg_int(raw: Any) -> int | None:
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int) and raw >= 0:
        return raw
    return None


def _utc_now(cn) -> datetime:
    cur = cn.cursor()
    try:
        cur.execute("SELECT UTC_TIMESTAMP(6)")
        return cur.fetchone()[0]
    finally:
        cur.close()


def _day_key(at: datetime | date) -> tuple[str, str]:
    d = at.date() if isinstance(at, datetime) else at
    ds = d.strftime("%Y-%m-%d")
    return ds + " 00:00:00", ds


def _is_sentinel_ts(ts: Any) -> bool:
    if isinstance(ts, datetime):
        return ts.year == 1970 and ts.month == 1 and ts.day == 1
    return str(ts).startswith("1970-01-01")


def _ensure_score_id(cn, kpi: str) -> int | None:
    """Return the internal score id, or None when the row cannot be read.

    A cursor that returns no row (including test doubles) must not raise:
    rollup reads then behave as an empty window.
    """
    cur = cn.cursor(dictionary=True)
    try:
        cur.execute("SELECT id FROM score WHERE desk_id = 0 AND kpi = %s LIMIT 1", (kpi,))
        row = cur.fetchone()
        if isinstance(row, dict) and row.get("id") is not None:
            return int(row["id"])
        cur.execute(
            "INSERT IGNORE INTO score (updated, desk_id, kpi, meta)"
            " VALUES (UTC_TIMESTAMP(6), 0, %s, JSON_OBJECT('internal', 1))",
            (kpi,),
        )
        cur.execute("SELECT id FROM score WHERE desk_id = 0 AND kpi = %s LIMIT 1", (kpi,))
        row = cur.fetchone()
        if isinstance(row, dict) and row.get("id") is not None:
            return int(row["id"])
        return None
    finally:
        cur.close()


def _has_sentinel(cn, score_id: int) -> bool:
    cur = cn.cursor()
    try:
        cur.execute(
            "SELECT 1 FROM score_evidence WHERE score_id = %s AND `timestamp` = %s LIMIT 1",
            (int(score_id), SENTINEL_TS),
        )
        return cur.fetchone() is not None
    finally:
        cur.close()


def _write_sentinel(cn, score_id: int) -> None:
    cur = cn.cursor()
    try:
        cur.execute(
            "INSERT INTO score_evidence (score_id, `timestamp`, value, taken)"
            " VALUES (%s, %s, %s, NULL) AS new"
            " ON DUPLICATE KEY UPDATE value = new.value",
            (int(score_id), SENTINEL_TS, json.dumps({"v": 1, "backfilled": 1}, separators=(",", ":"))),
        )
    finally:
        cur.close()


def _upsert_day_doc(cn, score_id: int, day_ts: str, taken_date: str, doc: dict[str, Any]) -> None:
    cur = cn.cursor()
    try:
        cur.execute(
            "INSERT INTO score_evidence (score_id, `timestamp`, value, taken)"
            " VALUES (%s, %s, %s, %s) AS new"
            " ON DUPLICATE KEY UPDATE value = new.value, taken = new.taken",
            (int(score_id), day_ts, json.dumps(doc, separators=(",", ":")), taken_date),
        )
    finally:
        cur.close()


def _update_day_bucket(
    cn,
    score_id: int,
    at: datetime | date,
    mutator: Callable[[dict[str, Any]], None],
) -> None:
    day_ts, taken_date = _day_key(at)
    cur = cn.cursor(dictionary=True)
    try:
        cur.execute(
            "SELECT value FROM score_evidence WHERE score_id = %s AND `timestamp` = %s FOR UPDATE",
            (int(score_id), day_ts),
        )
        row = cur.fetchone()
        doc = _parse_json(row["value"]) if row else {}
        mutator(doc)
        cur.execute(
            "INSERT INTO score_evidence (score_id, `timestamp`, value, taken)"
            " VALUES (%s, %s, %s, %s) AS new"
            " ON DUPLICATE KEY UPDATE value = new.value, taken = new.taken",
            (int(score_id), day_ts, json.dumps(doc, separators=(",", ":")), taken_date),
        )
    finally:
        cur.close()


def _read_window(cn, score_id: int, days: int, now_utc: datetime) -> tuple[bool, list[dict[str, Any]]]:
    lo_day = (now_utc.date() - timedelta(days=int(days))).strftime("%Y-%m-%d 00:00:00")
    hi_day = now_utc.date().strftime("%Y-%m-%d 00:00:00")
    cur = cn.cursor(dictionary=True)
    try:
        cur.execute(
            "SELECT `timestamp`, value FROM score_evidence"
            " WHERE score_id = %s"
            "   AND (`timestamp` = %s OR (`timestamp` >= %s AND `timestamp` <= %s))",
            (int(score_id), SENTINEL_TS, lo_day, hi_day),
        )
        rows = cur.fetchall()
    finally:
        cur.close()
    has_sentinel = False
    docs: list[dict[str, Any]] = []
    for r in rows:
        if _is_sentinel_ts(r["timestamp"]):
            has_sentinel = True
        else:
            docs.append(_parse_json(r["value"]))
    return has_sentinel, docs


def _replace_backfill(cn, score_id: int, by_day: dict[date, dict[str, Any]]) -> None:
    """Replace daily buckets for score_id with backfilled docs and write the sentinel."""
    cur = cn.cursor()
    try:
        cur.execute(
            "DELETE FROM score_evidence WHERE score_id = %s AND `timestamp` >= '1970-01-02 00:00:00'",
            (int(score_id),),
        )
    finally:
        cur.close()
    for d, doc in by_day.items():
        day_ts, taken_date = _day_key(d)
        _upsert_day_doc(cn, score_id, day_ts, taken_date, doc)
    _write_sentinel(cn, score_id)


def invalidate_rollups(cn, desk_id: int | None = None) -> None:
    """Clear daily buckets and sentinels so the next read/write rebuilds from transition."""
    cur = cn.cursor()
    try:
        if desk_id is None:
            cur.execute(
                "DELETE e FROM score_evidence e JOIN score s ON s.id = e.score_id"
                " WHERE s.desk_id = 0 AND s.kpi LIKE 'rollup.%'"
            )
        else:
            kpis = (
                cmd_kpi(desk_id),
                tok_kpi(desk_id),
                time_kpi(desk_id),
                wake_kpi(desk_id),
                run_kpi("card"),
                run_kpi("pr"),
            )
            marks = ",".join(["%s"] * len(kpis))
            cur.execute(
                "DELETE e FROM score_evidence e JOIN score s ON s.id = e.score_id"
                " WHERE s.desk_id = 0 AND s.kpi IN (" + marks + ")",
                kpis,
            )
    finally:
        cur.close()


# ---------------------------------------------------------------------------
# 1. command_rollup (per desk, doing.task.ms_by_command)
# ---------------------------------------------------------------------------

def _backfill_command_rollup(cn, desk_id: int, score_id: int) -> None:
    from agent_coord.server.records.doing_errors import CMD_SQL

    cur = cn.cursor(dictionary=True)
    try:
        cur.execute(
            "SELECT DATE(s.at) AS day, " + CMD_SQL + " AS command, COUNT(*) AS runs,"
            " SUM(GREATEST(0, CAST(JSON_EXTRACT(e.meta, '$.ts_ms') AS SIGNED)"
            "  - CAST(JSON_EXTRACT(s.meta, '$.ts_ms') AS SIGNED))) AS ms"
            " FROM transition s JOIN transition e ON e.activity_type = 'doing' AND e.activity_id = s.activity_id"
            "  AND e.reason IN ('tw_finished', 'tw_failed')"
            " WHERE s.activity_type = 'doing' AND s.to_state = 'active' AND s.reason = 'tw_start'"
            "  AND s.desk_id = %s AND " + CMD_SQL + " IS NOT NULL"
            "  AND JSON_TYPE(JSON_EXTRACT(s.meta, '$.ts_ms')) IN ('INTEGER', 'UNSIGNED INTEGER')"
            "  AND JSON_TYPE(JSON_EXTRACT(e.meta, '$.ts_ms')) IN ('INTEGER', 'UNSIGNED INTEGER')"
            "  AND s.at >= DATE_SUB(DATE(UTC_TIMESTAMP(6)), INTERVAL %s DAY)"
            " GROUP BY day, command",
            (int(desk_id), MAX_BUCKET_DAYS),
        )
        rows = cur.fetchall()
    finally:
        cur.close()
    by_day: dict[date, dict[str, Any]] = {}
    for r in rows:
        d = r["day"]
        if isinstance(d, datetime):
            d = d.date()
        doc = by_day.setdefault(d, {"v": 1, "c": {}})
        doc["c"][str(r["command"])] = [int(r["runs"]), int(r["ms"] or 0)]
    _replace_backfill(cn, score_id, by_day)


def record_command_run(cn, desk_id: int, start_at: datetime, command: str, duration_ms: int) -> None:
    if not command:
        return
    score_id = _ensure_score_id(cn, cmd_kpi(desk_id))
    if score_id is None:
        return
    if not _has_sentinel(cn, score_id):
        _backfill_command_rollup(cn, desk_id, score_id)
        return

    dur = max(0, int(duration_ms))

    def _add(doc: dict[str, Any]) -> None:
        doc["v"] = 1
        cmds = doc.setdefault("c", {})
        prev = cmds.get(command)
        if isinstance(prev, list) and len(prev) == 2:
            cmds[command] = [int(prev[0]) + 1, int(prev[1]) + dur]
        else:
            cmds[command] = [1, dur]

    _update_day_bucket(cn, score_id, start_at, _add)


def read_command_rollup(cn, desk_id: int, days: int = 30, limit: int = 20) -> list[dict[str, Any]]:
    score_id = _ensure_score_id(cn, cmd_kpi(desk_id))
    if score_id is None:
        return []
    now_utc = _utc_now(cn)
    has_sentinel, docs = _read_window(cn, score_id, days, now_utc)
    if not has_sentinel:
        _backfill_command_rollup(cn, desk_id, score_id)
        _, docs = _read_window(cn, score_id, days, now_utc)
    totals: dict[str, list[int]] = {}
    for doc in docs:
        cmds = doc.get("c")
        if not isinstance(cmds, dict):
            continue
        for cmd, pair in cmds.items():
            if not (isinstance(pair, list) and len(pair) == 2):
                continue
            acc = totals.get(cmd)
            if acc is None:
                totals[cmd] = [int(pair[0]), int(pair[1])]
            else:
                acc[0] += int(pair[0])
                acc[1] += int(pair[1])
    ranked = sorted(totals.items(), key=lambda kv: (-kv[1][1], kv[0]))[: int(limit)]
    return [{"command": cmd, "runs": pair[0], "ms": pair[1]} for cmd, pair in ranked]


# ---------------------------------------------------------------------------
# 2. token_rollup (per desk, doing.task.tokens*)
# ---------------------------------------------------------------------------

def _classify_token_meta(meta: dict[str, Any]) -> tuple[int, int, int, int]:
    """Return (tokens, reported, na, missing) for one ended run terminal meta."""
    tok = meta.get("tokens")
    if isinstance(tok, int) and not isinstance(tok, bool) and tok >= 0:
        return tok, 1, 0, 0
    if isinstance(meta.get("tokens_na"), str):
        return 0, 0, 1, 0
    return 0, 0, 0, 1


def _backfill_token_rollup(cn, desk_id: int, score_id: int) -> None:
    cur = cn.cursor(dictionary=True)
    try:
        cur.execute(
            "SELECT e.activity_id, MIN(e.id) AS end_id FROM transition e"
            " WHERE e.activity_type = 'doing' AND e.desk_id = %s"
            " AND e.reason IN ('tw_finished', 'tw_failed')"
            " AND e.at >= DATE_SUB(DATE(UTC_TIMESTAMP(6)), INTERVAL %s DAY)"
            " GROUP BY e.activity_id",
            (int(desk_id), MAX_BUCKET_DAYS),
        )
        ends = [int(r["end_id"]) for r in cur.fetchall()]
        rows: list[dict[str, Any]] = []
        if ends:
            marks = ",".join(["%s"] * len(ends))
            cur.execute("SELECT DATE(at) AS day, meta FROM transition WHERE id IN (" + marks + ")", tuple(ends))
            rows = cur.fetchall()
    finally:
        cur.close()
    by_day: dict[date, dict[str, Any]] = {}
    for r in rows:
        d = r["day"]
        if isinstance(d, datetime):
            d = d.date()
        doc = by_day.setdefault(
            d, {"v": 1, "tokens": 0, "runs": 0, "reported": 0, "na": 0, "missing": 0}
        )
        tok, rep, na, miss = _classify_token_meta(_parse_json(r.get("meta")))
        doc["tokens"] += tok
        doc["runs"] += 1
        doc["reported"] += rep
        doc["na"] += na
        doc["missing"] += miss
    _replace_backfill(cn, score_id, by_day)


def record_token_run(cn, desk_id: int, end_at: datetime, meta: dict[str, Any]) -> None:
    score_id = _ensure_score_id(cn, tok_kpi(desk_id))
    if score_id is None:
        return
    if not _has_sentinel(cn, score_id):
        _backfill_token_rollup(cn, desk_id, score_id)
        return

    tok, rep, na, miss = _classify_token_meta(meta if isinstance(meta, dict) else {})

    def _add(doc: dict[str, Any]) -> None:
        doc["v"] = 1
        doc["tokens"] = int(doc.get("tokens", 0)) + tok
        doc["runs"] = int(doc.get("runs", 0)) + 1
        doc["reported"] = int(doc.get("reported", 0)) + rep
        doc["na"] = int(doc.get("na", 0)) + na
        doc["missing"] = int(doc.get("missing", 0)) + miss

    _update_day_bucket(cn, score_id, end_at, _add)


def read_token_rollup(cn, desk_id: int, days: int = 30) -> dict[str, int]:
    score_id = _ensure_score_id(cn, tok_kpi(desk_id))
    if score_id is None:
        return {"tokens": 0, "runs": 0, "reported": 0, "na": 0, "missing": 0}
    now_utc = _utc_now(cn)
    has_sentinel, docs = _read_window(cn, score_id, days, now_utc)
    if not has_sentinel:
        _backfill_token_rollup(cn, desk_id, score_id)
        _, docs = _read_window(cn, score_id, days, now_utc)
    out = {"tokens": 0, "runs": 0, "reported": 0, "na": 0, "missing": 0}
    for doc in docs:
        for k in out:
            out[k] += int(doc.get(k, 0))
    return out


# ---------------------------------------------------------------------------
# 3. run_rollup (office-wide, per card / per PR)
# ---------------------------------------------------------------------------

def _backfill_run_rollup(cn, by: str, score_id: int) -> None:
    path = "$." + by
    cur = cn.cursor(dictionary=True)
    try:
        cur.execute(
            "SELECT DATE(s.at) AS day, CAST(JSON_EXTRACT(s.meta, %s) AS UNSIGNED) AS k,"
            " COUNT(*) AS runs,"
            " COALESCE(SUM(CAST(JSON_EXTRACT(e.meta, '$.bytes_in') AS UNSIGNED)), 0) AS bytes_in,"
            " COALESCE(SUM(CAST(JSON_EXTRACT(e.meta, '$.bytes_out') AS UNSIGNED)), 0) AS bytes_out,"
            " COALESCE(SUM(TIMESTAMPDIFF(MICROSECOND, s.at, e.at)), 0) AS run_us"
            " FROM transition s"
            " LEFT JOIN transition e ON e.activity_type = 'doing' AND e.activity_id = s.activity_id"
            "  AND e.reason IN ('tw_finished', 'tw_failed')"
            " WHERE s.activity_type = 'doing' AND s.to_state = 'active' AND s.reason = 'tw_start'"
            "  AND JSON_TYPE(JSON_EXTRACT(s.meta, %s)) IN ('INTEGER', 'UNSIGNED INTEGER')"
            "  AND s.at >= DATE_SUB(DATE(UTC_TIMESTAMP(6)), INTERVAL %s DAY)"
            " GROUP BY day, k",
            (path, path, MAX_BUCKET_DAYS),
        )
        rows = cur.fetchall()
    finally:
        cur.close()
    by_day: dict[date, dict[str, Any]] = {}
    for r in rows:
        d = r["day"]
        if isinstance(d, datetime):
            d = d.date()
        doc = by_day.setdefault(d, {"v": 1, "k": {}})
        doc["k"][str(int(r["k"]))] = [
            int(r["runs"]),
            int(r["bytes_in"]),
            int(r["bytes_out"]),
            int(r["run_us"]),
        ]
    _replace_backfill(cn, score_id, by_day)


def _record_run_delta(
    cn,
    by: str,
    key_val: int,
    start_at: datetime,
    *,
    runs: int = 0,
    bytes_in: int = 0,
    bytes_out: int = 0,
    run_us: int = 0,
) -> None:
    score_id = _ensure_score_id(cn, run_kpi(by))
    if score_id is None:
        return
    if not _has_sentinel(cn, score_id):
        _backfill_run_rollup(cn, by, score_id)
        return

    ks = str(int(key_val))

    def _add(doc: dict[str, Any]) -> None:
        doc["v"] = 1
        items = doc.setdefault("k", {})
        prev = items.get(ks)
        if isinstance(prev, list) and len(prev) == 4:
            items[ks] = [
                int(prev[0]) + runs,
                int(prev[1]) + bytes_in,
                int(prev[2]) + bytes_out,
                int(prev[3]) + run_us,
            ]
        else:
            items[ks] = [runs, bytes_in, bytes_out, run_us]

    _update_day_bucket(cn, score_id, start_at, _add)


def record_run_start(cn, start_at: datetime, *, card: int | None = None, pr: int | None = None) -> None:
    c = _nonneg_int(card)
    if c is not None:
        _record_run_delta(cn, "card", c, start_at, runs=1)
    p = _nonneg_int(pr)
    if p is not None:
        _record_run_delta(cn, "pr", p, start_at, runs=1)


def record_run_end(
    cn,
    start_at: datetime,
    *,
    card: int | None = None,
    pr: int | None = None,
    bytes_in: int = 0,
    bytes_out: int = 0,
    run_us: int = 0,
) -> None:
    bi = max(0, int(bytes_in))
    bo = max(0, int(bytes_out))
    us = max(0, int(run_us))
    c = _nonneg_int(card)
    if c is not None:
        _record_run_delta(cn, "card", c, start_at, runs=0, bytes_in=bi, bytes_out=bo, run_us=us)
    p = _nonneg_int(pr)
    if p is not None:
        _record_run_delta(cn, "pr", p, start_at, runs=0, bytes_in=bi, bytes_out=bo, run_us=us)


def read_run_rollup(cn, by: str, days: int = 30, limit: int = 20) -> list[dict[str, Any]]:
    score_id = _ensure_score_id(cn, run_kpi(by))
    if score_id is None:
        return []
    now_utc = _utc_now(cn)
    has_sentinel, docs = _read_window(cn, score_id, days, now_utc)
    if not has_sentinel:
        _backfill_run_rollup(cn, by, score_id)
        _, docs = _read_window(cn, score_id, days, now_utc)
    totals: dict[int, list[int]] = {}
    for doc in docs:
        items = doc.get("k")
        if not isinstance(items, dict):
            continue
        for ks, vals in items.items():
            if not (isinstance(vals, list) and len(vals) == 4):
                continue
            try:
                ki = int(ks)
            except ValueError:
                continue
            acc = totals.get(ki)
            if acc is None:
                totals[ki] = [int(vals[0]), int(vals[1]), int(vals[2]), int(vals[3])]
            else:
                acc[0] += int(vals[0])
                acc[1] += int(vals[1])
                acc[2] += int(vals[2])
                acc[3] += int(vals[3])
    ranked = sorted(
        totals.items(),
        key=lambda kv: (-(kv[1][1] + kv[1][2]), -kv[1][0], kv[0]),
    )[: int(limit)]
    return [
        {
            by: ki,
            "runs": vals[0],
            "bytes_in": vals[1],
            "bytes_out": vals[2],
            "run_min": round(vals[3] / 60e6, 1),
        }
        for ki, vals in ranked
    ]


# ---------------------------------------------------------------------------
# 4. time_shares (per desk, doing.task.{tw_share,wait_share,idle_share,wait_ms})
# ---------------------------------------------------------------------------

def _merge_spans(spans: list[tuple[float, float]]) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def _span_length(spans: list[tuple[float, float]]) -> float:
    return sum(b - a for a, b in spans)


def _span_minus(spans: list[tuple[float, float]], cut: list[tuple[float, float]]) -> float:
    total = 0.0
    for a, b in spans:
        left = b - a
        for c, d in cut:
            lo, hi = max(a, c), min(b, d)
            if hi > lo:
                left -= hi - lo
        total += max(0.0, left)
    return total


def _backfill_time_shares(cn, desk_id: int, score_id: int) -> None:
    cur = cn.cursor(dictionary=True)
    try:
        cur.execute(
            "SELECT activity_id, at, from_state, to_state, reason FROM transition"
            " WHERE activity_type = 'doing' AND desk_id = %s AND reason <> 'tw_call'"
            " AND reason LIKE 'tw\\_%'"
            " AND at >= DATE_SUB(DATE(UTC_TIMESTAMP(6)), INTERVAL %s DAY)"
            " ORDER BY activity_id, id",
            (int(desk_id), MAX_BUCKET_DAYS),
        )
        rows = cur.fetchall()
    finally:
        cur.close()
    by_day_rows: dict[date, list[dict[str, Any]]] = {}
    for r in rows:
        d = r["at"].date() if isinstance(r["at"], datetime) else r["at"]
        by_day_rows.setdefault(d, []).append(r)
    by_day: dict[date, dict[str, Any]] = {}
    for d, drows in by_day_rows.items():
        by_run: dict[int, list[dict[str, Any]]] = {}
        stamps: list[float] = []
        for r in drows:
            by_run.setdefault(int(r["activity_id"]), []).append(r)
            stamps.append(r["at"].timestamp())
        active: list[tuple[float, float]] = []
        waiting: list[tuple[float, float]] = []
        for hops in by_run.values():
            for i, hop in enumerate(hops):
                state = str(hop["to_state"])
                if state not in ("active", "waiting"):
                    continue
                start = hop["at"].timestamp()
                end = hops[i + 1]["at"].timestamp() if i + 1 < len(hops) else start
                if end > start:
                    (active if state == "active" else waiting).append((start, end))
        act = _merge_spans(active)
        wait = _merge_spans(waiting)
        act_s = _span_length(act)
        wait_s = _span_minus(wait, act)
        by_day[d] = {
            "v": 1,
            "first_us": int(round(min(stamps) * 1_000_000)),
            "last_us": int(round(max(stamps) * 1_000_000)),
            "active_ms": int(round(act_s * 1000)),
            "wait_ms": int(round(wait_s * 1000)),
            "events_n": len(drows),
        }
    _replace_backfill(cn, score_id, by_day)


def record_time_run(cn, desk_id: int, end_at: datetime, events: list[dict[str, Any]]) -> None:
    filtered = [
        e for e in events
        if e.get("reason") != "tw_call" and str(e.get("reason") or "").startswith("tw_")
    ]
    if not filtered:
        return
    score_id = _ensure_score_id(cn, time_kpi(desk_id))
    if score_id is None:
        return
    if not _has_sentinel(cn, score_id):
        _backfill_time_shares(cn, desk_id, score_id)
        return

    stamps = [e["at"].timestamp() for e in filtered]
    first_us = int(round(min(stamps) * 1_000_000))
    last_us = int(round(max(stamps) * 1_000_000))
    act_s = 0.0
    wait_s = 0.0
    for i, hop in enumerate(filtered):
        state = str(hop["to_state"])
        if state not in ("active", "waiting"):
            continue
        if i + 1 < len(filtered):
            dur = max(0.0, filtered[i + 1]["at"].timestamp() - hop["at"].timestamp())
            if state == "active":
                act_s += dur
            else:
                wait_s += dur
    act_ms = int(round(act_s * 1000))
    wait_ms = int(round(wait_s * 1000))
    ev_n = len(filtered)

    def _add(doc: dict[str, Any]) -> None:
        doc["v"] = 1
        old_first = doc.get("first_us")
        old_last = doc.get("last_us")
        doc["first_us"] = min(int(old_first), first_us) if isinstance(old_first, int) else first_us
        doc["last_us"] = max(int(old_last), last_us) if isinstance(old_last, int) else last_us
        doc["active_ms"] = int(doc.get("active_ms", 0)) + act_ms
        doc["wait_ms"] = int(doc.get("wait_ms", 0)) + wait_ms
        doc["events_n"] = int(doc.get("events_n", 0)) + ev_n

    _update_day_bucket(cn, score_id, end_at, _add)


def read_time_shares(cn, desk_id: int, days: int = 30) -> dict[str, int] | None:
    score_id = _ensure_score_id(cn, time_kpi(desk_id))
    if score_id is None:
        return None
    now_utc = _utc_now(cn)
    has_sentinel, docs = _read_window(cn, score_id, days, now_utc)
    if not has_sentinel:
        _backfill_time_shares(cn, desk_id, score_id)
        _, docs = _read_window(cn, score_id, days, now_utc)
    events_n = sum(int(d.get("events_n", 0)) for d in docs)
    if events_n < 2:
        return None
    firsts = [int(d["first_us"]) for d in docs if isinstance(d.get("first_us"), int)]
    lasts = [int(d["last_us"]) for d in docs if isinstance(d.get("last_us"), int)]
    if not firsts or not lasts:
        return None
    span = (max(lasts) - min(firsts)) / 1e6
    if span <= 0:
        return None
    act_s = min(span, sum(int(d.get("active_ms", 0)) for d in docs) / 1000.0)
    wait_s = min(max(0.0, span - act_s), sum(int(d.get("wait_ms", 0)) for d in docs) / 1000.0)
    idle_s = max(0.0, span - act_s - wait_s)
    pct = lambda x: int(round(100.0 * x / span))
    return {
        "tw_share": pct(act_s),
        "wait_share": pct(wait_s),
        "idle_share": pct(idle_s),
        "wait_ms": int(round(wait_s * 1000)),
    }


# ---------------------------------------------------------------------------
# 5. wake_round_trip (per desk, wake.{round_trip_ms,taken_ms,empty_share})
# ---------------------------------------------------------------------------

def _append_capped(arr: list[int], val: int, cap: int = WAKE_SAMPLE_CAP) -> list[int]:
    arr.append(int(val))
    if len(arr) > cap:
        return arr[-cap:]
    return arr


def _backfill_wake_round_trip(cn, desk_id: int, score_id: int) -> None:
    cur = cn.cursor(dictionary=True)
    try:
        cur.execute(
            "SELECT at, meta FROM transition WHERE activity_type = 'wake' AND desk_id = %s"
            " AND to_state = 'lease_live'"
            " AND at >= DATE_SUB(DATE(UTC_TIMESTAMP(6)), INTERVAL %s DAY)",
            (int(desk_id), MAX_BUCKET_DAYS),
        )
        rings = cur.fetchall()
        ring_at: dict[str, float] = {}
        for r in rings:
            lease = _parse_json(r.get("meta")).get("lease")
            if isinstance(lease, str):
                ring_at[lease] = r["at"].timestamp()

        by_day: dict[date, dict[str, Any]] = {}

        def _day_doc(d: date) -> dict[str, Any]:
            return by_day.setdefault(d, {"v": 1, "done": 0, "wasted": 0, "rt": [], "tk": []})

        if ring_at:
            cur.execute(
                "SELECT at, meta FROM transition WHERE activity_type = 'doing' AND desk_id = %s"
                " AND reason = 'tw_start'"
                " AND at >= DATE_SUB(DATE(UTC_TIMESTAMP(6)), INTERVAL %s DAY) ORDER BY id",
                (int(desk_id), MAX_BUCKET_DAYS),
            )
            starts = cur.fetchall()
            first: dict[str, tuple[date, float]] = {}
            for s in starts:
                lease = _parse_json(s.get("meta")).get("lease")
                if isinstance(lease, str) and lease in ring_at and lease not in first:
                    d = s["at"].date() if isinstance(s["at"], datetime) else s["at"]
                    first[lease] = (d, s["at"].timestamp())
            for k, (d, t) in first.items():
                ms = int(round(max(0.0, t - ring_at[k]) * 1000))
                doc = _day_doc(d)
                doc["rt"] = _append_capped(doc["rt"], ms)

        cur.execute(
            "SELECT w.id, DATE(w.created) AS day,"
            " MIN(CASE WHEN t.reason = 'wake_queue' THEN t.at END) AS q,"
            " MIN(CASE WHEN t.to_state = 'taken' THEN t.at END) AS k"
            " FROM wake w JOIN transition t ON t.activity_type = 'wake' AND t.activity_id = w.id"
            " WHERE w.desk_id = %s"
            " AND w.created >= DATE_SUB(DATE(UTC_TIMESTAMP(6)), INTERVAL %s DAY) GROUP BY w.id, day",
            (int(desk_id), MAX_BUCKET_DAYS),
        )
        for r in cur.fetchall():
            if r["q"] and r["k"]:
                d = r["day"]
                if isinstance(d, datetime):
                    d = d.date()
                ms = int(round(max(0.0, (r["k"] - r["q"]).total_seconds() * 1000)))
                doc = _day_doc(d)
                doc["tk"] = _append_capped(doc["tk"], ms)

        cur.execute(
            "SELECT DATE(at) AS day, meta FROM transition WHERE activity_type = 'wake' AND desk_id = %s"
            " AND reason = 'wake_done'"
            " AND at >= DATE_SUB(DATE(UTC_TIMESTAMP(6)), INTERVAL %s DAY)",
            (int(desk_id), MAX_BUCKET_DAYS),
        )
        for e in cur.fetchall():
            d = e["day"]
            if isinstance(d, datetime):
                d = d.date()
            doc = _day_doc(d)
            doc["done"] += 1
            if str(_parse_json(e.get("meta")).get("wasted")) in ("1", "True", "true"):
                doc["wasted"] += 1
    finally:
        cur.close()
    _replace_backfill(cn, score_id, by_day)


def record_wake_start(cn, desk_id: int, start_at: datetime, lease: str) -> None:
    if not isinstance(lease, str) or not lease:
        return
    score_id = _ensure_score_id(cn, wake_kpi(desk_id))
    if score_id is None:
        return
    if not _has_sentinel(cn, score_id):
        _backfill_wake_round_trip(cn, desk_id, score_id)
        return

    cur = cn.cursor(dictionary=True)
    try:
        cur.execute(
            "SELECT at FROM transition WHERE activity_type = 'wake' AND desk_id = %s"
            " AND join_key = %s AND to_state = 'lease_live' ORDER BY id DESC LIMIT 1",
            (int(desk_id), f"lease:{lease}"),
        )
        ring = cur.fetchone()
    finally:
        cur.close()
    if not ring or not ring.get("at"):
        return
    rt_ms = int(round(max(0.0, (start_at - ring["at"]).total_seconds() * 1000)))

    def _add(doc: dict[str, Any]) -> None:
        doc["v"] = 1
        doc.setdefault("done", 0)
        doc.setdefault("wasted", 0)
        doc.setdefault("tk", [])
        seen = doc.setdefault("seen", [])
        if lease in seen:
            return
        seen.append(lease)
        if len(seen) > WAKE_SAMPLE_CAP:
            doc["seen"] = seen[-WAKE_SAMPLE_CAP:]
        doc["rt"] = _append_capped(list(doc.get("rt") or []), rt_ms)

    _update_day_bucket(cn, score_id, start_at, _add)


def record_wake_done(cn, desk_id: int, wasted: bool) -> None:
    score_id = _ensure_score_id(cn, wake_kpi(desk_id))
    if score_id is None:
        return
    if not _has_sentinel(cn, score_id):
        _backfill_wake_round_trip(cn, desk_id, score_id)
        return

    now_utc = _utc_now(cn)

    def _add(doc: dict[str, Any]) -> None:
        doc["v"] = 1
        doc["done"] = int(doc.get("done", 0)) + 1
        doc["wasted"] = int(doc.get("wasted", 0)) + (1 if wasted else 0)
        doc.setdefault("rt", [])
        doc.setdefault("tk", [])

    _update_day_bucket(cn, score_id, now_utc, _add)


def record_wake_taken(cn, desk_id: int, samples_ms: list[int]) -> None:
    if not samples_ms:
        return
    score_id = _ensure_score_id(cn, wake_kpi(desk_id))
    if score_id is None:
        return
    if not _has_sentinel(cn, score_id):
        _backfill_wake_round_trip(cn, desk_id, score_id)
        return

    now_utc = _utc_now(cn)

    def _add(doc: dict[str, Any]) -> None:
        doc["v"] = 1
        doc.setdefault("done", 0)
        doc.setdefault("wasted", 0)
        doc.setdefault("rt", [])
        tk = list(doc.get("tk") or [])
        for ms in samples_ms:
            tk = _append_capped(tk, max(0, int(ms)))
        doc["tk"] = tk

    _update_day_bucket(cn, score_id, now_utc, _add)


def read_wake_round_trip(cn, desk_id: int, days: int = 30) -> dict[str, int]:
    score_id = _ensure_score_id(cn, wake_kpi(desk_id))
    if score_id is None:
        return {}
    now_utc = _utc_now(cn)
    has_sentinel, docs = _read_window(cn, score_id, days, now_utc)
    if not has_sentinel:
        _backfill_wake_round_trip(cn, desk_id, score_id)
        _, docs = _read_window(cn, score_id, days, now_utc)
    out: dict[str, int] = {}
    rt: list[int] = []
    tk: list[int] = []
    done = 0
    wasted = 0
    for doc in docs:
        done += int(doc.get("done", 0))
        wasted += int(doc.get("wasted", 0))
        for x in doc.get("rt") or ():
            if isinstance(x, (int, float)):
                rt.append(int(x))
        for x in doc.get("tk") or ():
            if isinstance(x, (int, float)):
                tk.append(int(x))
    if rt:
        out["round_trip_ms"] = int(round(statistics.median(rt)))
    if tk:
        out["taken_ms"] = int(round(statistics.median(tk)))
    if done > 0:
        out["empty_share"] = int(round(100.0 * wasted / done))
    return out
