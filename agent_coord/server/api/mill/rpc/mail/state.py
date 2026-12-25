# -*- coding: utf-8 -*-
"""mail mark, delete, restore, purge, and rooms commands."""
from __future__ import annotations

from typing import Any

from agent_coord.const import (
    CONST_DESK,
    CONST_MAIL,
    CONST_ROSTER,
)
from agent_coord.helpers.errors import CoordError
from agent_coord.helpers.ident import desk as desk_stem
from agent_coord.server.book import Book

import agent_coord.server.api.mill.rpc as _rpc
from ..rosters import _connect_roster, _live_dest_kind, _next, _stored


def _mark_ids(body: dict[str, Any]) -> list[int]:
    raw = body.get("ids")
    if isinstance(raw, int):
        raw = [raw]
    elif isinstance(raw, str):
        raw = [part for part in raw.replace(",", " ").split() if part]
    if not isinstance(raw, list) or not raw:
        one = body.get("mail_id") if body.get("mail_id") is not None else body.get("id")
        raw = [one] if one not in (None, "") else []
    if not raw:
        raise CoordError("mark: at least one mail id")
    ids: list[int] = []
    for item in raw:
        try:
            n = int(item)
        except (TypeError, ValueError) as e:
            raise CoordError("mark: mail id required") from e
        if n <= 0:
            raise CoordError("mark: mail id required")
        ids.append(n)
    return ids

def _h_mark(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    """Mark letters handled for this desk. A fetch does not do this (#195)."""
    from agent_coord.server.records import mail as rec_mail
    from agent_coord.server.records import opened as rec_opened

    if not owner:
        raise CoordError("mark: owner required")
    if "state" in body:
        raise CoordError("mark: --state is not a flag")
    ids = _mark_ids(body)
    who = _stored(owner)
    for mid in ids:
        if not rec_mail.get(c._cn, mid):
            raise CoordError(_next("mark: no such mail %s" % mid, "mill trail mail:%s" % mid))
        dests = rec_mail.to_list(c._cn, mid)
        if who not in {_stored(row.get("desk") or "") for row in dests}:
            raise CoordError("mark: mail %s is not in this desk's mailbox" % mid)
    # Card 1451: a letter this desk already read is handled -> handled, not unread -> handled again.
    already = rec_opened.read_ids(c._cn, ids, who)
    for mid in ids:
        rec_opened.insert(c._cn, mid, who)
    try:
        from agent_coord.server import mail_activity as ma

        did = ma.desk_id_for(c._cn, who) or 0
        for mid in ids:
            ma.emit_mark(c._cn, mail_id=int(mid), desk_id=int(did), was_read=int(mid) in already)
            already.add(int(mid))
    except Exception:
        pass
    # Card 1098 item 5b: auto wake-done when the lease's letters are all picked up.
    try:
        from agent_coord.server.records.db import after_commit

        desk = who

        def _auto():
            try:
                from agent_coord.server import wake as wake_mod

                wake_mod.auto_done(c._cn, desk, command="mark")
            except Exception:
                pass

        after_commit(c._cn, _auto)
    except Exception:
        pass
    return {"ok": True, "state": "handled", "ids": ids}

def _h_delete(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    """Card 1241: mill delete NAME empties a roster, label, or tree and stamps trashed."""
    from agent_coord.server.records import name as rec_name

    kind = str(body.get("name_type") or "").strip().lower()
    raw = str(body.get("slug") or body.get("name") or "").strip()
    if not raw:
        raise CoordError("delete: mill delete NAME")
    return rec_name.trash(c._cn, raw, kind, by=owner or "")

def _h_restore(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    """Card 1241: mill restore NAME clears trashed and does not put the contents back."""
    from agent_coord.server.records import name as rec_name

    kind = str(body.get("name_type") or "").strip().lower()
    raw = str(body.get("slug") or body.get("name") or "").strip()
    if not raw:
        raise CoordError("restore: mill restore NAME")
    return rec_name.restore_trashed(c._cn, raw, kind, by=owner or "")

def _h_purge(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    """Card 1241: mill purge is removed."""
    _ = (c, body, project, owner)
    raise CoordError("purge is removed; mill delete NAME")

def _h_rooms(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    """mill rooms: every mail TREE this desk can see (card 958).

    Default: named rooms only (hex-minted plans hidden). --all: Admin only,
    includes hex plans. --sort recency|size|depth|breadth|created|starter
    (default recency); --asc flips the order. Sort is SQL ORDER BY.
    breadth = distinct member desks (senders U recipients).
    --digest (card 975): one short block per room (name, opener, letter and
    member counts, first/last dates, root first line, office-function tags);
    one SQL query, no per-room members walk. Works on live /ws (card 979).
    """
    from agent_coord.server.admin.guard import require_admin
    from agent_coord.server.records import tree as rec_tree

    # HTTP desk-acting cut lives in dispatch() only. Do not call
    # _require_live_ws here: that helper always raises, and dispatch_ws
    # would refuse mill rooms on a live connect (card 979).
    include_hidden = bool(body.get("all"))
    if include_hidden:
        require_admin(c._cn, owner or "")
    sort = str(body.get("sort") or "recency").strip() or "recency"
    asc = bool(body.get("asc"))
    digest = bool(body.get("digest"))
    rows = rec_tree.list_mail_rooms(
        c._cn,
        sort=sort,
        asc=asc,
        include_hidden=include_hidden,
        digest=digest,
    )
    return {
        "rooms": rows,
        "sort": sort,
        "asc": asc,
        "all": include_hidden,
        "digest": digest,
        "count": len(rows),
    }
