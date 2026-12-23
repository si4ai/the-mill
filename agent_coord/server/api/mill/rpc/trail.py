# -*- coding: utf-8 -*-
"""trail reads and wake-done: the branch under a mail or card, a label's trail,
and the desk's wake-done note.
"""
from __future__ import annotations

from typing import Any

from agent_coord.helpers.errors import CoordError
from agent_coord.server.book import Book

import agent_coord.server.api.mill.rpc as _rpc
from .mail import _ends_read
from .rosters import _next, _stored

TRAIL_MAX_NODES = 500

# trail --label stops adding rows once their JSON passes this many bytes (#199).
LABEL_LIST_MAX_BYTES = 8192


def _trail_target(c: Book, body: dict[str, Any]) -> tuple[str, int]:
    """(kind, id) from `mill trail <id>`; mail:N or todo:N when both exist."""
    import re

    if str(body.get("type") or "").strip():
        raise CoordError("trail: --type is not a flag; use mail:N or todo:N")
    raw = str(body.get("node") or body.get("id") or "").strip().lower()
    m = re.fullmatch(r"(?:(mail|todo):)?(\d+)", raw)
    if not m:
        raise CoordError("trail: give a mail id or todo id (mail:N or todo:N when both exist)")
    pre, nid = m.group(1) or "", int(m.group(2))
    kind = pre
    if nid <= 0:
        raise CoordError("trail: id must be positive")
    from agent_coord.server.records.db import scalar

    def _exists(k: str) -> bool:
        return scalar(c._cn, "SELECT 1 FROM activity WHERE type = %s AND id = %s", (k, nid)) is not None

    if kind:
        if not _exists(kind):
            step = "mill inbox" if kind == "mail" else "mill todo --all --find %s" % nid
            raise CoordError(_next(f"trail: no such {kind} {nid}", step))
        return kind, nid
    is_mail, is_todo = _exists("mail"), _exists("todo")
    if is_mail and is_todo:
        raise CoordError(f"trail: {nid} is both mail {nid} and todo {nid}; say mail:{nid} or todo:{nid}")
    if is_mail:
        return "mail", nid
    if is_todo:
        return "todo", nid
    raise CoordError(_next(f"trail: no mail or todo {nid}", "mill inbox"))


def _label_created(value: Any) -> str:
    if value is None:
        return ""
    if hasattr(value, "isoformat"):
        return value.isoformat(sep=" ", timespec="microseconds")
    return str(value)


def _h_trail_label(c: Book, body: dict[str, Any], project: str, owner: str | None, tag: str) -> Any:
    """Mail and todo wearing one label, ord then created (#199).

    Unknown label: empty rows and a hint, not an error. Every seated desk reads
    every labelled mail (#672, S-3). Deleted activity is left out. The row list
    is byte-capped.
    """
    import json

    from agent_coord.const import CONST_DESK, CONST_LABEL
    from agent_coord.config import mill_catalog_open
    from agent_coord.helpers.label_ord import unused_label
    from agent_coord.helpers.trail_text import clip, first_line
    from agent_coord.server.records import label as rec_label
    from agent_coord.server.records import name as rec_name
    from agent_coord.server.records import todo as rec_todo
    from agent_coord.server.records import tree as rec_tree

    if not owner:
        raise CoordError("trail: owner required")
    stored = rec_name.bare(tag, CONST_LABEL)
    # A desk name is that desk's focus list (card 1163). Any other unknown name is an empty read.
    desk = rec_name.get(c._cn, stored, CONST_DESK)
    if rec_name.get(c._cn, stored, CONST_LABEL) is None and (
        desk is None or rec_label.focus_label_id(c._cn, stored) is None
    ):
        return {
            "label": stored,
            "hint": unused_label(stored, mill_catalog_open(CONST_LABEL)),
            "rows": [],
            "truncated": False,
        }
    found = rec_label.rows_for(c._cn, stored)
    info = rec_tree.trail_details(c._cn, [(str(r["type"]), int(r["id"])) for r in found])
    rows: list[dict[str, Any]] = []
    used = 0
    truncated = False
    for raw in found:
        typ = str(raw["type"])
        nid = int(raw["id"])
        d = info.get((typ, nid)) or {}
        if d.get("deleted_utc") is not None:
            continue
        if typ == "mail":
            text_body = clip(first_line(_rpc._read_redact(d.get("mail_body") or "")))
            text_need = ""
        else:
            fields = rec_todo.unpack(d.get("todo_body") or "", nid)
            detail = first_line(fields.get("detail") or "")
            slug = str(fields.get("need_id") or "")
            text_need = clip(detail or slug)
            text_body = ""
        row = {
            "id": nid,
            "type": typ,
            "ord": int(raw.get("ord") or 0),
            "body": text_body,
            "need": text_need,
            "created": _label_created(raw.get("created")),
        }
        blob = json.dumps(row, separators=(",", ":")).encode("utf-8")
        if rows and used + len(blob) > _rpc.LABEL_LIST_MAX_BYTES:
            truncated = True
            break
        rows.append(row)
        used += len(blob)
    return {"label": stored, "hint": "", "rows": rows, "truncated": truncated}


@_ends_read
def _h_trail(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    """Read-only branch under a mail or todo: mail + todo children, any depth.

    Structure from mill_tree_subtree; one detail read. Done/shipped/deleted stay
    visible. Last note 'dead-end:' / 'solved:' marks the node.
    --label lists mail and todo wearing that label instead of walking a tree.
    """
    from agent_coord.helpers.ptime import pt_label
    from agent_coord.helpers.trail_text import clip, first_line, last_line, mark_of
    from agent_coord.server.records import todo as rec_todo
    from agent_coord.server.records import tree as rec_tree

    raw_labels = body.get("labels")
    if isinstance(raw_labels, (list, tuple)) and raw_labels:
        labels = [str(x).strip() for x in raw_labels if str(x).strip()]
    else:
        one_label = str(body.get("label") or "").strip()
        labels = [one_label] if one_label else []
    node = str(body.get("node") or body.get("id") or "").strip()
    if labels and node:
        raise CoordError("trail: say a node or --label, not both")
    if labels:
        from agent_coord.helpers.activity_label import trail_read

        return trail_read(
            c, labels, bool(body.get("label_any")),
            lambda tag: _h_trail_label(c, body, project, owner, tag),
        )
    if not owner:
        raise CoordError("trail: owner required")
    kind, nid = _trail_target(c, body)
    tree = rec_tree.node_tree(c._cn, kind, nid)
    if tree:
        struct = rec_tree.subtree(c._cn, tree, kind, nid) or [{"type": kind, "id": nid, "lft": 1, "rgt": 2}]
    else:
        struct = [{"type": kind, "id": nid, "lft": 1, "rgt": 2}]
    # depth over mail/todo ancestors only (join/hold/score nodes are skipped)
    stack: list[tuple[int, bool]] = []
    shaped: list[tuple[str, int, int]] = []
    for r in struct:
        lft, rgt = int(r.get("lft") or 0), int(r.get("rgt") or 0)
        while stack and stack[-1][0] < lft:
            stack.pop()
        typ = str(r.get("type") or "")
        shown = typ in ("mail", "todo")
        depth = sum(1 for _r, s in stack if s)
        if shown:
            shaped.append((typ, int(r.get("id") or 0), depth))
        stack.append((rgt, shown))
    truncated = len(shaped) > TRAIL_MAX_NODES
    shaped = shaped[:TRAIL_MAX_NODES]
    info = rec_tree.trail_details(c._cn, [(t, i) for t, i, _d in shaped])
    # Mail read access = mail-thread rule (#672, S-3): every seated desk reads
    # every letter; the read adds no participant.

    nodes: list[dict[str, Any]] = []
    for typ, i, depth in shaped:
        d = info.get((typ, i)) or {}
        node: dict[str, Any] = {"kind": typ, "id": i, "depth": depth}
        deleted = d.get("deleted_utc") is not None
        if typ == "todo":
            fields = rec_todo.unpack(d.get("todo_body") or "", i)
            st = "deleted" if deleted else str(d.get("todo_status") or ("deleted" if not d else "open"))
            note = last_line(fields.get("detail") or "")
            idea = first_line(fields.get("detail") or "")
            title = fields.get("need_id") or ""
            if idea and idea != note and idea != title:
                title = f"{title}: {idea}"
            when = d.get("todo_updated_utc") or d.get("updated_utc")
            node.update(
                {
                    "need_id": fields.get("need_id") or "",
                    "state": st,
                    "title": clip(title),
                    "last_note": clip(note),
                    "mark": mark_of(note),
                    "who": _stored(d.get("todo_assigned") or d.get("todo_creator") or ""),
                    "asker": _stored(d.get("todo_creator") or ""),
                    "volunteer": _stored(d.get("todo_assigned") or ""),
                }
            )
        else:
            src = str(d.get("mail_src") or d.get("actor") or "")
            when = d.get("mail_created_utc") or d.get("updated_utc")
            first = first_line(_rpc._read_redact(d.get("mail_body") or ""))
            node.update(
                {
                    "state": "deleted" if (deleted or d.get("mail_body") is None) else "sent",
                    "title": clip(first),
                    "last_note": "",
                    "mark": mark_of(first),
                    "who": _stored(src),
                }
            )
        node["at_utc"] = when.strftime("%Y-%m-%dT%H:%M:%SZ") if when is not None else ""
        node["at_pt"] = pt_label(when)
        nodes.append(node)
    return {
        "root": {"kind": kind, "id": nid},
        "tree": tree if tree and not rec_tree.is_hidden_tree(tree) else "",
        "on_tree": bool(tree),
        "nodes": nodes,
        "truncated": truncated,
    }


def _h_wake_done(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    """mill wake-done [--lease ID] [--note TEXT] (F144): the calling desk's woken run is
    finished. Ends that desk's own wake lease, only the one ID names when given
    (F144b: a stale ID ends nothing); held-back items ring once with the note."""
    from agent_coord.server import wake

    if not owner:
        raise CoordError("wake-done: owner required")
    got = wake.lease_done(getattr(c, "_cn", None), owner, note=str(body.get("note") or ""),
                          lease=str(body.get("lease") or ""))
    # Card 1140 (Auditor 5532 change C): ended | already_done | stale, never folded together.
    lease_state = got if got in ("already_done", "stale") else "ended"
    out = {"ok": True, "desk": owner, "wake": got, "lease": lease_state}
    try:
        from agent_coord.server import wasted_wake

        view = wasted_wake.score_view(owner)
        out["wasted_wake"] = view
    except Exception:
        pass
    return out
