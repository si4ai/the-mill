# -*- coding: utf-8 -*-
"""todo cards: board reads, open, claim, assign, unpark, yield, pass, glance,
the card-field writes, and the card-level rename and retire of one need.
"""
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
from .rosters import _next, _stored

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


def _h_assign(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    from agent_coord.config import mill_trust
    from agent_coord.server.records import todo as rec_todo
    from agent_coord.server.admin.guard import require_admin

    need = _rpc.slug(str(body.get("need") or ""))
    desk = _stored(str(body.get("desk") or body.get("dst") or ""))
    hit = rec_todo.find(c._cn, project, need)
    if hit is None:
        raise CoordError(_next(f"no such need: {project}/{need}", f"find it: mill todo --all --find {need}"))
    _card_moves(c, hit, "assign", project, need)
    current = _rpc._desk_slug(c._cn, hit, "volunteer", "assigned")
    if current and current != "-":
        raise CoordError("assign: assignee must relinquish first")
    if mill_trust() == "limited":
        require_admin(c._cn, owner or "")
    rec_todo.update(
        c._cn, int(hit["id"]), _stored(owner or ""), status="claimed", volunteer=_stored(desk)
    )
    rec = {"ok": True, "need_id": need, "id": int(hit["id"]), "status": "claimed", "volunteer": desk}
    # Card 1207: the assign is transition T5 (the doing move row is gone).
    try:
        from agent_coord.server import todo_activity as ta

        did = int(ta.desk_id_for(c._cn, owner) or 0)
        assignee = int(ta.desk_id_for(c._cn, desk) or 0)
        if rec["id"] > 0 and did > 0:
            ta.emit_assign(
                c._cn,
                todo_id=int(rec["id"]),
                desk_id=did,
                assignee_id=assignee,
                fixture=ta.roster_excluded(project),
            )
    except Exception:
        pass
    _rpc._poke(c, "todo", rec["id"], "assign", owner=owner)
    return rec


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


CLAIM_TRIES = 3


def _h_claim(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    """Claim a card. Refusals come in main's order on the row already read: status,
    msg cap, eta, #325 claimed-by, card budget (Validator letter 2944). cmd_claim is
    the authority: it checks status and volunteer again under the row lock, and
    refuses a take-over whose body names a prior that no longer holds the card
    (then the card is read again and the line rewritten)."""
    need = _rpc.slug(str(body.get("need") or ""))
    for _ in range(CLAIM_TRIES):
        hit = _rpc._card_hit(c, project, need)
        try:
            return _claim_once(c, body, project, need, hit, owner)
        except _StalePrior:
            continue
    raise CoordError(f"claim: {project}/{need} changed volunteer while claiming; nothing changed; run it again")


class _StalePrior(Exception):
    """cmd_claim read another volunteer under the lock than the take-over line names."""


def _claim_once(c: Book, body: dict[str, Any], project: str, need: str, hit: dict[str, Any], owner: str | None) -> Any:
    from agent_coord.server.records import todo as rec_todo

    # Read-only pre-check, main's order (cmd_claim checks the same under the lock).
    _card_moves(c, hit, "claim", project, need)
    # --eta and --msg are stored. A bad eta or an oversize msg refuses
    # before the claim is written (#232).
    eta_raw = str(body.get("eta") or "").strip()
    msg = str(body.get("msg") or "")
    if len(msg) > rec_todo.BODY_MAX:
        raise CoordError("claim: msg would be %s chars (max %s)" % (len(msg), rec_todo.BODY_MAX))
    eta_at = None
    if eta_raw:
        try:
            eta_at = rec_todo.parse_eta(eta_raw)
        except ValueError as e:
            raise CoordError("claim: %s" % e) from e
    take_over = bool(body.get("take_over"))
    who = _stored(owner or "")
    # #325: a card another desk holds is not taken silently. --take-over takes it
    # and the card records the prior volunteer.
    prior = _rpc._desk_slug(c._cn, hit, "volunteer", "assigned")
    if prior == "-" or prior == who:
        prior = ""
    if prior and not take_over:
        raise CoordError(_card_refusal("claimed_by:" + prior, project, need))
    fields = rec_todo.unpack(hit.get("body") or "", hit.get("id"))
    payload = fields["payload"] or {
        "slug": fields["need_id"],
        "detail": fields["detail"],
    }
    if eta_at is not None:
        payload["eta_at"] = eta_at.isoformat(sep=" ", timespec="seconds")
    note = msg.strip()
    lines = ([f"took over from {prior}"] if prior else []) + ([note] if note else [])
    if lines:
        # The card's stored column is the only bound, as for note (#360).
        before = dict(payload)
        prev = str(payload.get("detail") or "")
        extra = "\n".join(lines)
        payload["detail"] = extra if not prev.strip() else prev + "\n" + extra
        refusal = rec_todo.over_budget(before, payload, "claim")
        if refusal:
            raise CoordError(refusal)
    body_s = rec_todo.stored_body(payload) if (eta_at is not None or lines) else None
    try:
        got = _rpc._card_sp(
            c,
            "cmd_claim",
            [_desk_arg(owner), int(hit["id"]), 1 if take_over else 0, prior, body_s],
            project,
            need,
        )
    except CoordError as e:
        if str(e) == _card_refusal("stale_prior", project, need):
            raise _StalePrior() from e
        raise
    rec = {"ok": True, "need_id": need, "id": int(hit["id"]), "status": "claimed", "volunteer": owner}
    prior = _stored(str(got.get("prior_volunteer") or ""))
    if prior:
        rec["prior_volunteer"] = prior
    if eta_at is not None:
        rec["eta_at"] = payload["eta_at"]
    if note:
        rec["note"] = note
    try:
        from agent_coord.server import todo_activity as ta

        did = int(ta.desk_id_for(c._cn, owner) or 0)
        if rec["id"] > 0 and did > 0:
            ta.emit_claim(
                c._cn,
                todo_id=int(rec["id"]),
                desk_id=did,
                take_over=bool(take_over),
                fixture=ta.roster_excluded(project),
            )
    except Exception:
        pass
    _rpc._poke(c, "todo", rec["id"], "claim", owner=owner)
    return rec


def _require_project(cn, project: str) -> None:
    """create todo files a card on a roster that already exists (#214)."""
    from agent_coord.server.records import name as rec_name
    from agent_coord.server.records import tree as rec_tree

    who = _stored(project)
    if not who:
        raise CoordError("todo: project required")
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
    rec = {"project_id": project, "need_id": need, "id": tid, "status": st, "detail": detail}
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
    return rec


def _h_unpark(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    from agent_coord.server.records import todo as rec_todo
    from agent_coord.server.records import tree as rec_tree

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
        rec_tree.add(c._cn, parent_t, parent_id, "todo", tid)
    if not rec_tree.has_parent(c._cn, "todo", tid):
        raise CoordError(
            "unpark: todo has no TREE parent; pass --parent-type and --parent-id to attach it"
        )
    st = rec_todo.normalize_status(str(hit.get("status") or ""), default="open")
    if st != "parked":
        # SP also refuses under the card lock (F186); this is the desk-facing line.
        if st == "open":
            return {"ok": True, "need": need, "status": "open"}  # no-op
        raise CoordError(f"unpark: {project}/{need} is {st}; nothing changed")
    rec_todo.update(c._cn, tid, _stored(owner or ""), status="open")
    rec = {"ok": True, "need": need, "status": "open"}
    try:
        from agent_coord.server import todo_activity as ta

        did = int(ta.desk_id_for(c._cn, owner) or 0)
        if tid > 0 and did > 0:
            ta.emit_unpark(c._cn, todo_id=tid, desk_id=did, fixture=ta.roster_excluded(project))
    except Exception:
        pass
    _rpc._poke(c, "todo", tid, "unpark", owner=owner)
    return rec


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


def _h_yield(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:

    need = _rpc.slug(str(body.get("need") or ""))
    hit = _rpc._card_hit(c, project, need)
    _rpc._card_sp(c, "cmd_unclaim", [_desk_arg(owner), int(hit["id"])], project, need)
    rec = {"ok": True, "need": need, "status": "open"}
    try:
        from agent_coord.server import todo_activity as ta

        tid = int(hit["id"])
        did = int(ta.desk_id_for(c._cn, owner) or 0)
        if tid > 0 and did > 0:
            ta.emit_unclaim(c._cn, todo_id=tid, desk_id=did, fixture=ta.roster_excluded(project))
    except Exception:
        pass
    _rpc._poke(c, "todo", int(hit["id"]), "unclaim", owner=owner)
    return rec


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


def _h_pass(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    """One named step (#615): ship (claimed -> shipped, the volunteer), done
    (shipped -> done, the asker or Admin accepts) or back (done -> shipped -> claimed).
    A step that does not fit the card's status is refused and changes nothing.
    Optional evidence (#867) is kept with a ship or done step. NEED may be a comma list (#19)."""
    step = str(body.get("step") or "ship").strip().lower()
    if step not in ("ship", "done", "back"):
        raise CoordError("pass: step is ship, done or back")
    evidence = str(body.get("evidence") or "").strip()
    return _each_need(body.get("need"), lambda n: _pass_one(c, n, step, project, owner, evidence))


def _pass_one(
    c: Book, raw_need: str, step: str, project: str, owner: str | None, evidence: str = ""
) -> dict[str, Any]:

    need = _rpc.slug(str(raw_need or ""))
    hit = _rpc._card_hit(c, project, need)
    got = _rpc._card_sp(
        c,
        "cmd_pass",
        [_desk_arg(owner), int(hit["id"]), step, evidence or None],
        project,
        need,
    )
    nxt = str(got.get("status") or "")
    rec = {"ok": True, "need": need, "status": nxt, "was": str(got.get("was") or ""), "id": int(hit["id"])}
    # #867: the card's evidence after the step (a done keeps the ship's; a back step clears it).
    if got.get("evidence"):
        rec["evidence"] = str(got["evidence"])
    try:
        from agent_coord.server import todo_activity as ta
        from agent_coord.server.transition_enums import State as TrState

        tid = int(rec["id"])
        did = int(ta.desk_id_for(c._cn, owner) or 0)
        fx = ta.roster_excluded(project)
        was = str(rec.get("was") or "")
        if tid > 0 and did > 0:
            if step == "ship":
                ta.emit_ship(c._cn, todo_id=tid, desk_id=did, fixture=fx)
            elif step == "done":
                ta.emit_done(c._cn, todo_id=tid, desk_id=did, fixture=fx)
            elif step == "back":
                src = {
                    "done": TrState.done,
                    "shipped": TrState.shipped,
                    "claimed": TrState.claimed,
                    "open": TrState.open,
                }.get(was)
                dst = {
                    "shipped": TrState.shipped,
                    "claimed": TrState.claimed,
                    "open": TrState.open,
                }.get(nxt)
                if src is not None and dst is not None:
                    ta.emit_pass_back(
                        c._cn, todo_id=tid, desk_id=did, from_state=src, to_state=dst, fixture=fx
                    )
    except Exception:
        pass
    _rpc._poke(c, "todo", rec["id"], "pass", owner=owner)
    return rec


def _done_when(c: Book, card_id: int, project: str, need: str, raw: Any, owner: str | None) -> dict[str, Any]:
    """Set or clear the card's acceptance line (#867). The SP checks asker or Admin and not done."""

    text = str(raw or "").strip()
    if len(text) > DONE_WHEN_MAX:
        raise CoordError(
            "done-when would be %s chars (max %s); refused, nothing changed" % (len(text), DONE_WHEN_MAX)
        )
    got = _rpc._card_sp(c, "cmd_card_accept", [_desk_arg(owner), card_id, text], project, need)
    return {"ok": True, "need": need, "id": card_id, "done_when": got.get("done_when")}


def _h_glance(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    """The office glance, computed live: one summary row, newest 30 activity rows."""
    from agent_coord.server.beta_client import read_glance

    return read_glance(c._cn)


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


def _h_probe_delete(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    """Test-only (#160): soft-delete the caller's own t-<8 hex> todo or score."""
    from agent_coord.server import probe_delete

    return probe_delete.handle(c, body, project, owner)
