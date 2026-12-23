# -*- coding: utf-8 -*-
"""score reads: the series, the roster glance, the cards-per-day rollup and the
errors block read at request time.
"""
from __future__ import annotations

from typing import Any

from agent_coord.server.book import Book

import agent_coord.server.api.mill.rpc as _rpc
from .rosters import _stored

# Card 1289: the window of the per-card and per-PR tw run rollup on the cards score view.
TW_ROLLUP_DAYS = 30


def _cards_score_view(c: "Book", shaped: dict, project: str, owner: str | None) -> dict:
    """Card 955: attach cards/day and guards from today's evidence; surface commands-used."""
    from agent_coord.server.records import score as rec_score

    out = dict(shaped)
    try:
        doc = rec_score.cards_day_evidence(c._cn, project) or {}
    except Exception:
        doc = {}
    shipped = int(doc.get("shipped") or 0)
    out["cards_per_day"] = shipped
    lead_n = int(doc.get("lead_n") or 0)
    lead_sum = int(doc.get("lead_sum") or 0)
    eta_n = int(doc.get("eta_n") or 0)
    eta_sum = int(doc.get("eta_sum") or 0)
    actual_sum = int(doc.get("actual_sum") or 0)
    out["guards"] = {
        "median_lead_min": (lead_sum // lead_n) if lead_n else None,
        "eta_vs_actual": {
            "eta_avg_min": (eta_sum // eta_n) if eta_n else None,
            "actual_avg_min": (actual_sum // eta_n) if eta_n else None,
            "n": eta_n,
        },
        "doing_min": int(doc.get("doing_sum") or 0),
        "size_mix": {
            "claimed": int(doc.get("claimed") or 0),
            "started": int(doc.get("started") or 0),
            "passed": int(doc.get("passed") or 0),
            "shipped": shipped,
            "avg_eta_min": (eta_sum // eta_n) if eta_n else None,
        },
    }
    try:
        cmds = rec_score.system_commands_today(c._cn, _stored(owner or ""))
    except Exception:
        cmds = None
    if cmds is not None:
        out["commands_used"] = cmds
    # Card 1289: tw run bytes and minutes per card and per PR, office-wide, read at request time.
    from agent_coord.server.records import doing as rec_doing

    out["tw_runs"] = {"days": TW_ROLLUP_DAYS, **{
        "by_" + by: rec_doing.run_rollup(c._cn, by, days=TW_ROLLUP_DAYS) for by in rec_doing.RUN_ROLLUP_KEYS
    }}
    if not out.get("unit"):
        out["unit"] = "cards/day"
    return out


# Card 1303: the doing-error counts ride the per-desk score that records how tw runs end.
DOING_ERRORS_SCORE = "doing.task.end_reason"


def _with_doing_errors(c: "Book", one: dict) -> dict:
    """Add the errors block (read at request time) for the score's owner desk. Read-only, no wake."""
    from agent_coord.server import todo_activity as ta
    from agent_coord.server.records import doing_errors

    did = ta.desk_id_for(c._cn, one.get("owner"))
    if did is None:
        return one
    return {**one, "errors": doing_errors.desk_errors(c._cn, did)}


def _h_score(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    """#288 / card 1021: NAME reads the series; neither lists the roster.
    A NAME several desks record reads as the caller's own series when it has one.
    Desk VALUE / define / retire writes are refused; the server tick writes points."""
    from agent_coord.helpers.errors import CoordError
    from agent_coord.server import score_series as ss
    from agent_coord.server.records import score as rec_score

    name = str(body.get("name") or body.get("kpi") or "").strip()
    raw = body.get("value")
    roster = _stored(project)
    has_value = raw is not None and str(raw).strip() != ""
    at = str(body.get("at") or "").strip() or None
    # Card 1021: desks only read. Server ticks / admin_upsert write points.
    target_early = body.get("target")
    better_early = str(body.get("better") or "").strip() or None
    unit_early = str(body.get("unit") or "").strip() or None
    defining = bool(
        name
        and (
            (target_early is not None and str(target_early).strip() != "")
            or better_early is not None
            or unit_early is not None
        )
    )
    note_early = str(body.get("note") or "")
    if has_value or body.get("retire") or defining or at or note_early.strip():
        hint = f"mill score {project}" + (f" {name}" if name else "")
        raise CoordError(f"score: desks only read scores; use {hint}")
    limit = int(body.get("limit") or 10)
    if name:
        rows = rec_score.points(c._cn, roster, name, max(limit, ss.TREND_POINTS))
        got = ss.shape(rows, limit)
        if not got:
            # Card 980: mail activity views are derived from transition rows; no point series required.
            if name in (
                "mail.send_to_wake_ms",
                "mail.wake_to_answer_ms",
                "mail.re_rings_n",
                "mail.never_answered_n",
                "send-to-wake",
                "wake-to-answer",
                "re-rings",
                "never-answered",
            ):
                from agent_coord.server import mail_activity as ma

                did = ma.desk_id_for(c._cn, owner)
                return ma.score_view_for_name(c._cn, name, desk_id=did)
            from agent_coord.server import hold_activity as ha

            if name in ha.SCORE_NAMES:

                did = ha.desk_id_for(c._cn, owner)
                return ha.score_view_for_name(c._cn, name, desk_id=did)
            if name in (
                "todo.open_to_claim_ms",
                "todo.claim_to_ship_ms",
                "todo.ship_to_done_ms",
                "todo.open_age_ms",
                "todo.claimed_age_ms",
                "todo.open_n",
                "todo.claimed_n",
                "open-cards-open-to-claim",
                "open-cards-claim-to-ship",
                "open-cards-ship-to-done",
                "open-cards-open-age",
                "open-cards-claimed-age",
                "open-cards-open-n",
                "open-cards-claimed-n",
            ):
                from agent_coord.server import todo_activity as ta

                did = ta.desk_id_for(c._cn, owner)
                return ta.score_view_for_name(c._cn, name, desk_id=did)
            if name in (
                "connect.startup_ms",
                "connect.session_ms",
                "connect.drop_n",
                "connect.reconnect_n",
                "connect-startup",
                "connect-session",
                "connect-drop",
                "connect-reconnect",
            ):
                from agent_coord.server import connect_activity as ca

                did = ca.desk_id_for(c._cn, owner)
                return ca.score_view_for_name(c._cn, name, desk_id=did)
            raise CoordError(f"score: no score {name} on {project}; see mill help score for its names (mill score {project} lists every series and is long)")
        # One series per desk that records NAME: the caller's own when it has one, else the first.
        me = _stored(owner or "")
        mine = [g for g in got if g.get("owner") == me]
        one = mine[0] if mine else got[0]
        base = one
        # Card 1593: a roster-owned series (cards) is nobody's own and not another desk's.
        own_missing = not mine and not any(g.get("owner") == roster for g in got)
        if name == "cards":
            one = _cards_score_view(c, one, project, owner)
        if name == DOING_ERRORS_SCORE:
            one = _rpc._with_doing_errors(c, one)
        if name in ("wasted-wake", "wasted_wake", "mill-office.wasted_wake_n"):
            try:
                from agent_coord.server import wasted_wake

                one = dict(one)
                one.update(wasted_wake.score_view(owner if "office" not in name else None))
            except Exception:
                pass
        if name in (
            "mail.send_to_wake_ms",
            "mail.wake_to_answer_ms",
            "mail.re_rings_n",
            "mail.never_answered_n",
            "send-to-wake",
            "wake-to-answer",
            "re-rings",
            "never-answered",
        ):
            try:
                from agent_coord.server import mail_activity as ma

                one = dict(one)
                did = ma.desk_id_for(c._cn, owner)
                one.update(ma.score_view_for_name(c._cn, name, desk_id=did))
            except Exception:
                pass
        if name in (
            "hold.held_ms",
            "hold.contention_n",
            "hold.force_taken_n",
            "hold-held",
            "hold-contention",
            "hold-force-taken",
        ):
            try:
                from agent_coord.server import hold_activity as ha

                one = dict(one)
                did = ha.desk_id_for(c._cn, owner)
                one.update(ha.score_view_for_name(c._cn, name, desk_id=did))
            except Exception:
                pass
        if name in (
            "todo.open_to_claim_ms",
            "todo.claim_to_ship_ms",
            "todo.ship_to_done_ms",
            "todo.open_age_ms",
            "todo.claimed_age_ms",
            "todo.open_n",
            "todo.claimed_n",
            "open-cards-open-to-claim",
            "open-cards-claim-to-ship",
            "open-cards-ship-to-done",
            "open-cards-open-age",
            "open-cards-claimed-age",
            "open-cards-open-n",
            "open-cards-claimed-n",
        ):
            try:
                from agent_coord.server import todo_activity as ta

                one = dict(one)
                did = ta.desk_id_for(c._cn, owner)
                one.update(ta.score_view_for_name(c._cn, name, desk_id=did))
            except Exception:
                pass
        if name in (
            "connect.startup_ms",
            "connect.session_ms",
            "connect.drop_n",
            "connect.reconnect_n",
            "connect-startup",
            "connect-session",
            "connect-drop",
            "connect-reconnect",
        ):
            try:
                from agent_coord.server import connect_activity as ca

                one = dict(one)
                did = ca.desk_id_for(c._cn, owner)
                one.update(ca.score_view_for_name(c._cn, name, desk_id=did))
            except Exception:
                pass
        # Card 1593: the asker's own series first, in full; every other desk's one line, no points.
        others = ss.other_desks(rows, {me, roster})
        if own_missing and one is base:
            return {
                "score": name,
                "note": f"{owner or 'you'} has no series named {name} on {project}; other desks record it",
                "others": others,
            }
        if others:
            one = {**one, "others": others}
        return one
    shaped = ss.shape(rec_score.points(c._cn, roster, "", ss.TREND_POINTS), 0)
    out = {"roster": project, "scores": shaped}
    try:
        cmds = rec_score.system_commands_today(c._cn, _stored(owner or ""))
    except Exception:
        cmds = None
    if cmds is not None:
        out["commands_used"] = cmds
    return out
