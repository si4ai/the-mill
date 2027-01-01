"""Card 1109: per-desk scores for where the time goes, waiting, and the wake round trip.

Facts on display, not gates. Window: the last DAYS days (30, the tw rollup window).

Time share (doing.task.tw_share, doing.task.wait_share, doing.task.idle_share; whole percent):
  the desk's span runs from its first tw state change to its last in the window.
  tw time is the time any of the desk's runs is active; waiting time is the time a run is
  stalled (tw_wait) while no run is active; idle is the rest of the span (gaps between runs).
  Overlapping runs count once. Denominator: the span. Under two state changes nothing is written.
Waiting (doing.task.wait_ms, doing.task.wait_by_cause already written per run): waiting time in ms.
Wake round trip (wake.round_trip_ms): median ms from a wake lease ring (lease_live) to the first
  tw start that names that lease (card 1321 link). wake.taken_ms: median ms from queued to taken.
  wake.empty_share: percent of ended leases whose wake-done meta says wasted=1.
"""
from __future__ import annotations

import json
import statistics
from typing import Any

DAYS = 30


def _rows(cn, sql, args=()):
    cur = cn.cursor(dictionary=True)
    try:
        cur.execute(sql, args)
        return cur.fetchall()
    finally:
        cur.close()


def _meta(raw: Any) -> dict[str, Any]:
    if isinstance(raw, (str, bytes)):
        try:
            raw = json.loads(raw)
        except ValueError:
            return {}
    return raw if isinstance(raw, dict) else {}


def _merge(spans: list[tuple[float, float]]) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def _length(spans: list[tuple[float, float]]) -> float:
    return sum(b - a for a, b in spans)


def _minus(spans: list[tuple[float, float]], cut: list[tuple[float, float]]) -> float:
    total = 0.0
    for a, b in spans:
        left = b - a
        for c, d in cut:
            lo, hi = max(a, c), min(b, d)
            if hi > lo:
                left -= hi - lo
        total += max(0.0, left)
    return total


def time_shares(cn, desk_id: int, days: int = DAYS) -> dict[str, int] | None:
    from . import daily_buckets

    if 1 <= int(days) <= daily_buckets.MAX_BUCKET_DAYS:
        return daily_buckets.read_time_shares(cn, int(desk_id), days=int(days))
    rows = _rows(
        cn,
        "SELECT activity_id, at, from_state, to_state, reason FROM transition"
        " WHERE activity_type = 'doing' AND desk_id = %s AND reason <> 'tw_call'"
        " AND reason LIKE 'tw\\_%' AND at >= UTC_TIMESTAMP(6) - INTERVAL %s DAY"
        " ORDER BY activity_id, id",
        (int(desk_id), int(days)),
    )
    if len(rows) < 2:
        return None
    by_run: dict[int, list] = {}
    for r in rows:
        by_run.setdefault(int(r["activity_id"]), []).append(r)
    active: list[tuple[float, float]] = []
    waiting: list[tuple[float, float]] = []
    stamps = [r["at"].timestamp() for r in rows]
    for hops in by_run.values():
        for i, hop in enumerate(hops):
            state = str(hop["to_state"])
            if state not in ("active", "waiting"):
                continue
            start = hop["at"].timestamp()
            end = hops[i + 1]["at"].timestamp() if i + 1 < len(hops) else start
            if end > start:
                (active if state == "active" else waiting).append((start, end))
    span_start, span_end = min(stamps), max(stamps)
    span = span_end - span_start
    if span <= 0:
        return None
    act = _merge(active)
    wait = _merge(waiting)
    act_s = _length(act)
    wait_s = _minus(wait, act)
    idle_s = max(0.0, span - act_s - wait_s)
    pct = lambda x: int(round(100.0 * x / span))
    return {
        "tw_share": pct(act_s),
        "wait_share": pct(wait_s),
        "idle_share": pct(idle_s),
        "wait_ms": int(round(wait_s * 1000)),
    }


def wake_round_trip(cn, desk_id: int, days: int = DAYS) -> dict[str, int]:
    from . import daily_buckets

    if 1 <= int(days) <= daily_buckets.MAX_BUCKET_DAYS:
        return daily_buckets.read_wake_round_trip(cn, int(desk_id), days=int(days))
    out: dict[str, int] = {}
    rings = _rows(
        cn,
        "SELECT at, meta FROM transition WHERE activity_type = 'wake' AND desk_id = %s"
        " AND to_state = 'lease_live' AND at >= UTC_TIMESTAMP(6) - INTERVAL %s DAY",
        (int(desk_id), int(days)),
    )
    ring_at = {}
    for r in rings:
        lease = _meta(r["meta"]).get("lease")
        if isinstance(lease, str):
            ring_at[lease] = r["at"].timestamp()
    if ring_at:
        starts = _rows(
            cn,
            "SELECT at, meta FROM transition WHERE activity_type = 'doing' AND desk_id = %s"
            " AND reason = 'tw_start' AND at >= UTC_TIMESTAMP(6) - INTERVAL %s DAY ORDER BY id",
            (int(desk_id), int(days)),
        )
        first: dict[str, float] = {}
        for s in starts:
            lease = _meta(s["meta"]).get("lease")
            if isinstance(lease, str) and lease in ring_at and lease not in first:
                first[lease] = s["at"].timestamp()
        trips = [max(0.0, t - ring_at[k]) * 1000 for k, t in first.items()]
        if trips:
            out["round_trip_ms"] = int(round(statistics.median(trips)))
    taken = _rows(
        cn,
        "SELECT w.id, MIN(CASE WHEN t.reason = 'wake_queue' THEN t.at END) AS q,"
        " MIN(CASE WHEN t.to_state = 'taken' THEN t.at END) AS k"
        " FROM wake w JOIN transition t ON t.activity_type = 'wake' AND t.activity_id = w.id"
        " WHERE w.desk_id = %s AND w.created >= UTC_TIMESTAMP(6) - INTERVAL %s DAY GROUP BY w.id",
        (int(desk_id), int(days)),
    )
    takes = [(r["k"] - r["q"]).total_seconds() * 1000 for r in taken if r["q"] and r["k"]]
    if takes:
        out["taken_ms"] = int(round(statistics.median(takes)))
    ends = _rows(
        cn,
        "SELECT meta FROM transition WHERE activity_type = 'wake' AND desk_id = %s"
        " AND reason = 'wake_done' AND at >= UTC_TIMESTAMP(6) - INTERVAL %s DAY",
        (int(desk_id), int(days)),
    )
    if ends:
        wasted = sum(1 for e in ends if str(_meta(e["meta"]).get("wasted")) in ("1", "True", "true"))
        out["empty_share"] = int(round(100.0 * wasted / len(ends)))
    return out


def write_time_scores(cn, desk: str, desk_id: int) -> dict[str, int]:
    from agent_coord.server.records import score

    wrote: dict[str, int] = {}
    shares = time_shares(cn, desk_id)
    if shares:
        for k, v in shares.items():
            score.upsert(cn, "Office", desk, "doing.task." + k, str(v))
            wrote["doing.task." + k] = v
    for k, v in wake_round_trip(cn, desk_id).items():
        score.upsert(cn, "Office", desk, "wake." + k, str(v))
        wrote["wake." + k] = v
    return wrote
