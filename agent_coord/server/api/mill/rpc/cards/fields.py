# -*- coding: utf-8 -*-
"""card field writes: eta, started, progress, and done_when."""
from __future__ import annotations

from typing import Any

from agent_coord.const import (
    CONST_DESK,
    CONST_MAIL,
    CONST_ROSTER,
    CONST_TODO,
    CONST_TREE,
)
from agent_coord.helpers.errors import CoordError
from agent_coord.server.book import Book

import agent_coord.server.api.mill.rpc as _rpc
from ..rosters import _next, _stored
from .lifecycle import _done_when


_CARD_FIELDS_WITH_DONE_WHEN = ("eta", "started", "progress")

# Card 1125: card text changes only through mill replace-body. mill todo ROSTER NEED
# may set progress, eta, started, or done-when. It does not append a line.
_PROGRESS_TEXT = (
    "todo: --progress takes a short token: 9/12, 75%%, done, or git <sha>; got %r. "
    "Longer text is card text: mill replace-body todo ID TEXT. Nothing changed"
)

def _has_card_field(body: dict[str, Any]) -> bool:
    """Card 1125: this todo call writes the card's own fields, not a board read."""
    return "done_when" in body or any(body.get(k) for k in ("eta", "started", "progress"))

def _card_fields(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    """mill todo ROSTER NEED --eta / --started / --progress / --done-when (card 1125): only those fields reach the card."""
    from agent_coord.server.records import todo as rec_todo

    body = {k: body[k] for k in ("need", "eta", "started", "progress", "done_when") if k in body}
    if "done_when" in body and any(body.get(k) not in (None, "", False) for k in _CARD_FIELDS_WITH_DONE_WHEN):
        # Card 866: the done-when path writes only the done-when; refuse rather than drop the rest.
        raise CoordError("todo: --done-when goes alone; send it by itself. Card text: mill replace-body todo ID TEXT. Nothing changed")
    need = _rpc.slug(str(body.get("need") or ""))
    hit = rec_todo.find(c._cn, project, need)
    if hit is None:
        raise CoordError(_next(f"no such need: {project}/{need}", f"find it: mill todo --all --find {need}"))
    if "done_when" in body:
        return _done_when(c, int(hit["id"]), project, need, body.get("done_when"), owner)
    fields = rec_todo.unpack(hit.get("body") or "", hit.get("id"))
    payload = fields["payload"] or {"slug": fields["need_id"], "detail": fields["detail"]}
    before = dict(payload)
    # Card 1125: --progress takes only a token (9/12, 75%, done, git <sha>);
    # any other text is card text and is refused, nothing changed.
    prog_text = str(body.get("progress") or "").strip()
    if prog_text and not rec_todo.is_progress_token(prog_text):
        raise CoordError(_PROGRESS_TEXT % prog_text[:64])
    eta_raw = str(body.get("eta") or "").strip()
    started = bool(body.get("started"))
    if not (prog_text or eta_raw or started):
        raise CoordError(
            "todo: nothing to write (give --eta, --started, --progress or --done-when)"
        )
    progress = rec_todo.format_progress(prog_text)
    if progress:
        payload["progress"] = progress
    if eta_raw:
        try:
            eta_at = rec_todo.parse_eta(eta_raw)
        except ValueError as e:
            raise CoordError(f"todo: {e}") from e
        if eta_at is not None:
            payload["eta_at"] = eta_at.isoformat(sep=" ", timespec="seconds")
    if started:
        from datetime import datetime

        payload["started_at"] = datetime.now().isoformat(sep=" ", timespec="seconds")
    refusal = rec_todo.over_budget(before, payload)
    if refusal:
        raise CoordError(refusal)
    changed = payload != before
    tid = int(hit["id"])
    if changed:
        stored = rec_todo.stored_body(payload)
        rec_todo.update(c._cn, tid, _stored(owner or ""), body=stored)
        kept = rec_todo.unpack(stored, tid)
    else:
        kept = rec_todo.unpack(hit.get("body") or "", tid)
    rec = {
        "need_id": fields["need_id"],
        "id": tid,
        "detail": kept.get("detail") or "",
        "changed": changed,
    }
    if kept.get("progress"):
        rec["progress"] = kept["progress"]
    # #360: the room left on this card, so the cap shows before a write hits it.
    rec["detail_left"] = rec_todo.budget_left(payload if changed else before)
    for k in ("eta_at", "started_at"):
        if payload.get(k):
            rec[k] = payload[k]
    if changed:
        # A write that changes nothing does not wake watchers.
        _rpc._poke(c, "todo", tid, "note", owner=owner)
    return rec
