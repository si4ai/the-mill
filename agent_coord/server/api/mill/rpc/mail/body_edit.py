# -*- coding: utf-8 -*-
"""mail and todo body replacement and edit authorization."""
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


def _body_duplicate(exc: BaseException) -> bool:
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if getattr(cur, "errno", None) == 1062 or "Duplicate entry" in str(cur):
            return True
        cur = cur.__cause__
    return False

def _body_editor(cn, kind: str, item_id: int) -> tuple[str, str] | None:
    """Who last changed this text and when (UTC, to the second), for the duplicate-key stale line (card 1288).

    The same fields mill_body_replace compares. None when the lookup fails: the caller names no one.
    """
    owner_col = {"mail": "desk_id", "todo": "creator_id"}.get(kind)
    if owner_col is None:
        return None
    stamp = "IFNULL(x.body_updated, x.created)"
    utc = (f"IFNULL(CONVERT_TZ({stamp}, @@session.time_zone, '+00:00'),"
           f" {stamp} + INTERVAL TIMESTAMPDIFF(SECOND, NOW(6), UTC_TIMESTAMP(6)) SECOND)")
    # No DATE_FORMAT: a percent sign in the query text is taken by the connector's %s substitution (card 1160).
    sql = (f"SELECT n.name, {utc} FROM {kind} x"
           f" JOIN name n ON n.id = IFNULL(x.body_updater_id, x.{owner_col}) WHERE x.id = %s")
    try:
        cur = cn.cursor()
        try:
            cur.execute(sql, (int(item_id),))
            rec = cur.fetchone()
        finally:
            cur.close()
    except Exception:
        return None
    if not rec or not rec[0] or not hasattr(rec[1], "strftime"):
        return None
    return str(rec[0]), rec[1].strftime("%Y-%m-%d %H:%M:%S")

def _todo_roster_name(cn, item_id: int) -> str:
    try:
        from agent_coord.server.records.db import scalar

        name = scalar(
            cn,
            "SELECT n.name FROM todo t JOIN name n ON n.id = t.roster_id WHERE t.id = %s",
            (int(item_id),),
        )
    except Exception:
        return ""
    return str(name or "").strip()

def _h_replace_body(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    """Replace one letter or card body, or list its old text (card 1125).

    The text write is mill_body_replace. A duplicate key on the history stamp
    is body:stale plus the reread command; both stale paths name the editor and the
    UTC time when known (card 1288). The unchanged sentence is the
    office's own words. A letter replace tells desks that already opened it
    (card 1236): their opened mark is cleared and they get one mail notice.
    """
    from agent_coord.client.body_read import map_refusal, never_read, refusal_line, stale_line
    from agent_coord.server.records import body as rec_body

    kind = str(body.get("type") or "")
    if kind not in ("mail", "todo"):
        raise CoordError(refusal_line("body:type", kind, 0))
    try:
        item_id = int(body.get("id") or 0)
    except (TypeError, ValueError):
        item_id = 0
    if item_id < 1:
        raise CoordError(refusal_line("body:no_such_item", kind, item_id))
    if body.get("history"):
        order = str(body.get("order") or "newest")
        try:
            return rec_body.history(c._cn, kind, item_id, order)
        except CoordError:
            raise
        except Exception as exc:
            msg = _rpc._sql_refusal(exc)
            if msg is None:
                raise
            raise CoordError(msg) from exc
    text = body.get("body")
    if text is None or text == "":
        raise CoordError(refusal_line("body:no_text", kind, item_id))
    if not owner:
        raise CoordError(refusal_line("body:no_desk", kind, item_id))
    expected = body.get("expected")
    if expected in (None, ""):
        raise CoordError(never_read(kind, item_id, str(owner), file=False))
    roster = ""
    try:
        row = rec_body.replace(c._cn, kind, item_id, owner, str(text), expected)
    except CoordError:
        raise
    except Exception as exc:
        if kind == "todo":
            roster = _rpc._todo_roster_name(c._cn, item_id) or str(project or "")
        if _body_duplicate(exc):
            by, at = _rpc._body_editor(c._cn, kind, item_id) or ("", "")
            raise CoordError(stale_line(kind, item_id, roster, by, at, str(owner))) from exc
        msg = _rpc._sql_refusal(exc)
        if msg is None:
            raise
        raise CoordError(map_refusal(msg, kind, item_id, roster, str(owner)) or msg) from exc
    if kind == "mail":
        from agent_coord.server.mail_push import notify_replaced_readers

        notify_replaced_readers(c._cn, item_id, owner or "")
    _rpc._poke(c, kind, item_id, "replace-body", owner=owner)
    return row
