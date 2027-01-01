# -*- coding: utf-8 -*-
"""card creation, rename, retire/reclaim, unpark, and shared refusal helpers."""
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


# Card 778: the moves states.md draws. claim and assign take an open card (or a
# claimed one, for --take-over and an eta); unclaim releases one. Parked goes
# through unpark (it needs a plan parent); shipped and done move by pass.
_MOVES_FROM = {"claim": ("open", "claimed"), "assign": ("open", "claimed"), "unclaim": ("open", "claimed")}

def _card_moves(c: Book, hit: dict[str, Any], command: str, project: str, need: str) -> None:
    """Refuse a claim, assign or unclaim the card's status does not allow; nothing changes."""
    from agent_coord.server.records import todo as rec_todo
    from agent_coord.server.records import tree as rec_tree

    st = rec_todo.normalize_status(str(hit.get("status") or ""), default="open")
    if st in _MOVES_FROM[command]:
        return
    card = f"{command}: {project}/{need} is {st}; "
    form = f"mill pass {project} {need}"
    if st == "parked":
        unpark = f"mill unpark {project} {need}"
        if not rec_tree.has_parent(c._cn, "todo", int(hit["id"])):
            unpark += " --parent-type T --parent-id N"
        raise CoordError(card + unpark + " first")
    if st == "shipped":
        raise CoordError(card + f"the asker accepts it with {form} --done, or steps it back with {form} --back")
    raise CoordError(card + f"{form} --back steps it back to shipped; for new work file a new card")

# Card 867: a card guard runs in its SP, in the transaction that moves the card,
# under the card's row lock. The SP's 45000 text is the refusal the desk reads.
# Card 1207 (the owner, 2026-11-13): evidence is todo.meta.evidence, a JSON key, and is not capped.
DONE_WHEN_MAX = 1000

def _card_refusal(code: str, roster: str, need: str) -> str:
    """The desk's refusal line for a card SP's code (#867).

    SIGNAL's MESSAGE_TEXT holds at most 128 characters, and the refusal lines name the
    roster, the card and the command to run (up to about 300). So a card SP signals
    `card:<code>[:<arg>]` and the text is written here, word for word as before.
    """
    kind, _, arg = code.partition(":")
    form = f"mill pass {roster} {need}"
    if kind == "moves":  # moves:<command>:<status>[:noparent]
        command, _, rest = arg.partition(":")
        st, _, flag = rest.partition(":")
        head = f"{command}: {roster}/{need} is {st}; "
        if st == "parked":
            unpark = f"mill unpark {roster} {need}"
            if flag == "noparent":
                unpark += " --parent-type T --parent-id N"
            return head + unpark + " first"
        if st == "shipped":
            return head + f"the asker accepts it with {form} --done, or steps it back with {form} --back"
        return head + f"{form} --back steps it back to shipped; for new work file a new card"
    texts = {
        "claimed_by": f"claim: {roster}/{need} is claimed by {arg}; ask {arg} to "
        f"mill unclaim {roster} {need}, or run mill claim {roster} {need} "
        "--take-over to take it (the card records the prior volunteer)",
        "who_may_unclaim": "who-may: unclaim is the volunteer",
        "stale_prior": f"claim: {roster}/{need} changed volunteer while claiming; nothing changed; run it again",
        "already_shipped": f"pass: {need} is already shipped; the asker accepts it with {form} --done",
        "already_done": f"pass: {need} is already done; {form} --back steps it back to shipped",
        "not_shippable": f"pass: {need} is {arg}; only a claimed card ships",
        "claim_first": "claim first: mill claim <project> <need>",
        "who_may_ship": "who-may: pass claimed->shipped is the volunteer",
        "done_not_shipped": f"pass --done: {need} is {arg}, not shipped; nothing changed",
        "who_may_done": f"who-may: pass shipped->done is the asker ({arg}) or Admin"
        if arg
        else "who-may: pass shipped->done is the asker; the card's asker does not resolve, so only the volunteer or Admin may",
        "back_status": f"pass --back: {need} is {arg}; only shipped or done steps back (unclaim releases a claim)",
        "who_may_back": "who-may: pass --back is the asker or the volunteer"
        if arg
        else "who-may: pass --back is the asker or the volunteer; the card's asker does not resolve, so only the volunteer may",
        "who_may_done_when": "who-may: done-when is the asker or Admin",
        "done_when_done": f"done-when: {need} is done; nothing changed",
        "deleted": f"card: {roster}/{need} is retired; reclaim it before moving it",
        "unpark_status": f"unpark: {roster}/{need} is not parked; nothing changed",
        "assign_guard": f"assign: {roster}/{need} must be open with no volunteer",
    }
    return texts.get(kind, f"{kind}: refused")

def _desk_arg(owner: str | None) -> Any:
    """The desk id arg of a card SP: MILL_DESK_ID(name) in the same CALL (#867).
    NULL for no desk (no who-may check), 0 for a name the book does not hold."""
    from agent_coord.server.records.db import Inline
    from agent_coord.server.records.name import bare

    return Inline("MILL_DESK_ID(%s)", bare(_stored(owner or ""), CONST_DESK))

def _card_sp(c: Book, proc: str, args: list, roster: str, need: str) -> dict[str, Any]:
    """Call a card SP; a `card:<code>` refusal is written out for this roster and need."""
    from agent_coord.server.records.db import call

    try:
        rows = call(c._cn, proc, args)
    except CoordError:
        raise
    except Exception as e:
        msg = _rpc._sql_refusal(e)
        if msg and msg.startswith("card:"):
            raise CoordError(_card_refusal(msg[5:], roster, need)) from e
        if msg:
            raise CoordError(msg) from e
        raise
    # The SP's answer is its last row (a nested call may send rows of its own first).
    return dict(rows[-1]) if rows else {}

def _card_hit(c: Book, project: str, need: str) -> dict[str, Any]:
    from agent_coord.server.records import todo as rec_todo

    hit = rec_todo.find(c._cn, project, need)
    if hit is None:
        raise CoordError(_next(f"no such need: {project}/{need}", f"find it: mill todo --all --find {need}"))
    return hit

def _require_project(cn, project: str) -> None:
    """create todo files a card on a roster that already exists (#214)."""
    from agent_coord.server.records import name as rec_name
    from agent_coord.server.records import tree as rec_tree

    who = _stored(project)
    if not who:
        raise CoordError("todo: roster required")
    if rec_name.get(cn, who, CONST_ROSTER) is not None:
        return
    if rec_name.get(cn, who, CONST_TREE) is not None:
        kind = "tree"
        nodes = rec_tree.select(cn, who) or []
        root = next((n for n in nodes if int(n.get("lft") or 0) == 1), None)
        if root is not None and str(root.get("type") or "") == CONST_MAIL:
            kind = "room"
        raise CoordError("todo: %s is a %s, not a roster" % (who, kind))
    raise CoordError(_next("todo: no roster %s" % who, "list them: mill member"))

def _desk_slug(cn, hit: dict[str, Any], *keys: str) -> str:
    """Desk name from string fields or creator_id/assigned_id on a todo row."""
    from agent_coord.server.records.name import by_id as name_by_id

    # agent-ux 1213: only the role asked for. A fixed ("assigned", "creator", ...) order
    # made the asker lookup return the volunteer, so pass shipped->done
    # refused the real asker whenever asker != volunteer.
    for k in (*keys, "desk"):
        raw = str(hit.get(k) or "").strip()
        if raw and not raw.isdigit():
            return _stored(raw)
    id_keys = []
    for k in keys:
        kl = k.lower()
        if kl in ("volunteer", "assigned"):
            id_keys.append("assigned_id")
        elif kl in ("asker", "creator"):
            id_keys.append("creator_id")
        else:
            id_keys.append(f"{k}_id")
    for ik in id_keys:
        nid = hit.get(ik)
        if nid is None or nid == "" or nid == 0:
            continue
        try:
            name = _stored(name_by_id(cn, int(nid)))
        except Exception:
            continue
        if name:
            return _stored(name)
    return ""

def _each_need(raw: Any, one) -> Any:
    """#19: NEED may be a comma list (a,b,c), the same as `mill add roster NAME d1,d2`.
    One need runs as before (a refusal raises). A list runs every card and returns
    one result row per card; a bad card does not stop the rest."""
    text = str(raw or "")
    if "," not in text:
        return one(text)
    rows: list[dict[str, Any]] = []
    for part in [p.strip() for p in text.split(",")]:
        if not part:
            continue
        try:
            rec = dict(one(part))
            rec["ok"] = True
            rec["need"] = part
            rows.append(rec)
        except CoordError as e:
            rows.append({"need": part, "ok": False, "error": str(e)})
        except Exception as e:
            rows.append({"need": part, "ok": False, "error": _rpc._sql_refusal(e) or f"{type(e).__name__}: refused"})
    refused = sum(1 for r in rows if not r["ok"])
    return {"ok": True, "results": rows, "refused": refused}

def _done_when(c: Book, card_id: int, project: str, need: str, raw: Any, owner: str | None) -> dict[str, Any]:
    """Set or clear the card's acceptance line (#867). The SP checks asker or Admin and not done."""

    text = str(raw or "").strip()
    if len(text) > DONE_WHEN_MAX:
        raise CoordError(
            "done-when would be %s chars (max %s); refused, nothing changed" % (len(text), DONE_WHEN_MAX)
        )
    got = _rpc._card_sp(c, "cmd_card_accept", [_desk_arg(owner), card_id, text], project, need)
    return {"ok": True, "need": need, "id": card_id, "done_when": got.get("done_when")}

def _todo_rename_one(c: Book, body: dict[str, Any], project: str, owner: str | None) -> dict[str, Any]:
    """#926: mill rename todo ROSTER OLD NEW - asker or Admin; id key; old need reserved."""
    from agent_coord.server.admin.guard import is_role_admin
    from agent_coord.server.records import todo as rec_todo

    need = _rpc.slug(str(body.get("need") or body.get("old") or ""))
    new_need = _rpc.slug(str(body.get("new") or body.get("to") or ""))
    why = str(body.get("why") or "").strip()
    if not need or not new_need:
        raise CoordError("rename: mill rename todo ROSTER OLD NEW [--why TEXT]")
    hit = rec_todo.find(c._cn, project, need)
    if hit is None:
        raise CoordError(_next(f"no such need: {project}/{need}", f"find it: mill todo --all --find {need}"))
    who = _stored(owner or "")
    ask = _rpc._desk_slug(c._cn, hit, "asker", "creator")
    if not who or (who != ask and not is_role_admin(c._cn, who)):
        hint = (
            f"who-may: rename todo is the asker ({ask}) or Admin; ask them"
            if ask
            else (
                "who-may: rename todo is the asker or Admin; the card's asker does not resolve, "
                "so only Admin may"
            )
        )
        raise CoordError(hint)
    fields = rec_todo.unpack(hit.get("body") or "", hit.get("id"))
    old_slug = str(fields["need_id"])
    # Prefer the current slug as "old" when the caller used a former alias.
    if need != old_slug and need in (fields.get("aliases") or []):
        # still rename from current slug to new; old timeline names the alias they typed
        pass
    try:
        out = rec_todo.rename(
            c._cn,
            int(hit["id"]),
            who,
            old_slug,
            new_need,
            why=why,
        )
    except CoordError:
        raise
    except Exception as e:
        msg = _rpc._sql_refusal(e)
        if msg:
            raise CoordError(msg) from e
        raise
    # Timeline "was" prefers the need the caller typed when it was an alias.
    if need != old_slug:
        out["was"] = need
    _rpc._poke(c, "todo", int(out["id"]), "rename", owner=owner)
    return out

def _todo_retire_one(c: Book, raw_need: str, project: str, owner: str | None, *, back: bool) -> dict[str, Any]:
    """#19: mill retire todo ROSTER NEED (soft delete) or mill reclaim todo ROSTER NEED
    (undo). The asker or Admin. The card row, status, plan and history are kept."""
    from agent_coord.server.admin.guard import is_role_admin
    from agent_coord.server.records import todo as rec_todo

    word = "reclaim" if back else "retire"
    need = _rpc.slug(str(raw_need or ""))
    hit = rec_todo.find_retired(c._cn, project, need) if back else rec_todo.find(c._cn, project, need)
    if hit is None:
        if back and rec_todo.find(c._cn, project, need) is not None:
            raise CoordError(f"{word} todo: {need} is not retired")
        raise CoordError(_next(f"no such need: {project}/{need}", f"find it: mill todo --all --find {need}"))
    who = _stored(owner or "")
    ask = _rpc._desk_slug(c._cn, hit, "asker", "creator")
    if not who or (who != ask and not is_role_admin(c._cn, who)):
        raise CoordError(
            f"who-may: {word} todo is the asker ({ask}) or Admin"
            if ask
            else f"who-may: {word} todo is the asker or Admin; the card's asker does not resolve, so only Admin may"
        )
    try:
        if back:
            rec_todo.reclaim(c._cn, int(hit["id"]), who)
        else:
            rec_todo.retire(c._cn, int(hit["id"]), who)
    except CoordError:
        raise
    except Exception as e:
        msg = _rpc._sql_refusal(e)
        if msg:
            raise CoordError(msg) from e
        raise
    rec = {
        "ok": True,
        "need": need,
        "id": int(hit["id"]),
        "status": str(hit.get("status") or ""),
        "op": "reclaimed" if back else "retired",
    }
    _rpc._poke(c, "todo", rec["id"], word, owner=owner)
    return rec

def _h_open(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    from agent_coord.server.records import todo as rec_todo

    need = _rpc.slug(str(body.get("need") or body.get("title") or ""))
    # #188: same rule as an oversize note. Refuse. Do not keep a silent prefix.
    import json

    detail_raw = str(body.get("detail") or "")
    if len(detail_raw) > rec_todo.BODY_MAX:
        raise CoordError(
            "todo: detail would be %s chars (max %s); refused, nothing stored"
            % (len(detail_raw), rec_todo.BODY_MAX)
        )
    detail = detail_raw
    if len(str(body.get("done_when") or "").strip()) > DONE_WHEN_MAX:
        raise CoordError("done-when would be %s chars (max %s); refused, nothing stored"
                         % (len(str(body.get("done_when")).strip()), DONE_WHEN_MAX))
    # Create accepts parked or open only. An empty status is open (#231).
    raw_status = body.get("status")
    if raw_status is None or str(raw_status).strip() == "":
        st = "open"
    else:
        st = rec_todo.normalize_status(str(raw_status), default="")
        if st not in ("parked", "open"):
            raise CoordError(_next("status must be parked or open", "use --status parked or --status open"))
    body_s = json.dumps({"slug": need, "detail": detail})
    if len(body_s) > rec_todo.BODY_MAX:
        # #292: a long detail is refused, never cut to its tail.
        raise CoordError(
            "todo: stored card is %s chars, over %s (non-ASCII is stored escaped); "
            "refused, nothing stored" % (len(body_s), rec_todo.BODY_MAX)
        )
    from agent_coord.server.records import name as rec_name

    _require_project(c._cn, project)
    rec_name.ensure_roster(c._cn, project, CONST_ROSTER)
    hit = rec_todo.find(c._cn, project, need)
    parent_t = str(body.get("parent_type") or body.get("type_a") or "")
    parent_id = int(body.get("parent_id") or body.get("id_a") or 0)
    if hit:
        # Card 775: create never rewrites a card. It used to reset status and detail.
        tid = int(hit["id"])
        status = rec_todo.normalize_status(str(hit.get("status") or ""), default="open")
        forms = f"change the card text with mill replace-body todo {tid} TEXT"
        if parent_t and parent_id:
            forms += f"; put it under the parent with mill attach {project} {parent_t} {parent_id} todo {tid}"
        raise CoordError(
            f"create todo: {project}/{need} exists (id {tid}, {status}); nothing changed; {forms}"
        )
    retired = rec_todo.find_retired(c._cn, project, need)
    if retired:
        # Card 927: a retired need must not get a second card; reclaim is the path back.
        tid = int(retired["id"])
        raise CoordError(
            f"create todo: {project}/{need} is retired (id {tid}); nothing changed; "
            f"bring it back with mill reclaim todo {project} {need}"
        )
    if parent_t and parent_id:
        # New card and its tree place commit together. A 1062 retries inside (#146).
        rows = rec_todo.insert_attached(
            c._cn, _stored(project), _stored(owner or ""), st, body_s, parent_t, parent_id
        )
        tid = int(rows[0]["id"]) if rows else 0
    else:
        rows = rec_todo.insert(c._cn, _stored(project), _stored(owner or ""), st, body_s)
        tid = int(rows[0]["id"]) if rows else 0
    rec = {"roster_id": project, "need_id": need, "id": tid, "status": st, "detail": detail}
    if str(body.get("done_when") or "").strip():
        rec["done_when"] = _done_when(c, tid, project, need, body.get("done_when"), owner)["done_when"]
    try:
        from agent_coord.server import todo_activity as ta

        did = int(ta.desk_id_for(c._cn, owner) or 0)
        fx = ta.roster_excluded(project)
        if tid > 0 and did > 0:
            ta.emit_create(c._cn, todo_id=tid, desk_id=did, parked=(st == "parked"), fixture=fx)
    except Exception:
        pass
    _rpc._poke(c, "todo", tid, "open", owner=owner)
    try:
        from agent_coord.server.hc_shadow import shadow_card_created

        shadow_card_created(c._cn, tid, need, detail)
    except Exception:
        pass
    return rec

def _h_unpark(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    from agent_coord.server.records import todo as rec_todo
    from agent_coord.server.records import tree as rec_tree
    from agent_coord.server.records.db import in_request_tx, request_tx

    need = _rpc.slug(str(body.get("need") or ""))
    hit = rec_todo.find(c._cn, project, need)
    if not hit:
        raise CoordError(_next(f"no such need: {project}/{need}", f"find it: mill todo --all --find {need}"))
    tid = int(hit["id"])
    parent_t = str(body.get("parent_type") or body.get("type_a") or "").strip().lower()
    parent_id = int(body.get("parent_id") or body.get("id_a") or 0)
    if bool(parent_t) != bool(parent_id):
        raise CoordError("unpark: --parent-type and --parent-id go together")
    if parent_t and parent_id:
        # A bad parent is refused before the card moves (#246).
        from agent_coord.server.records.label import _activity_live

        if parent_t not in (CONST_MAIL, CONST_TODO):
            raise CoordError("unpark: --parent-type is mail or todo")
        if parent_t == CONST_TODO and parent_id == tid:
            raise CoordError("unpark: a card cannot be its own parent")
        if not _activity_live(c._cn, parent_t, parent_id):
            raise CoordError(f"unpark: no {parent_t} {parent_id}")

    # Card 1461: attach and status write commit together in one request_tx so a
    # failure or kill between them never leaves a parked card attached to a tree.
    def _apply() -> tuple[dict[str, Any], bool]:
        if parent_t and parent_id:
            rec_tree.add(c._cn, parent_t, parent_id, "todo", tid)
        if not rec_tree.has_parent(c._cn, "todo", tid):
            raise CoordError(
                "unpark: todo has no TREE parent; pass --parent-type and --parent-id to attach it"
            )
        st = rec_todo.normalize_status(str(hit.get("status") or ""), default="open")
        if st != "parked":
            # SP also refuses under the card lock (F186); this is the desk-facing line.
            if st == "open":
                return {"ok": True, "need": need, "status": "open"}, False  # no-op
            raise CoordError(f"unpark: {project}/{need} is {st}; nothing changed")
        rec_todo.update(c._cn, tid, _stored(owner or ""), status="open")
        return {"ok": True, "need": need, "status": "open"}, True

    if in_request_tx(c._cn) or not hasattr(c._cn, "cursor"):
        rec, moved = _apply()
    else:
        rec, moved = request_tx(c._cn, _apply)
    if not moved:
        return rec
    try:
        from agent_coord.server import todo_activity as ta

        did = int(ta.desk_id_for(c._cn, owner) or 0)
        if tid > 0 and did > 0:
            ta.emit_unpark(c._cn, todo_id=tid, desk_id=did, fixture=ta.roster_excluded(project))
    except Exception:
        pass
    _rpc._poke(c, "todo", tid, "unpark", owner=owner)
    return rec


def _h_park(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    """Card 1050: mill park ROSTER NEED - asker or Admin parks an open/claimed card."""
    from agent_coord.server.admin.guard import is_role_admin
    from agent_coord.server.records import todo as rec_todo

    need = _rpc.slug(str(body.get("need") or ""))
    hit = rec_todo.find(c._cn, project, need)
    if not hit:
        raise CoordError(_next(f"no such need: {project}/{need}", f"find it: mill todo --all --find {need}"))
    who = _stored(owner or "")
    ask = _rpc._desk_slug(c._cn, hit, "asker", "creator")
    if not who or (who != ask and not is_role_admin(c._cn, who)):
        hint = (
            f"who-may: park is the asker ({ask}) or Admin; ask them"
            if ask
            else "who-may: park is the asker or Admin; the card's asker does not resolve, so only Admin may"
        )
        raise CoordError(hint)
    tid = int(hit["id"])
    st = rec_todo.normalize_status(str(hit.get("status") or ""), default="open")
    if st == "parked":
        return {"ok": True, "need": need, "status": "parked"}
    if st not in ("open", "claimed"):
        raise CoordError(f"park: {project}/{need} is {st}; nothing changed")
    rec_todo.update(c._cn, tid, who, status="parked", volunteer="-")
    _rpc._poke(c, "todo", tid, "park", owner=owner)
    return {"ok": True, "need": need, "status": "parked"}

def _h_probe_delete(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    """Test-only (#160): soft-delete the caller's own t-<8 hex> todo or score."""
    from agent_coord.server import probe_delete

    return probe_delete.handle(c, body, project, owner)
