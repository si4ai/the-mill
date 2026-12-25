"""Destination row JSON encoding and roster list grouping."""

from __future__ import annotations

from ..db import call

import agent_coord.server.records.mail as _mail


def dest_rows_json(value) -> list[dict]:
    """Parse a dests JSON array (mill_mail_list / mill_floor_part mail) into to_list-shape rows.

    Rows: desk_id, desk, roster (None), receipt. Ordered by desk name like tos_by_id.
    """
    import json

    if value is None:
        return []
    if isinstance(value, (bytes, bytearray)):
        value = value.decode("utf-8")
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return []
    out: list[dict] = []
    seen: set[str] = set()
    for d in value if isinstance(value, list) else []:
        if not isinstance(d, dict):
            continue
        desk = str(d.get("desk") or "")
        if not desk or desk in seen:
            continue
        seen.add(desk)
        out.append(
            {
                "desk_id": d.get("desk_id"),
                "desk": desk,
                "roster": None,
                "receipt": d.get("receipt"),
            }
        )
    out.sort(key=lambda r: str(r.get("desk") or ""))
    return out


def list_rosters(cn, names: list[str]) -> list[tuple[str, dict]]:
    """mill_mail_list for many projects/roles in one read: [(requested name, letter row)].

    Ids are resolved once (name.roster_ids), then one IN (...) read with the same
    row shape as mill_mail_list (one row per letter, dests JSON). Newest 500 letters per
    roster, like one mill_mail_list call each. Output follows the input name order,
    then id DESC. No names resolved -> [].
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
            "SELECT m.type, m.id, m.created, m.created AS updated, m.desk_id,"
            " m.roster_id AS sender_roster_id, m.roster_id AS roster_id, m.body,"
            " m.body_updated, bun.name AS body_updater,"
            " srcn.name AS desk, srcn.type AS desk_type,"
            " affn.name AS roster, affn.type AS roster_type,"
            " affn.name AS sender_roster, affn.type AS sender_roster_type,"
            " JSON_ARRAYAGG(JSON_OBJECT('desk_id', t.desk_id, 'desk', dstn.name,"
            " 'desk_type', dstn.type, 'receipt', t.receipt)) AS dests"
            " FROM (SELECT id FROM (SELECT id, ROW_NUMBER() OVER"
            " (PARTITION BY roster_id ORDER BY id DESC) AS rn"
            " FROM mail WHERE roster_id IN (" + marks + ")) x WHERE x.rn <= %s) s"
            " JOIN mail m ON m.id = s.id"
            " JOIN mail_to t ON t.type = 'mail' AND t.id = m.id"
            " LEFT JOIN name srcn ON srcn.id = m.desk_id"
            " LEFT JOIN name dstn ON dstn.id = t.desk_id"
            " LEFT JOIN name affn ON affn.id = m.roster_id"
            " LEFT JOIN name bun ON bun.id = m.body_updater_id"
            " GROUP BY m.type, m.id"
            " ORDER BY m.id DESC",
            (*ids, _mail.LIST_ROSTER_MAX),
        )
        rows = list(cur.fetchall())
    finally:
        cur.close()
    by_aff: dict[int, list[dict]] = {}
    for r in rows:
        by_aff.setdefault(int(r.get("roster_id") or 0), []).append(r)
    out: list[tuple[str, dict]] = []
    for name, aid in pairs:
        for r in by_aff.get(aid, []):
            out.append((name, r))
    return out


# mill_mail_list newest-letter cap (per roster for list_rosters).
LIST_ROSTER_MAX = 500


def group_list_rows(rows: list[dict]) -> list[tuple[dict, list[dict]]]:
    """Collapse mill_mail_list JOIN rows (one row per dest) into (letter, dest_rows).

    mill_mail_list already JOINs mail_to. Prefer this over N x to_list.
    Letter fields come from the first row per mail id; dest_rows match to_list shape
    (desk, roster, receipt) for public_mail_tos.
    """
    order: list[int] = []
    letters: dict[int, dict] = {}
    dests: dict[int, list[dict]] = {}
    seen_dst: dict[int, set[str]] = {}
    for r in rows or []:
        try:
            mid = int(r.get("id") or 0)
        except (TypeError, ValueError):
            continue
        if not mid:
            continue
        if mid not in letters:
            order.append(mid)
            letters[mid] = {
                "id": mid,
                "created": r.get("created") or r.get("updated") or r.get("lastUpdated"),
                "desk": r.get("desk"),
                "sender_roster": r.get("sender_roster"),
                "body": r.get("body") or "",
            }
            dests[mid] = []
            seen_dst[mid] = set()
        if "dests" in r:
            for d in _mail.dest_rows_json(r.get("dests")):
                if d["desk"] in seen_dst[mid]:
                    continue
                seen_dst[mid].add(d["desk"])
                d["opened"] = None
                dests[mid].append(d)
            continue
        desk = str(r.get("dst") or "")
        if not desk or desk in seen_dst[mid]:
            continue
        seen_dst[mid].add(desk)
        dests[mid].append(
            {
                "desk": desk,
                "roster": None,
                "receipt": r.get("receipt"),
                "opened": r.get("opened"),
                "desk_id": r.get("dst_id"),
            }
        )
    return [(letters[mid], dests[mid]) for mid in order]
