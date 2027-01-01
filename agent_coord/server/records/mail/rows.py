"""Core mail row insert, delete, get, select, inbox, and project listing."""

from __future__ import annotations

from agent_coord.const import CONST_DESK
from ..db import call, edge_refused, rows_done


def _stored(value) -> str:
    return str(value or "").strip()


def insert(
    cn,
    project: str,
    desk: str,
    dst: str,
    body: str,
    receipt: int = 0,
    dst_kind: str = CONST_DESK,
    read_stamp=None,
) -> list[dict]:
    from agent_coord.server.records.name import roster_name, pair

    project_b = roster_name(project)
    _dk, desk_b = pair(desk, CONST_DESK)
    dst_type, dst_b = pair(dst, dst_kind or CONST_DESK)
    return call(
        cn,
        "mill_mail_insert",
        [project_b, desk_b, dst_type, dst_b, body, int(receipt or 0), read_stamp],
    )


def delete(cn, mail_id: int, desk: str) -> list[dict]:
    from agent_coord.server.records.name import bare

    rows = call(cn, "mill_mail_delete", [mail_id, bare(desk, CONST_DESK)])
    edge_refused(cn, "mill_mail_delete")
    return rows


def get(cn, mail_id: int) -> list[dict]:
    return call(cn, "mill_mail_get", [mail_id])


def select(cn, desk: str) -> list[dict]:
    """Desk inbox, every project. The procedure takes the desk only (#201)."""
    from agent_coord.server.records.name import bare

    return call(
        cn,
        "mill_mail_select",
        [bare(desk, CONST_DESK) if desk else ""],
    )


def inbox(
    cn,
    desk: str,
    *,
    all_mail: bool = False,
    limit: int = 100,
    label_sets: list[list[int]] | None = None,
    label_any: bool = False,
) -> list[dict]:
    """Inbox page cut in SQL. Unread: newest `limit` unread, newest first (card 846).
    all_mail: newest `limit` letters, newest first. Same rows as select().

    Card 1260: label_sets (label name ids, one list per asked label) narrows the letters
    before the page is cut: every list must hit, or with label_any at least one. [] is
    no match. mill_mail_inbox's columns and order, as a plain read with a WHERE (F23)."""
    from agent_coord.server.records.name import bare

    lim = max(1, int(limit or 100))
    who = bare(desk, CONST_DESK) if desk else ""
    if label_sets is None:
        return call(cn, "mill_mail_inbox", [who, 1 if all_mail else 0, lim])
    sets = [[int(i) for i in ids] for ids in label_sets]
    if not sets or (not label_any and any(not ids for ids in sets)) or not any(sets):
        return []

    def _hit(ids: list[int]) -> tuple[str, list[int]]:
        marks = ",".join(["%s"] * len(ids))
        return (
            "EXISTS (SELECT 1 FROM label l WHERE l.type = 'mail' AND l.id = mt.id"
            " AND l.name_id IN (" + marks + "))",
            ids,
        )

    if label_any:
        clause, args = _hit(sorted({i for ids in sets for i in ids}))
    else:
        parts = [_hit(ids) for ids in sets]
        clause = " AND ".join(p for p, _a in parts)
        args = [i for _p, a in parts for i in a]
    sql = (
        "SELECT m.type, m.id, m.created, m.created AS updated, m.desk_id,"
        " m.roster_id AS sender_roster_id,"
        " m.roster_id AS roster_id, t.desk_id AS dst_id, m.body,"
        " t.receipt AS receipt, t.opened AS opened,"
        " m.body_updated, bun.name AS body_updater,"
        " srcn.name AS desk, srcn.type AS desk_type, dstn.name AS dst, dstn.type AS dst_type,"
        " affn.name AS roster, affn.type AS roster_type,"
        " affn.name AS sender_roster, affn.type AS sender_roster_type"
        " FROM (SELECT mt.id, mt.desk_id, mt.receipt, mt.opened FROM mail_to mt"
        "  WHERE mt.type = 'mail' AND mt.desk_id = %s"
        + ("" if all_mail else " AND mt.opened IS NULL")
        + " AND " + clause +
        "  ORDER BY mt.id DESC LIMIT %s) t"
        " JOIN mail m ON m.type = 'mail' AND m.id = t.id"
        " LEFT JOIN name srcn ON srcn.id = m.desk_id"
        " LEFT JOIN name dstn ON dstn.id = t.desk_id"
        " LEFT JOIN name affn ON affn.id = m.roster_id"
        " LEFT JOIN name bun ON bun.id = m.body_updater_id"
        " ORDER BY t.id DESC"
    )
    # Resolve the desk once: MILL_NAME_GET inside WHERE runs per row and keeps
    # MySQL off the mail_to desk index. A name the book does not hold is NULL,
    # and desk_id = NULL matches no row.
    from ..db import scalar

    desk_id = scalar(cn, "SELECT MILL_NAME_GET('desk', %s)", (who,))
    if desk_id is None:
        return []
    return rows_done(cn, sql, (int(desk_id), *args, lim))


def list_project(cn, project: str) -> list[dict]:
    from agent_coord.server.records.name import roster_name

    return call(cn, "mill_mail_list", [roster_name(project) if project else ""])
