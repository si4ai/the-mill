# -*- coding: utf-8 -*-
"""todo board reads, multi-roster filters, and glance."""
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
from .fields import _card_fields, _has_card_field


def _truthy(v: Any) -> bool:
    if isinstance(v, str):
        return v.strip().lower() in ("1", "true", "yes", "on")
    return bool(v)

def _peek_int(raw: str) -> int | None:
    """A todo id written as digits, or a leading minus and digits. Else None."""
    s = (raw or "").strip()
    if s.isdigit() or (len(s) > 1 and s[0] == "-" and s[1:].isdigit()):
        return int(s)
    return None

def _deleted_hint(c: Book, needle: int) -> str:
    """Suffix when the card is gone but its activity row is stamped deleted."""
    cn = getattr(c, "_cn", None)
    if cn is None or type(cn).__module__ == "unittest.mock":
        return ""
    try:
        from agent_coord.server.records.db import scalar

        gone = scalar(
            cn,
            "SELECT deleted FROM activity WHERE type = 'todo' AND id = %s",
            (needle,),
        )
    except Exception:
        return ""
    if gone is None:
        return ""
    return "; it is deleted"

def _todo_miss_hint(
    c: Book, project: str, needle: int, with_done: bool, want_st: str, show_fix: bool
) -> str:
    """Suffix for a numeric peek that missed. Empty when the id is simply absent."""
    from agent_coord.lib.observe import is_fixture_project
    from agent_coord.server.records import todo as rec_todo

    if int(needle) <= 0:
        return ""
    try:
        wide = list(rec_todo.page(c._cn, _stored(project), "", card_id=int(needle)) or [])
    except Exception:
        return ""
    hit = next((r for r in wide if int(r.get("id") or 0) == needle), None)
    if not hit:
        return ""
    aff = str(hit.get("roster") or "")
    st = str(hit.get("status") or "open")
    if is_fixture_project(aff) and not show_fix:
        return "; pass --fixtures"
    if st == "done" and not with_done:
        return "; pass --done"
    if want_st and st != want_st:
        return "; status is %s" % st
    return ""

TODO_ROSTERS_MAX = 200

def _todo_card(r: dict, project_label: str, st: str, fields: dict) -> dict:
    card = {
        "project_id": project_label,
        "need_id": fields["need_id"],
        "id": r.get("id"),
        "status": st,
        "detail": fields["detail"],
        "progress": fields["progress"],
        "volunteer": _stored(r.get("assigned") or ""),
        "asker": _stored(r.get("creator") or ""),
        # Plan and labels for client grouping (#274).
        "tree": _stored(r.get("tree") or "") or None,
        "labels": _rpc._json_names(r.get("labels")),
    }
    # #867: the acceptance line and the last ship/done evidence, when set.
    if r.get("done_when"):
        card["done_when"] = str(r["done_when"])
    if r.get("evidence"):
        card["evidence"] = str(r["evidence"])
    # #926: former need from the rename timeline / aliases.
    was = str(fields.get("was") or "").strip()
    if was:
        card["was"] = was
    # #330: notes land in detail. A progress token that was never set is left
    # out, so no field in the reply is always empty. #818: cards have no title.
    if not card["progress"]:
        del card["progress"]
    from agent_coord.client.body_read import stamp_text

    updated = stamp_text(r.get("body_updated"))
    created = stamp_text(r.get("created"))
    if updated:
        card["body_updated"] = updated
        who = str(r.get("body_updater") or "").strip()
        if who:
            card["body_updater"] = who
            card["edited"] = f"edited by {who} at {updated}"
        card["body_stamp"] = updated
    elif created:
        card["body_stamp"] = created
    return card

def _mine_cards(cards: list[dict], owner: str | None) -> list[dict]:
    """todo --mine (#667): the cards the desk holds or that wear its focus label.

    The client still ranks and trims them (focus.order_mine); the wall only stops
    sending every other card on the board.
    """
    desk = _stored(owner or "")
    if not desk:
        return []
    return [r for r in cards if r.get("volunteer") == desk or desk in (r.get("labels") or [])]

def _todo_many(
    c: Book, body: dict[str, Any], want_st: str, with_done: bool, show_fix: bool, owner: str | None = None
) -> dict:
    """Board for several rosters in one read: the cards each per-roster `todo` call
    would list, in the given roster order. {"cards": [...], "rosters": n}.
    With mine, only the sitting desk's cards (#667)."""
    from agent_coord.lib.observe import is_fixture_project
    from agent_coord.server.records import todo as rec_todo

    raw = body.get("rosters")
    names: list[str] = []
    for n in raw if isinstance(raw, list) else []:
        nm = _stored(str(n or ""))
        if nm and nm not in names:
            names.append(nm)
    if len(names) > TODO_ROSTERS_MAX:
        raise CoordError("todo: at most %d rosters in one read" % TODO_ROSTERS_MAX)
    rank = {nm: i for i, nm in enumerate(names)}
    rows = [
        r
        for r in rec_todo.page(c._cn, "", want_st, hide_done=not with_done)
        if _stored(r.get("roster") or "") in rank
    ]
    if not show_fix:
        rows = [r for r in rows if not is_fixture_project(str(r.get("roster") or ""))]
    rows.sort(key=lambda r: rank[_stored(r.get("roster") or "")])
    cards = []
    for r in rows:
        st = r.get("status") or "open"
        fields = rec_todo.unpack(r.get("body") or "", r.get("id"))
        cards.append(_todo_card(r, _stored(r.get("roster") or ""), st, fields))
    if _truthy(body.get("mine")):
        cards = _mine_cards(cards, owner)
    return {"cards": cards, "rosters": len(names)}

def _h_todo(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    from agent_coord.lib.observe import is_fixture_project
    from agent_coord.server.records import todo as rec_todo

    raw_need = str(body.get("need") or body.get("need_id") or "").strip()
    if _has_card_field(body):
        # Card 1125: mill todo ROSTER NEED --eta / --started / --progress / --done-when.
        if not raw_need:
            raise CoordError("todo: --eta, --started, --progress and --done-when need ROSTER NEED; nothing changed")
        return _card_fields(c, body, project, owner)
    want = _rpc.slug(raw_need) if raw_need else ""
    # agent-ux 1215: honor --status and --done like the CLI help says.
    # --status X lists only X; --done adds done cards; default hides done.
    try:
        want_st = rec_todo.require_status(str(body.get("status") or ""), allow_empty=True)
    except ValueError as e:
        raise CoordError(f"todo: {e}") from e
    with_done = _truthy(body.get("done")) or want_st == "done"
    show_fix = _truthy(body.get("fixtures"))
    if "rosters" in body and not raw_need:
        # One read for `mill todo` and `mill todo --all` (was one call per roster).
        return _todo_many(c, body, want_st, with_done, show_fix, owner)
    out = []

    def _visible(rows: list[dict]) -> list[dict]:
        # t-<8 hex> rows stay off the board unless --fixtures, same as the wall.
        if show_fix:
            return rows
        return [r for r in rows if not is_fixture_project(str(r.get("roster") or ""))]

    # The filters run in SQL: a numeric peek reads that card by id first; a plain
    # board leaves done cards in the database unless --done.
    id_hit = False
    rows: list[dict] = []
    if raw_need.isdigit() and int(raw_need) > 0:
        hits = _visible(list(rec_todo.page(c._cn, _stored(project), want_st, card_id=int(raw_need))))
        if hits:
            rows = hits
            id_hit = True
    if not id_hit:
        rows = list(
            rec_todo.page(c._cn, _stored(project), want_st, hide_done=not with_done and not want)
        )
    # A missing project is a refusal. An empty board for a real project stays [] (#226).
    who_proj = _stored(project)
    if who_proj and not rows:
        from agent_coord.server.records import name as rec_name

        known = rec_name.get(c._cn, who_proj, CONST_ROSTER) is not None
        if not known:
            raise CoordError(_next("todo: unknown roster %s" % who_proj, "list them: mill member"))
    if not id_hit:
        rows = _visible(rows)
    for r in rows:
        st = r.get("status") or "open"
        if want_st and st != want_st:
            continue
        # A named peek shows a done card. The board list still hides done (#168).
        if st == "done" and not with_done and not want and not id_hit:
            continue
        fields = rec_todo.unpack(r.get("body") or "", r.get("id"))
        if want and not id_hit:
            cur_need = _rpc.slug(str(fields.get("need_id") or ""))
            aliases = [_rpc.slug(str(a)) for a in (fields.get("aliases") or [])]
            if cur_need != want and want not in aliases:
                continue
        out.append(_todo_card(r, project, st, fields))
    # A3 Nest SoR: single-need peek marks nest=1 when card is on a TREE.
    if want and len(out) == 1:
        try:
            from agent_coord.server.records import tree as rec_tree

            tid = int(out[0].get("id") or 0)
            if tid and rec_tree.on_tree(c._cn, "todo", tid):
                out[0]["nest"] = 1
        except Exception:
            pass
    # #186: a peek that names nothing is a refusal, not an empty list.
    if raw_need and not id_hit and not out:
        number = _peek_int(raw_need)
        if number is not None and number >= 0:
            hint = _todo_miss_hint(c, project, number, with_done, want_st, show_fix)
            if not hint:
                hint = _deleted_hint(c, number)
            raise CoordError(_next("todo: no card %s in %s%s" % (number, project, hint), "find it: mill todo --all --find %s" % number))
        if number is not None:
            raise CoordError(_next("todo: no card %s in %s" % (number, project), "find it: mill todo --all --find %s" % number))
        raise CoordError(_next("todo: no card %s in %s" % (raw_need, project), "find it: mill todo --all --find %s" % raw_need))
    if _truthy(body.get("mine")) and not raw_need:
        out = _mine_cards(out, owner)
    return out

def _h_glance(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    """The office glance, computed live: one summary row, newest 30 activity rows."""
    from agent_coord.server.beta_client import read_glance

    return read_glance(c._cn)
