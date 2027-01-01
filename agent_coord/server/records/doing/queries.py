"""current and historical doing queries and live desk doing views."""

from __future__ import annotations

from typing import Any

from agent_coord.const import CONST_DESK
from agent_coord.helpers import tw_record

import agent_coord.server.records.doing as _doing
from ..db import call, rows_done
from .sweeps import _SEAT_OFFLINE_S, _TASK_LIVE


def now(cn, desk: str = "", roster: str = "", all_desks: bool = False) -> list[dict[str, Any]]:
    from agent_coord.server.records.name import bare

    rows = _doing.call(
        cn,
        "mill_doing_now",
        [bare(desk, CONST_DESK) if desk else "", roster or "", 1 if all_desks else 0],
    ) or []
    return rows

def history(
    cn,
    desk: str = "",
    since: str | None = None,
    page: int = 1,
    size: int = 50,
    on_type: str = "",
    on_id: int | None = None,
) -> list[dict[str, Any]]:
    """Past doings (tw runs), newest first; on_type/on_id keep one item (a card's runs and its moves)."""
    from agent_coord.server.records.name import bare

    return _doing.call(
        cn,
        "mill_doing_history",
        [bare(desk, CONST_DESK) if desk else "", since, int(page), int(size),
         on_type or "", int(on_id) if on_type and on_id is not None else None],
    ) or []

# Card 1090 step 4 health fact: offline desks still holding live tw rows.
# Read-only, no params; glance runs it through its own _q.
OFFLINE_TASKS_SQL = (
    f"SELECT n.name, {_SEAT_OFFLINE_S} AS offline_s, COUNT(*) AS live_n"
    " FROM doing g JOIN seat j ON j.desk_id = g.desk_id"
    " JOIN name n ON n.id = g.desk_id AND n.type = 'desk'"
    f" WHERE {_TASK_LIVE}"
    " GROUP BY n.name, j.time_connect, j.time_disconnect, j.created"
    f" HAVING offline_s IS NOT NULL ORDER BY offline_s DESC, n.name"
    " /* glance:tw-offline */"
)

def offline_tasks(rows) -> list[dict[str, Any]]:
    """Shape OFFLINE_TASKS_SQL rows: a fact per desk, never a gate."""
    out = []
    for name, off, live in rows or []:
        try:
            off_s, live_n = max(0, int(off)), int(live)
        except (TypeError, ValueError):
            continue
        out.append({"desk": str(name or ""), "offline_s": off_s, "offline": _doing._age(off_s),
                    "live_n": live_n, "sweepable": off_s >= _doing.STALE_AFTER_S})
    return out

DOINGS_CAP = 20

def _utc_iso(at: Any, off: int = 0) -> str | None:
    """A UTC DATETIME as ISO UTC with Z. doing.created is on the book clock and is converted to UTC in SQL
    first, so a stamp from the other side of a DST change reads right. transition.at is already UTC (card 1008)
    and is read as it is (card 1509)."""
    if at is None:
        return None
    from datetime import datetime, timedelta

    if not isinstance(at, datetime):
        at = datetime.fromisoformat(str(at))
    return (at + timedelta(seconds=off)).isoformat(timespec="seconds") + "Z"

def live_doings(cn, desks: list[str]) -> dict[str, dict[str, Any]]:
    """Card 1207 (wall-ui shape, 2026-11-13): each desk's live doings (tw runs with no terminal transition),
    newest created first, at most DOINGS_CAP, plus n, the true count of those live runs (not the nested-run
    count from run_tree). A row: id, created (ISO UTC), text, state (its latest transition's to_state, or
    'started' when it has none yet), state_at (ISO UTC of that transition, else created), card (the id tw --card put on the start hop,
    else None; card 1596), watch_id (the run id, or None before the first transition), and
    parent_watch_id (the nesting parent, or None). A tw_call row (card 1223) is a descendant's mill call,
    not a state, so it never moves state_at."""
    out: dict[str, dict[str, Any]] = {str(d): {"n": 0, "doings": []} for d in desks}
    if not desks:
        return out
    live = ("NOT EXISTS (SELECT 1 FROM transition ended WHERE ended.activity_type='doing'"
            " AND ended.activity_id=g.id AND ended.to_state IN (%s, %s, %s, %s))")
    rows = _doing.rows_done(cn, """
        SELECT d.name AS desk, x.id, x.created_utc, x.text, x.state, x.state_at, x.n,
               x.join_key, x.parent_watch_id, x.card
          FROM name d
          JOIN LATERAL (
            SELECT g.id, g.created, g.text, t.to_state AS state,
                   t.at AS state_at,  -- transition.at is already UTC (card 1008); only doing.created is on the book clock (card 1509)
                   IFNULL(CONVERT_TZ(g.created, @@session.time_zone, '+00:00'),
                          g.created + INTERVAL TIMESTAMPDIFF(SECOND, NOW(6), UTC_TIMESTAMP(6)) SECOND) AS created_utc,
                   COUNT(*) OVER () AS n,
                   (SELECT s.join_key FROM transition s FORCE INDEX (idx_type_id_at)
                     WHERE s.activity_type='doing' AND s.activity_id=g.id
                     ORDER BY s.id LIMIT 1) AS join_key,
                   (SELECT JSON_UNQUOTE(JSON_EXTRACT(s.meta, '$.parent_watch_id'))
                      FROM transition s FORCE INDEX (idx_type_id_at)
                     WHERE s.activity_type='doing' AND s.activity_id=g.id AND s.reason='tw_start'
                       AND JSON_TYPE(JSON_EXTRACT(s.meta, '$.parent_watch_id'))='STRING'
                     ORDER BY s.id LIMIT 1) AS parent_watch_id,
                   (SELECT JSON_UNQUOTE(JSON_EXTRACT(s.meta, '$.card'))
                      FROM transition s FORCE INDEX (idx_type_id_at)
                     WHERE s.activity_type='doing' AND s.activity_id=g.id AND s.reason='tw_start'
                       AND JSON_TYPE(JSON_EXTRACT(s.meta, '$.card'))='INTEGER'
                     ORDER BY s.id LIMIT 1) AS card
              FROM doing g
              LEFT JOIN transition t ON t.id=(
                SELECT latest.id FROM transition latest FORCE INDEX (idx_type_id_at)
                 WHERE latest.activity_type='doing' AND latest.activity_id=g.id
                   AND latest.reason <> 'tw_call'
                 ORDER BY latest.id DESC LIMIT 1)
             WHERE g.desk_id=d.id AND """ + live + """
             ORDER BY g.created DESC, g.id DESC
          ) x ON TRUE
         WHERE d.type='desk' AND d.name IN (""" + ",".join(["%s"] * len(desks)) + """)
         ORDER BY d.name, x.created DESC, x.id DESC""",
        (*_doing._TASK_TERMINAL, *desks),
    )
    for r in rows:
        slot = out.setdefault(str(r["desk"]), {"n": 0, "doings": []})
        slot["n"] = int(r.get("n") or 0)
        if len(slot["doings"]) >= _doing.DOINGS_CAP:
            continue
        created = _doing._utc_iso(r.get("created_utc"))
        watch = _doing._watch_from_join(str(r["desk"]), r.get("join_key"))
        parent_raw = r.get("parent_watch_id")
        if isinstance(parent_raw, bytes):
            parent_raw = parent_raw.decode("utf-8", "replace")
        parent = parent_raw.strip() if isinstance(parent_raw, str) else ""
        slot["doings"].append({
            "id": int(r["id"]),
            "created": created,
            "text": str(r.get("text") or ""),
            "state": str(r.get("state") or "started"),
            "state_at": _doing._utc_iso(r.get("state_at")) if r.get("state_at") is not None else created,
            # Card 1596: the card tw --card put on the start hop (None when the run named none).
            "card": _doing._int_or_none(_doing._json_int(r.get("card"))),
            "watch_id": watch,
            "parent_watch_id": parent if parent and parent != watch else None,
        })
    return out
