"""Room participant read state and room cast helpers."""

from __future__ import annotations

from agent_coord.const import CONST_MAIL
from ..db import scalar_done
from ..db import commit as _db_commit

import agent_coord.server.records.mail as _mail


class RoomRead:
    """One read of a letter's room per request (perf: one tree read, not 3 to 7).

    crumb(mid) gives the same crumbs as tree_crumbs, nodes the same list as
    room_mail_nodes, tree_id the same id as room_tree_id. Off-tree letter: no tree,
    nodes [], crumbs {}.
    """

    def __init__(self, cn, mail_id: int):
        from agent_coord.server.records import tree as rec_tree

        self.mail_id = int(mail_id)
        self.crumbs = _mail.tree_crumbs(cn, self.mail_id)
        self.tree = str(self.crumbs.get("tree") or "") if self.crumbs else ""
        self.tree_id: int | None = None
        self.nodes: list[dict] = []
        self._crumb_by: dict[int, dict] = {}
        if not self.tree:
            return
        rows = rec_tree.select(cn, self.tree) or []
        seen: set[int] = set()
        stack: list[dict] = []
        for n in rows:
            if self.tree_id is None and n.get("name_id") is not None:
                self.tree_id = int(n.get("name_id") or 0) or None
            lft, rgt = int(n.get("lft") or 0), int(n.get("rgt") or 0)
            # Rows come in lft order, so the stack holds exactly this node's ancestors
            # once every node that closed before it (rgt < this rgt) is popped.
            while stack and int(stack[-1]["rgt"]) < rgt:
                stack.pop()
            row = {
                "tree": str(n.get("tree") or self.tree),
                "anc_type": str(n.get("type") or ""),
                "anc_id": int(n.get("id") or 0),
                "lft": lft,
                "rgt": rgt,
            }
            stack.append(row)
            if row["anc_type"] != CONST_MAIL:
                continue
            nid = row["anc_id"]
            if not nid or nid in seen:
                continue
            seen.add(nid)
            self.nodes.append({"id": nid, "lft": lft, "rgt": rgt})
            crumb = _mail._mail_crumb(list(stack), nid)
            if crumb:
                self._crumb_by[nid] = crumb
        if self.tree_id is None:
            self.tree_id = _mail.room_tree_id(cn, self.mail_id)

    def crumbs_for(self, cn, mail_ids: list[int]) -> dict[int, dict]:
        """Crumbs for these ids: from the one tree read; a letter off this room by query."""
        ids = _mail._mail_id_list(mail_ids)
        out = {i: self._crumb_by[i] for i in ids if i in self._crumb_by}
        rest = [i for i in ids if i not in out]
        if rest:
            out.update(_mail.tree_crumbs_batch(cn, rest))
        return out

    def ids(self) -> list[int]:
        return [int(n["id"]) for n in self.nodes] or [self.mail_id]


def room_participants(cn, mail_id: int, room: "RoomRead | None" = None) -> set[str]:
    """Desk names that sent or received (mail_to) any letter on this mail's room.

    Room = the TREE the mail sits on (named via send --room, or opened by reply).
    Off-tree mail => that one letter's sender U mail_tos (plain thread rule).
    Joining a room = mill add mail:ID WHO at a letter of it; you are then a dest.
    Names only (no bodies, no sort); pass room to reuse this request's tree read.
    """
    mid = int(mail_id)
    r = room if room is not None else _mail.RoomRead(cn, mid)
    ids = [int(n["id"]) for n in r.nodes]
    if mid not in ids:
        ids.append(mid)
    out: set[str] = set()
    for sender, dests in _mail.room_cast_by_id(cn, ids).values():
        if sender:
            out.add(sender)
        out.update(d for d in dests if d)
    return out


def room_participant(cn, mail_id: int, desk: str, room: "RoomRead | None" = None) -> bool:
    """Did this desk send or receive any letter on this mail's room? One EXISTS read.

    Same rule as `desk in room_participants(...)`: off-tree mail is that one letter.
    """
    who = _mail._stored(desk)
    if not who:
        return False
    r = room if room is not None else _mail.RoomRead(cn, int(mail_id))
    # Resolve the desk first, then drive from its own letters (mail.idx_desk,
    # mail_to.idx_desk) and probe the tree primary key: a desk that is not in the
    # room costs its own rows only, not the whole room.
    cur = cn.cursor()
    try:
        cur.execute("SELECT id FROM name WHERE name = %s", (who,))
        dids = [int(x[0]) for x in cur.fetchall() if x and x[0]]
    finally:
        cur.close()
    if not dids:
        try:
            _db_commit(cn)  # #818: not inside a request transaction
        except Exception:
            pass
        return False
    marks = ",".join(["%s"] * len(dids))
    if r.tree_id:
        sql = (
            "SELECT 1 FROM mail_to t FORCE INDEX (idx_desk)"
            " JOIN tree x ON x.name_id = %s AND x.type = 'mail' AND x.id = t.id"
            " WHERE t.type = 'mail' AND t.desk_id IN (" + marks + ")"
            " UNION ALL "
            "SELECT 1 FROM mail m FORCE INDEX (idx_desk)"
            " JOIN tree x ON x.name_id = %s AND x.type = 'mail' AND x.id = m.id"
            " WHERE m.type = 'mail' AND m.desk_id IN (" + marks + ")"
            " UNION ALL "
        )
        args: tuple = (int(r.tree_id), *dids, int(r.tree_id), *dids)
    else:
        sql, args = "", ()
    sql += (
        "SELECT 1 FROM mail m WHERE m.type = 'mail' AND m.id = %s"
        " AND m.desk_id IN (" + marks + ")"
        " UNION ALL "
        "SELECT 1 FROM mail_to t WHERE t.type = 'mail' AND t.id = %s"
        " AND t.desk_id IN (" + marks + ")"
        " LIMIT 1"
    )
    args = args + (int(mail_id), *dids, int(mail_id), *dids)
    return scalar_done(cn, sql, args) is not None


def room_cast_by_id(cn, mail_ids: list[int]) -> dict[int, tuple[str, list[str]]]:
    """(sender name, recipient names) per letter. Names only: no bodies, no sort."""
    ids = _mail._mail_id_list(mail_ids)
    if not ids:
        return {}
    marks = ",".join(["%s"] * len(ids))
    cur = cn.cursor()
    try:
        cur.execute(
            "SELECT m.id, s.name, 0 FROM mail m LEFT JOIN name s ON s.id = m.desk_id"
            " WHERE m.type = 'mail' AND m.id IN (" + marks + ")"
            " UNION ALL "
            "SELECT t.id, d.name, 1 FROM mail_to t LEFT JOIN name d ON d.id = t.desk_id"
            " WHERE t.type = 'mail' AND t.id IN (" + marks + ")",
            tuple(ids) + tuple(ids),
        )
        out: dict[int, tuple[str, list[str]]] = {}
        for mid, nm, is_dest in cur.fetchall():
            mid = int(mid or 0)
            if not mid:
                continue
            sender, dests = out.get(mid, ("", []))
            if int(is_dest or 0):
                dests.append(_mail._stored(nm or ""))
            else:
                sender = _mail._stored(nm or "")
            out[mid] = (sender, dests)
        return out
    finally:
        cur.close()
