"""SCORE - KPI Last/Target. Update = presence type=score."""

from __future__ import annotations

from agent_coord.const import CONST_DESK, CONST_ROSTER
from .db import call
from agent_coord.helpers.ident import iso6


def _snap(cn, desk_b: str, kpi: str) -> dict | None:
    """The score (desk, kpi) as the transition log sees it, or None when it does not exist (card 1454)."""
    cur = cn.cursor()
    try:
        cur.execute(
            "SELECT s.id, a.deleted IS NOT NULL,"
            " EXISTS (SELECT 1 FROM score_point p WHERE p.score_id = s.id),"
            " JSON_UNQUOTE(JSON_EXTRACT(s.meta, '$.target')), s.desk_id,"
            " IFNULL(JSON_UNQUOTE(JSON_EXTRACT(s.meta, '$.reading')), '')"
            " FROM score s LEFT JOIN activity a ON a.type = 'score' AND a.id = s.id"
            " WHERE s.kpi = %s AND s.desk_id = (SELECT id FROM name WHERE type = 'desk' AND name = %s) LIMIT 1",
            (kpi, desk_b),
        )
        row = cur.fetchone()
    finally:
        cur.close()
    if not row:
        return None
    return {"id": int(row[0]), "retired": bool(row[1]), "points": bool(row[2]), "target": row[3], "desk": int(row[4]), "reading": str(row[5] or "")}


def _snap_by_id(cn, score_id: int) -> dict | None:
    cur = cn.cursor()
    try:
        cur.execute("SELECT desk_id, kpi FROM score WHERE id = %s", (score_id,))
        row = cur.fetchone()
        if not row:
            return None
        cur.execute("SELECT name FROM name WHERE id = %s", (int(row[0]),))
        who = cur.fetchone()
    finally:
        cur.close()
    return _snap(cn, str(who[0]), str(row[1])) if who else None


def _state(snap: dict | None) -> str:
    if snap is None:
        return "none"
    if snap["retired"]:
        return "retired"
    # A reading counts as live even when no numeric score_point row exists
    # (doing.task.last_run stores "active"/"finished" in meta.reading only).
    return "live" if snap["points"] or snap.get("reading") else "defined"


def _log_change(cn, before: dict | None, after: dict | None) -> None:
    """Write the one transition row a score write caused (card 1454). Best effort: a log failure never fails the write.

    none -> defined (score_define); defined -> live, first point (score_point); retired -> defined|live
    (score_revive); live -> live when the target changed (score_retarget); defined|live -> retired
    (score_retire). A point on a live score is not logged here: a tick writes one per KPI per pass.
    """
    try:
        from agent_coord.server import transition as tr
        from agent_coord.server.transition_enums import ActivityType, Reason, State

        was, now = _state(before), _state(after)
        if after is None or was == "none" and now == "live":
            return  # a brand-new score that starts with a point is logged by its writer (doing.py last_run)
        reason = None
        if was == "none" and now == "defined":
            reason = Reason.score_define
        elif was == "defined" and now == "live":
            reason = Reason.score_point
        elif was == "retired" and now in ("defined", "live"):
            reason = Reason.score_revive
        elif was == "live" and now == "live" and (before or {}).get("target") != after["target"]:
            reason = Reason.score_retarget
        elif was in ("defined", "live") and now == "retired":
            reason = Reason.score_retire
        if reason is None:
            return
        tr.put(
            cn,
            activity_type=ActivityType.score,
            activity_id=after["id"],
            from_state=State(was),
            to_state=State(now),
            reason=reason,
            desk_id=after["desk"],
            role="actor",
        )
    except Exception:
        return


def upsert(
    cn,
    project: str,
    desk: str,
    kpi: str,
    value: str = "",
    target: str = "",
    note: str = "",
) -> list[dict]:
    from agent_coord.server.records.name import bare

    before = _snap(cn, bare(desk, CONST_DESK), kpi)
    rows = call(
        cn,
        "mill_score_upsert",
        [bare(project, CONST_ROSTER), bare(desk, CONST_DESK), kpi, value, target, note],
    )
    _log_change(cn, before, _snap(cn, bare(desk, CONST_DESK), kpi))
    return rows


def admin_upsert(cn, kpi: str, value: str = "", target: str = "", note: str = "", desk: str = "") -> list[dict]:
    """One desk's score. A call with no desk writes nothing."""
    from agent_coord.server.records.name import bare

    desk_b = bare(desk, CONST_DESK) if desk else ""
    if not desk_b:
        return []
    before = _snap(cn, desk_b, kpi)
    rows = call(cn, "mill_score_admin_upsert", [desk_b, kpi, value, target, note])
    _log_change(cn, before, _snap(cn, desk_b, kpi))
    return rows


def delete(cn, score_id: int, desk: str) -> list[dict]:
    """Soft-delete: mill_score_delete(p_id, p_desk) keeps the card and stamps activity.deleted."""
    from agent_coord.server.records.name import bare
    from agent_coord.helpers.errors import CoordError

    desk_b = bare(desk, CONST_DESK) if desk else ""
    if not desk_b:
        raise CoordError("score delete: desk required")
    before = _snap_by_id(cn, int(score_id))
    rows = call(cn, "mill_score_delete", [score_id, desk_b])
    _log_change(cn, before, _snap_by_id(cn, int(score_id)))
    return rows


def select_rosters(cn, names: list[str]) -> list[tuple[str, dict]]:
    """mill_score_select for many projects/roles in one read: [(requested name, score row)].

    Ids resolved once (name.roster_ids), then one IN (...) read with the
    mill_score_select row shape. Input name order, then updated DESC. None resolved -> [].
    """
    from agent_coord.server.records.name import roster_ids

    pairs = roster_ids(cn, names)
    if not pairs:
        return []
    ids = [aid for _n, aid in pairs]
    marks = ",".join(["%s"] * len(ids))
    cur = cn.cursor(dictionary=True)
    try:
        cur.execute(
            "SELECT s.type, s.id, s.created, s.updated, s.desk_id, m.name_id AS roster_id, s.kpi,"
            " CAST(lp.value AS CHAR) AS value,"
            " JSON_UNQUOTE(JSON_EXTRACT(s.meta, '$.target')) AS target, lp.note AS note,"
            " dn.name AS desk, dn.type AS desk_type, an.name AS roster, an.type AS roster_type"
            " FROM score s"
            " JOIN member m ON m.desk_id = s.desk_id"
            " LEFT JOIN name dn ON dn.id = s.desk_id"
            " LEFT JOIN name an ON an.id = m.name_id"
            " LEFT JOIN score_point lp ON lp.id = ("
            "   SELECT p2.id FROM score_point p2 WHERE p2.score_id = s.id"
            "   ORDER BY p2.created DESC, p2.id DESC LIMIT 1)"
            " WHERE m.name_id IN (" + marks + ")"
            # card 1258: a retired or deleted score is off the Wall, as in mill_score_points.
            " AND NOT EXISTS (SELECT 1 FROM activity ra"
            "  WHERE ra.type = 'score' AND ra.id = s.id AND ra.deleted IS NOT NULL)"
            " ORDER BY s.updated DESC",
            tuple(ids),
        )
        rows = list(cur.fetchall())
    finally:
        cur.close()
    by_aff: dict[int, list[dict]] = {}
    for r in rows:
        by_aff.setdefault(int(r.get("roster_id") or 0), []).append(r)
    return [(name, r) for name, aid in pairs for r in by_aff.get(aid, [])]


# Card 1098: each tw start, exit or crash writes one score transition on the
# desk's doing.task.last_run row; its meta carries phase and the run's dwells.
_RUN_META = ("phase", "watch_id", "end_reason", "exit_code", "cause", "dwell_active_ms", "dwell_waiting_ms")
_RUN_LAST = {"start": "active", "finished": "finished", "failed": "failed"}


def runs(cn, roster: str, phase: str = "") -> list[dict]:
    """tw runs on one roster from doing.task.last_run score transitions, newest first.

    Each row: id, desk, phase, last_run, at (naive book clock), the dwell and end
    fields the meta holds (a missing field is left out, never 0). phase narrows
    the rows when set. Read-only: one SELECT on score, transition and name.
    """
    import json

    # Resolve the roster once: MILL_NAME_GET inside WHERE runs per member row.
    # A name the book does not hold is NULL, and name_id = NULL matches no row.
    from .db import scalar

    roster_id = scalar(cn, "SELECT MILL_NAME_GET('roster', %s)", (roster,))
    if roster_id is None:
        return []
    cur = cn.cursor(dictionary=True)
    try:
        cur.execute(
            "SELECT t.id, t.meta, dn.name AS desk,"
            " IFNULL(CONVERT_TZ(t.at, '+00:00', @@session.time_zone),"
            " t.at + INTERVAL TIMESTAMPDIFF(SECOND, UTC_TIMESTAMP(6), NOW(6)) SECOND) AS at"
            " FROM score s"
            " JOIN transition t ON t.activity_type = 'score' AND t.activity_id = s.id"
            " LEFT JOIN name dn ON dn.id = s.desk_id"
            " WHERE s.desk_id IN (SELECT desk_id FROM member WHERE name_id = %s)"
            " AND s.kpi = 'doing.task.last_run'"
            " ORDER BY t.at DESC, t.id DESC",
            (int(roster_id),),
        )
        raw = list(cur.fetchall())
    finally:
        cur.close()
    out: list[dict] = []
    for r in raw:
        meta = r.get("meta")
        if isinstance(meta, (bytes, bytearray)):
            meta = meta.decode()
        if isinstance(meta, str):
            try:
                meta = json.loads(meta)
            except json.JSONDecodeError:
                meta = None
        if not isinstance(meta, dict):
            meta = {}
        run_phase = str(meta.get("phase") or "")
        if phase and run_phase != phase:
            continue
        row: dict = {
            "id": r.get("id"),
            "desk": str(r.get("desk") or "").strip(),
            "phase": run_phase,
            "last_run": _RUN_LAST.get(run_phase, ""),
            "at": iso6(r.get("at")),
        }
        for key in _RUN_META[1:]:
            if meta.get(key) is not None:
                row[key] = meta[key]
        out.append(row)
    return out


def select(cn, project: str) -> list[dict]:
    from agent_coord.server.records.name import roster_name

    return call(cn, "mill_score_select", [roster_name(project) if project else ""])


def point_add(
    cn,
    project: str,
    desk: str,
    kpi: str,
    value: float,
    *,
    target: str | None = None,
    note: str = "",
    better: str | None = None,
    unit: str | None = None,
    at: str | None = None,
) -> list[dict]:
    """#288: one numeric point on the roster's series (mill_score_point_add); at = --at (#308)."""
    from agent_coord.helpers.errors import CoordError
    from agent_coord.server import score_series as ss
    from agent_coord.server.records.name import bare

    if len(note) > ss.NOTE_MAX:
        raise CoordError(
            f"score: --note is {len(note)} characters; the most is {ss.NOTE_MAX}, one line; nothing stored"
        )
    return call(
        cn,
        "mill_score_point_add",
        [bare(project, CONST_ROSTER), bare(desk, CONST_DESK), kpi, float(value), target, note, better, unit, at],
    )


def define(
    cn,
    project: str,
    desk: str,
    kpi: str,
    *,
    target: str | None = None,
    better: str | None = None,
    unit: str | None = None,
) -> list[dict]:
    """#306: set target, better or unit without a point (mill_score_define)."""
    from agent_coord.server.records.name import bare

    return call(
        cn,
        "mill_score_define",
        [bare(project, CONST_ROSTER), bare(desk, CONST_DESK), kpi, target, better, unit],
    )


def retire(cn, project: str, desk: str, kpi: str, *, admin: bool = False) -> list[dict]:
    """#302: soft-delete the score a read of kpi returns (mill_score_retire). Points stay."""
    from agent_coord.server.records.name import bare

    return call(
        cn,
        "mill_score_retire",
        [bare(project, CONST_ROSTER), bare(desk, CONST_DESK), kpi, 1 if admin else 0],
    )


def points(cn, project: str, kpi: str = "", limit: int = 10) -> list[dict]:
    """#288 step 1: one score and its newest points, or every score on the roster (kpi '')."""
    from agent_coord.server.records.name import bare

    return call(cn, "mill_score_points", [bare(project, CONST_ROSTER), kpi, int(limit)])


def cards_day_evidence(cn, project: str, when=None) -> dict | None:
    """Today's day rollup for the roster's cards score (card 955), or None."""
    from datetime import datetime

    from agent_coord.server.records.name import bare

    if cn is None:
        return None
    roster = bare(project, CONST_ROSTER)
    day = (when or datetime.now()).strftime("%Y-%m-%d 00:00:00")
    cur = cn.cursor(dictionary=True)
    try:
        cur.execute(
            "SELECT e.value FROM score s"
            " JOIN member m ON m.desk_id = s.desk_id"
            " JOIN name r ON r.id = m.name_id AND r.name = %s"
            " JOIN score_evidence e ON e.score_id = s.id AND e.`timestamp` = %s"
            " WHERE s.kpi = 'cards' LIMIT 1",
            (roster, day),
        )
        row = cur.fetchone()
    finally:
        cur.close()
    if not row:
        return None
    import json

    value = row.get("value")
    if isinstance(value, (bytes, bytearray)):
        value = value.decode()
    if isinstance(value, str):
        return json.loads(value)
    return value if isinstance(value, dict) else None


def system_commands_today(cn, desk: str, when=None) -> int | None:
    """Commands-used today for a desk from the system score evidence (card 955)."""
    from datetime import datetime

    from agent_coord.server.records.name import bare

    if cn is None:
        return None
    d = bare(desk, CONST_DESK) if desk else ""
    if not d:
        return None
    day = (when or datetime.now()).strftime("%Y-%m-%d 00:00:00")
    cur = cn.cursor(dictionary=True)
    try:
        cur.execute(
            "SELECT e.value FROM score s"
            " JOIN name n ON n.id = s.desk_id AND n.name = %s"
            " JOIN score_evidence e ON e.score_id = s.id AND e.`timestamp` = %s"
            " WHERE s.kpi = 'system' LIMIT 1",
            (d, day),
        )
        row = cur.fetchone()
    finally:
        cur.close()
    if not row:
        return None
    import json

    value = row.get("value")
    if isinstance(value, (bytes, bytearray)):
        value = value.decode()
    if isinstance(value, str):
        value = json.loads(value)
    if not isinstance(value, dict):
        return None
    try:
        return int(value.get("n") or 0)
    except (TypeError, ValueError):
        return None
