"""task caps, stale and offline desk sweeps, and task reconciliation."""

from __future__ import annotations

from typing import Any

from agent_coord.const import CONST_DESK
from agent_coord.helpers import tw_record

import agent_coord.server.records.doing as _doing
from ..db import call, rows_done


# Card 970 step 4: live (non-terminal) doing rows a desk may hold.
TASK_CAP = 8

_TASK_TERMINAL = ("finished", "failed", "stale", "cleared")

def live_tasks(cn, desk_id: int) -> int:
    """Count the desk's doing rows with no terminal transition."""
    cur = cn.cursor()
    try:
        cur.execute(
            "SELECT COUNT(*) FROM doing g WHERE g.desk_id=%s AND NOT EXISTS ("
            " SELECT 1 FROM transition t WHERE t.activity_type='doing' AND t.activity_id=g.id"
            " AND t.to_state IN (%s, %s, %s, %s)) FOR SHARE",
            (desk_id, *_doing._TASK_TERMINAL),
        )
        return int(cur.fetchone()[0])
    finally:
        cur.close()

# Card 1090 step 4: a live task row is stale once its desk has been offline
# (no connected seat) this long. A connected desk's rows are never stale, at
# any age. Swept only when a start would hit TASK_CAP (one tw_stale edge each).
STALE_AFTER_S = 24 * 3600

CAP_HINT_N = 3

# Offline since: seat.time_disconnect (mill_join_socket p_up=0, or a reset);
# a never-connected seat counts from seat.created. NULL while the seat is
# alive (the sp_floor_scope / seat_connected rule). Seat stamps use MILL_NOW().
_SEAT_OFFLINE_S = (
    "IF(j.time_connect IS NOT NULL AND (j.time_disconnect IS NULL"
    " OR j.time_connect >= j.time_disconnect), NULL,"
    " TIMESTAMPDIFF(SECOND, COALESCE(j.time_disconnect, j.created), MILL_NOW()))"
)

_TASK_LIVE = (
    "NOT EXISTS ("
    "SELECT 1 FROM transition e WHERE e.activity_type='doing' AND e.activity_id=g.id"
    " AND e.to_state IN (" + ", ".join(f"'{x}'" for x in _TASK_TERMINAL) + "))"
)

def _live_task_ages(cn, desk_id: int) -> list[dict[str, Any]]:
    """The desk's live doing rows, oldest latest hop first, with that hop's
    effective state (card 1098 compress: even n means back at from_state) and
    offline_s: seconds the desk has been offline, None while it is connected."""
    cur = cn.cursor(dictionary=True)
    try:
        cur.execute(
            "SELECT g.id, t.join_key,"
            " IF(MOD(t.n, 2) = 1, t.to_state, t.from_state) AS state,"
            " TIMESTAMPDIFF(SECOND, t.at, UTC_TIMESTAMP(6)) AS age_s,"
            f" {_doing._SEAT_OFFLINE_S} AS offline_s"
            " FROM doing g LEFT JOIN seat j ON j.desk_id = g.desk_id"
            " JOIN transition t ON t.id = ("
            "  SELECT MAX(l.id) FROM transition l"
            "   WHERE l.activity_type='doing' AND l.activity_id=g.id)"
            " WHERE g.desk_id=%s AND NOT EXISTS ("
            "  SELECT 1 FROM transition e WHERE e.activity_type='doing' AND e.activity_id=g.id"
            "   AND e.to_state IN (%s, %s, %s, %s))"
            " ORDER BY t.at, g.id FOR SHARE",
            (desk_id, *_doing._TASK_TERMINAL),
        )
        return list(cur.fetchall())
    finally:
        cur.close()

def sweep_stale_tasks(cn, desk_id: int) -> int:
    """Close the desk's live task rows once the desk is offline STALE_AFTER_S.

    Runs inside the caller's request tx, under the seat lock mill_doing_task
    took. Each swept row gets one tw_stale edge (meta cause=sweep, age_s,
    offline_s). A connected desk sweeps nothing.
    Returns how many rows it closed.
    """
    from agent_coord.server import transition as tr

    n = 0
    for r in _doing._live_task_ages(cn, desk_id):
        off = r["offline_s"]
        if off is None or int(off) < _doing.STALE_AFTER_S or r["state"] not in ("active", "waiting"):
            continue
        key = str(r["join_key"])
        tr.put(cn, activity_type=tr.ActivityType.doing, activity_id=int(r["id"]),
               from_state=tr.State(r["state"]), to_state=tr.State.stale,
               reason=tr.Reason.tw_stale, desk_id=desk_id, join_key=key,
               meta={"watch_id": key.split(":", 2)[-1], "cause": "sweep",
                     "age_s": int(r["age_s"]), "offline_s": int(off)})
        n += 1
    return n

def _lock_seat(cn, desk_id: int) -> None:
    """Take the desk's seat row lock (the same lock mill_doing_task takes)."""
    cur = cn.cursor()
    try:
        cur.execute("SELECT id FROM seat WHERE desk_id=%s FOR UPDATE", (desk_id,))
        cur.fetchall()
    finally:
        cur.close()

def sweep_offline_desks(cn) -> dict[str, int]:
    """Card 1090 timer sweep (score tick): sweep_stale_tasks for every desk
    offline >= STALE_AFTER_S that still holds live task rows. One request tx
    per desk under its seat lock; the offline test is re-read under the lock."""
    from agent_coord.server.records.db import request_tx

    cur = cn.cursor()
    try:
        cur.execute(
            "SELECT DISTINCT g.desk_id FROM doing g JOIN seat j ON j.desk_id = g.desk_id"
            f" WHERE {_doing._TASK_LIVE} AND {_doing._SEAT_OFFLINE_S} >= %s ORDER BY g.desk_id",
            (_doing.STALE_AFTER_S,),
        )
        desks = [int(r[0]) for r in cur.fetchall()]
    finally:
        cur.close()
    cn.commit()  # end the read snapshot before the per-desk txs
    swept = 0
    for desk_id in desks:
        def run(d=desk_id):
            _doing._lock_seat(cn, d)
            return _doing.sweep_stale_tasks(cn, d)
        swept += int(request_tx(cn, run) or 0)
    return {"desks": len(desks), "swept": swept}

RECONCILE_MAX = 256

def reconcile_tasks(cn, desk: str, live_ids: list[str]) -> dict[str, Any]:
    """Card 1090: connect's start-up report of the watch ids it believes live.

    Inside the caller's request tx. Closes every other live doing row of
    this desk only, through the crash path (tw_failed, meta cause=reconcile).
    Listed ids that are live are kept; unknown ids are ignored, never created.
    An empty list closes all of the desk's live rows. A repeat closes nothing.
    """
    from agent_coord.server.records.name import bare

    desk = bare(desk, CONST_DESK)
    cur = cn.cursor()
    try:
        cur.execute("SELECT id FROM name WHERE type='desk' AND name=%s", (desk,))
        got = cur.fetchone()
    finally:
        cur.close()
    keep = set(live_ids)
    closed: list[str] = []
    kept: list[str] = []
    if got:
        desk_id = int(got[0])
        _doing._lock_seat(cn, desk_id)
        for r in _doing._live_task_ages(cn, desk_id):
            wid = str(r["join_key"]).split(":", 2)[-1]
            if wid in keep:
                kept.append(wid)
                continue
            if r["state"] not in ("active", "waiting"):
                continue
            meta = {"watch_id": wid, "desk": desk, "kind": "crash", "cause": "reconcile"}
            if _doing.task_event(cn, desk, meta) == "wrote":
                closed.append(wid)
    return {"closed": closed, "kept": kept, "unknown_n": len(keep - set(kept))}

def _age(s: int) -> str:
    d, rest = divmod(max(0, int(s)), 86400)
    h, rest = divmod(rest, 3600)
    m, sec = divmod(rest, 60)
    if d:
        return f"{d}d{h}h"
    if h:
        return f"{h}h"
    return f"{m}m" if m else f"{sec}s"

def cap_msg(oldest: list[tuple[str, int]]) -> str:
    """The cap reply text: the plain line, then the oldest live watch ids."""
    msg = f"tw.event: desk already has {_doing.TASK_CAP} live tasks"
    if not oldest:
        return msg
    named = ", ".join(f"{w} ({_doing._age(a)})" for w, a in oldest[:_doing.CAP_HINT_N])
    return (f"{msg}; oldest: {named}; end one with kill PID, or it is swept"
            f" after the desk is offline {_doing._age(_doing.STALE_AFTER_S)}")

def cap_hint(cn, desk: str) -> str:
    """Read-only: the cap msg for this desk, naming its oldest live watch ids."""
    from agent_coord.server.records.name import bare

    cur = cn.cursor()
    try:
        cur.execute("SELECT id FROM name WHERE type='desk' AND name=%s",
                    (bare(desk, CONST_DESK),))
        got = cur.fetchone()
    finally:
        cur.close()
    if not got:
        return _doing.cap_msg([])
    oldest = [(str(r["join_key"]).split(":", 2)[-1], int(r["age_s"]))
              for r in _doing._live_task_ages(cn, int(got[0]))]
    return _doing.cap_msg(oldest)
