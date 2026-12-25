# -*- coding: utf-8 -*-
"""card transitions: assign, claim, yield, and pass."""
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
from .lifecycle import _card_moves, _card_refusal, _desk_arg, _each_need


CLAIM_TRIES = 3

class _StalePrior(Exception):
    """cmd_claim read another volunteer under the lock than the take-over line names."""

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
        # Card 1332: a self re-claim (already claimed by this desk) changes nothing and
        # writes no open->claimed row, as todo.pml invariant 3 says.
        self_reclaim = (
            not take_over
            and str(got.get("prior_status") or "") == "claimed"
            and bool(int(got.get("prior_self") or 0))
        )
        if rec["id"] > 0 and did > 0 and not self_reclaim:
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
