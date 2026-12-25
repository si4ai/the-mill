"""Mail destination rows, letter lookups, stamps, and node links."""

from __future__ import annotations

from typing import Any
from agent_coord.const import CONST_DESK, CONST_ROSTER
from ..db import call, scalar, scalar_done

import agent_coord.server.records.mail as _mail


def to_put(
    cn,
    mail_id: int,
    project: str,
    dst: str,
    receipt: int = 0,
    dst_kind: str = CONST_DESK,
) -> list[dict]:
    """Add dest(s) onto an existing mail. A project or role dest expands to its members."""
    from agent_coord.server.records.name import pair

    _pk, project_b = pair(project, CONST_ROSTER)
    dst_type, dst_b = pair(dst, dst_kind or CONST_DESK)
    return call(
        cn,
        "mill_mail_to_put",
        [int(mail_id), project_b, dst_type, dst_b, int(receipt or 0)],
    )


def to_copied(cn, mail_id: int, desks) -> None:
    """#818 D1: mark these recipients copied (room members only) on one letter."""
    import json

    names = sorted({str(d or "").strip() for d in (desks or ()) if str(d or "").strip()})
    if names:
        call(cn, "mill_mail_to_copied", [int(mail_id), json.dumps(names)])


def letters_by_id(cn, mail_ids: list[int]) -> dict[int, dict]:
    """Letter rows for many ids. Same columns as letter_row. Missing ids omitted."""
    ids = _mail._mail_id_list(mail_ids)
    if not ids:
        return {}
    marks = ",".join(["%s"] * len(ids))
    cur = cn.cursor()
    try:
        cur.execute(
            "SELECT m.id, m.created, m.body, m.body_updated, srcn.name AS desk,"
            " saffn.name AS sender_roster, bun.name AS body_updater"
            " FROM mail m"
            " LEFT JOIN name srcn ON srcn.id = m.desk_id"
            " LEFT JOIN name saffn ON saffn.id = m.roster_id"
            " LEFT JOIN name bun ON bun.id = m.body_updater_id"
            " WHERE m.type = 'mail' AND m.id IN (" + marks + ")",
            tuple(ids),
        )
        cols = list(cur.column_names)
        out: dict[int, dict] = {}
        for tup in cur.fetchall():
            row = dict(zip(cols, tup))
            mid = int(row.get("id") or 0)
            if mid:
                out[mid] = row
        return out
    finally:
        cur.close()


def read_stamps(cn, mail_ids: list[int]) -> dict[int, Any]:
    """Card 1224: the body stamp each letter answered (mail.read_stamp), for the letters that store one."""
    ids = _mail._mail_id_list(mail_ids)
    if not ids:
        return {}
    marks = ",".join(["%s"] * len(ids))
    cur = cn.cursor()
    try:
        cur.execute(
            "SELECT id, read_stamp FROM mail WHERE type = 'mail' AND read_stamp IS NOT NULL"
            " AND id IN (" + marks + ")",
            tuple(ids),
        )
        return {int(a): b for a, b in cur.fetchall() or []}
    finally:
        cur.close()


def copied_ids(cn, desk: str, mail_ids: list[int]) -> set[int]:
    """Card 1224: of these letters, the ones this desk holds only as a copy (asked 0, no receipt)."""
    from agent_coord.server.records.name import bare, get as name_get

    ids = _mail._mail_id_list(mail_ids)
    did = name_get(cn, bare(desk, CONST_DESK), CONST_DESK) if desk else None
    if not ids or not did:
        return set()
    marks = ",".join(["%s"] * len(ids))
    cur = cn.cursor()
    try:
        cur.execute(
            "SELECT id FROM mail_to WHERE type = 'mail' AND desk_id = %s AND asked = 0 AND receipt = 0"
            " AND id IN (" + marks + ")",
            (int(did), *ids),
        )
        return {int(r[0]) for r in cur.fetchall() or []}
    finally:
        cur.close()


def letter_row(cn, mail_id: int) -> dict | None:
    """One letter row: id, created, desk (sender slug), sender_roster, body."""
    return _mail.letters_by_id(cn, [int(mail_id)]).get(int(mail_id))


def stamp_text(value) -> str:
    """Datetime as the public letter prints `created` (space, not T)."""
    if hasattr(value, "isoformat"):
        try:
            return value.isoformat(sep=" ")
        except TypeError:
            return value.isoformat()
    return str(value)


def text_at_stamp(cn, mail_id: int, stamp) -> str | None:
    """The letter text that stood at `stamp` (card 1276).

    `stamp` is `body_updated`, or `created` when the body was never replaced.
    A later replace copies that stamp into `activity_history.old_updated`.
    The history row wins. The live body is used only while
    IFNULL(body_updated, created) still equals `stamp`.
    """
    mid = int(mail_id or 0)
    if stamp is None or not mid:
        return None
    old = scalar_done(
        cn,
        "SELECT old_body FROM activity_history"
        " WHERE type = 'mail' AND activity_id = %s AND old_updated = %s",
        (mid, stamp),
    )
    if old is not None:
        return str(old)
    live = scalar_done(
        cn,
        "SELECT body FROM mail WHERE type = 'mail' AND id = %s"
        " AND IFNULL(body_updated, created) = %s",
        (mid, stamp),
    )
    if live is None:
        return None
    return str(live)


def tos_by_id(cn, mail_ids: list[int]) -> dict[int, list[dict]]:
    """Dest desks for many mail ids. Same row shape as to_list, ordered by desk slug."""
    ids = _mail._mail_id_list(mail_ids)
    if not ids:
        return {}
    marks = ",".join(["%s"] * len(ids))
    cur = cn.cursor()
    try:
        cur.execute(
            "SELECT t.id AS mail_id, t.desk_id, dn.name AS desk, NULL AS roster,"
            " t.receipt, t.opened, t.asked"
            " FROM mail_to t"
            " LEFT JOIN name dn ON dn.id = t.desk_id"
            " WHERE t.type = 'mail' AND t.id IN (" + marks + ")"
            " ORDER BY t.id, dn.name",
            tuple(ids),
        )
        cols = list(cur.column_names)
        out: dict[int, list[dict]] = {}
        for tup in cur.fetchall():
            row = dict(zip(cols, tup))
            mid = int(row.pop("mail_id") or 0)
            if not mid:
                continue
            out.setdefault(mid, []).append(row)
        return out
    finally:
        cur.close()


def to_list(cn, mail_id: int) -> list[dict]:
    """Dest desks for one mail: desk_id, desk slug, roster slug."""
    return list(_mail.tos_by_id(cn, [int(mail_id)]).get(int(mail_id), []))


def ids_for_desk(cn, mail_ids: list[int], desk: str) -> list[int]:
    """Ids this desk sent or was named on, in the given order.

    A room read hides every other letter (#191). Room membership is not enough.
    """
    who = _mail._stored(desk)
    ids = [int(i) for i in mail_ids if int(i or 0)]
    if not who or not ids:
        return []
    letters = _mail.letters_by_id(cn, ids)
    dests = _mail.tos_by_id(cn, ids)
    out: list[int] = []
    for mid in ids:
        letter = letters.get(mid)
        if letter and _mail._stored(letter.get("desk")) == who:
            out.append(mid)
            continue
        for row in dests.get(mid) or []:
            if _mail._stored(row.get("desk")) == who:
                out.append(mid)
                break
    return out


def to_node_put(cn, mail_id: int, who_id: int) -> dict:
    """mill add mail:ID WHO (#265): recipient on this letter and every letter under it."""
    rows = call(cn, "mill_mail_to_node_put", [int(mail_id), int(who_id)]) or [{}]
    return {k: int(v or 0) for k, v in rows[0].items()}


def to_node_delete(cn, mail_id: int, who_id: int) -> dict:
    """mill remove mail:ID WHO (#265): drop those recipient rows. Refuses an orphan letter."""
    rows = call(cn, "mill_mail_to_node_delete", [int(mail_id), int(who_id)]) or [{}]
    return {k: int(v or 0) for k, v in rows[0].items()}


def dest_count(cn, mail_id: int) -> int:
    n = scalar(
        cn,
        "SELECT COUNT(*) FROM mail_to WHERE type = 'mail' AND id = %s",
        (int(mail_id),),
    )
    return int(n or 0)
