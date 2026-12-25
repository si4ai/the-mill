"""Mail and room tree breadcrumb queries."""

from __future__ import annotations

from agent_coord.const import CONST_MAIL

import agent_coord.server.records.mail as _mail


def _mail_id_list(mail_ids: list[int]) -> list[int]:
    """Distinct positive mail ids, input order kept."""
    ids: list[int] = []
    seen: set[int] = set()
    for raw in mail_ids or []:
        try:
            mid = int(raw)
        except (TypeError, ValueError):
            continue
        if mid and mid not in seen:
            seen.add(mid)
            ids.append(mid)
    return ids


def _mail_crumb(packed: list[dict], mid: int) -> dict:
    """Room root is the outermost mail card. A non-mail ancestor is not the room."""
    mail_anc = [r for r in packed if str(r.get("anc_type") or "") == "mail"]
    if not mail_anc:
        return {}
    root = mail_anc[0]
    self_row = mail_anc[-1]
    parent = mail_anc[-2] if len(mail_anc) >= 2 else None
    out = {
        "tree": str(root.get("tree") or ""),
        "root_id": int(root.get("anc_id") or 0),
        "root_type": "mail",
    }
    if parent and int(parent.get("anc_id") or 0) != int(self_row.get("anc_id") or 0):
        out["parent_id"] = int(parent.get("anc_id") or 0)
        out["parent_type"] = "mail"
    elif len(mail_anc) == 1:
        out["root_id"] = int(mid)
        out["root_type"] = "mail"
    return out


def _room_crumb(packed: list[dict], mid: int) -> dict:
    """Card 1259: the crumb from one tree. A letter may sit on several trees (a room and
    a todo plan); mixing their ancestors lost the parent. Rows carry tree_id. The room is
    the lowest tree id whose outermost node is mail, else the lowest tree id with a crumb."""
    by_tree: dict[int, list[dict]] = {}
    for row in packed:
        by_tree.setdefault(int(row.get("tree_id") or 0), []).append(row)
    first: dict = {}
    for tid in sorted(by_tree):
        rows = sorted(by_tree[tid], key=lambda r: int(r.get("lft") or 0))
        crumb = _mail._mail_crumb(rows, mid)
        if not crumb:
            continue
        if str(rows[0].get("anc_type") or "") == "mail":
            return crumb
        if not first:
            first = crumb
    return first


_CRUMB_SQL = (
    "SELECT node.id AS mail_id, node.name_id AS tree_id, n.name AS tree, n.type AS tree_type,"
    " anc.type AS anc_type, anc.id AS anc_id, anc.lft"
    " FROM tree AS node"
    " JOIN name n ON n.id = node.name_id"
    " JOIN tree AS anc"
    "   ON anc.name_id = node.name_id"
    "  AND anc.lft <= node.lft AND anc.rgt >= node.rgt"
)


def tree_crumbs_batch(cn, mail_ids: list[int]) -> dict[int, dict]:
    """Batch tree_crumbs for many mail ids (one query). Missing ids -> omitted."""
    ids = _mail._mail_id_list(mail_ids)
    if not ids:
        return {}
    marks = ",".join(["%s"] * len(ids))
    cur = cn.cursor()
    try:
        cur.execute(
            _mail._CRUMB_SQL + " WHERE node.type = 'mail' AND node.id IN (" + marks + ")"
            " ORDER BY node.id, node.name_id, anc.lft",
            tuple(ids),
        )
        cols = list(cur.column_names)
        by_mail: dict[int, list[dict]] = {}
        for tup in cur.fetchall():
            row = dict(zip(cols, tup))
            mid = int(row.get("mail_id") or 0)
            if not mid:
                continue
            by_mail.setdefault(mid, []).append(row)
    finally:
        cur.close()
    out: dict[int, dict] = {}
    for mid, packed in by_mail.items():
        crumb = _mail._room_crumb(packed, mid)
        if crumb:
            out[mid] = crumb
    return out


def tree_crumbs(cn, mail_id: int) -> dict:
    """parent_id / root_id / tree name for a mail node (empty if not on a plan)."""
    return _mail.tree_crumbs_batch(cn, [int(mail_id)]).get(int(mail_id), {})


def room_tree_id(cn, mail_id: int) -> int | None:
    """tree.name_id of this letter's room, or None for an off-tree letter."""
    crumbs = _mail.tree_crumbs(cn, int(mail_id))
    name = str(crumbs.get("tree") or "") if crumbs else ""
    if not name:
        return None
    cur = cn.cursor()
    try:
        cur.execute("SELECT id FROM name WHERE type = 'tree' AND name = %s LIMIT 1", (name,))
        row = cur.fetchone()
    finally:
        cur.close()
    return int(row[0]) if row and row[0] else None


def room_mail_nodes(cn, mail_id: int) -> list[dict]:
    """Mail nodes on this mail's room TREE in nested-set order: {id, lft, rgt}.

    Off-tree mail => [] (caller treats the letter as a room of one).
    """
    from agent_coord.server.records import tree as rec_tree

    crumbs = _mail.tree_crumbs(cn, int(mail_id))
    tree_name = str(crumbs.get("tree") or "") if crumbs else ""
    out: list[dict] = []
    seen: set[int] = set()
    if not tree_name:
        return out
    for n in rec_tree.select(cn, tree_name) or []:
        if str(n.get("type") or "") != CONST_MAIL:
            continue
        nid = int(n.get("id") or 0)
        if not nid or nid in seen:
            continue
        seen.add(nid)
        out.append({"id": nid, "lft": int(n.get("lft") or 0), "rgt": int(n.get("rgt") or 0)})
    return out
