# -*- coding: utf-8 -*-
"""inbox listing command for a desk."""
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


def _h_inbox(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    from agent_coord.helpers import activity_label as al
    from agent_coord.server.records import mail as rec_mail
    from agent_coord.server.records.name import by_id as name_by_id

    lim = int(body.get("limit") or 100)
    if not owner:
        raise CoordError("inbox: owner required")
    desk_raw = str(body.get("dst") or owner or "").strip()
    if not desk_raw:
        raise CoordError("inbox: dest required")
    desk = _stored(desk_raw)
    self_desk = _stored(owner)
    if desk != self_desk:
        raise CoordError(
            "inbox: dest must be the Bearer desk (cannot read/mark another desk's mail)"
        )
    # A fetch does not mark handled. A crash after this read loses nothing (#195).
    unread_only = not bool(body.get("all"))

    # The page is cut and ordered in SQL from mail_to idx_desk_unread: unread is
    # the newest `lim` unread, newest first (card 846); --all is the newest `lim`, newest
    # first. Bodies come on the same rows.
    page = max(1, lim or 100)
    # Card 1260: --label narrows the letters in SQL before the page is cut, so an older
    # labelled letter is found. activity_label still filters and stamps the reply.
    label_sets = None
    asked_labels = al.asked(body)
    if asked_labels:
        label_sets = al.label_id_sets(
            c._cn, al.resolve(c._cn, asked_labels), any_mode=bool(body.get("label_any"))
        )
    kept = rec_mail.inbox(
        c._cn,
        _stored(desk),
        all_mail=not unread_only,
        limit=page,
        label_sets=label_sets,
        label_any=bool(body.get("label_any")),
    )
    mids = [int(r["id"]) for r in kept]
    dests = rec_mail.tos_by_id(c._cn, mids) if mids else {}
    crumbs_by = rec_mail.tree_crumbs_batch(c._cn, mids) if mids else {}
    out = []
    for rec in kept:
        mid = int(rec["id"])
        pub = rec_mail.public_mail(
            dict(rec), dests.get(mid) or [], crumbs=crumbs_by.get(mid) or None
        )
        out.append(pub)
    return out
