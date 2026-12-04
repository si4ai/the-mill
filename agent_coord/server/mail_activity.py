"""Card 980: mail feature transitions + score views (no new schema).

Emits into shared `transition` via mill_transition_put. Meta carries only
small tokens (counts/flags) - never bodies, names, or hosts.
"""
from __future__ import annotations

import statistics
from typing import Any

from agent_coord.server import transition as tr
from agent_coord.server.transition_enums import ActivityType, Reason, State

KPI_SEND_WAKE = "mail.send_to_wake_ms"
KPI_WAKE_ANSWER = "mail.wake_to_answer_ms"
KPI_RE_RINGS = "mail.re_rings_n"
KPI_NEVER = "mail.never_answered_n"

SCORE_NAMES = {
    KPI_SEND_WAKE,
    KPI_WAKE_ANSWER,
    KPI_RE_RINGS,
    KPI_NEVER,
    "send-to-wake",
    "wake-to-answer",
    "re-rings",
    "never-answered",
}


def join_key(mail_id: int, desk_id: int) -> str:
    return f"letter:{int(mail_id)}:{int(desk_id)}"


def _safe_put(cn, **kw) -> None:
    try:
        tr.put(cn, **kw)
    except Exception:
        # Instrumentation must not break mail. Unknown edges / SP gaps stay soft.
        pass


def emit_send(
    cn,
    *,
    mail_id: int,
    sender_desk_id: int,
    recipient_desk_ids: list[int],
) -> None:
    """M1 sender live + M1r recipient unread (join_key per recipient)."""
    mid = int(mail_id)
    sid = int(sender_desk_id)
    _safe_put(
        cn,
        activity_type=ActivityType.mail,
        activity_id=mid,
        from_state=State.none,
        to_state=State.live,
        reason=Reason.send_or_queue,
        desk_id=sid,
        role="sender",
        join_key=join_key(mid, sid),
        meta={"n_recipients": len(recipient_desk_ids)},
    )
    for rid in recipient_desk_ids:
        rid = int(rid)
        if rid <= 0:
            continue
        _safe_put(
            cn,
            activity_type=ActivityType.mail,
            activity_id=mid,
            from_state=State.none,
            to_state=State.unread,
            reason=Reason.send_or_queue,
            desk_id=rid,
            role="recipient",
            join_key=join_key(mid, rid),
            meta=None,
        )


def emit_mark(cn, *, mail_id: int, desk_id: int, was_read: bool = False) -> None:
    """M3 unread -> handled; M6 handled -> handled when the desk had already read it."""
    mid = int(mail_id)
    did = int(desk_id)
    _safe_put(
        cn,
        activity_type=ActivityType.mail,
        activity_id=mid,
        from_state=State.handled if was_read else State.unread,
        to_state=State.handled,
        reason=Reason.mark,
        desk_id=did,
        role="recipient",
        join_key=join_key(mid, did),
        meta=None,
    )


def emit_thread_read(cn, *, mail_id: int, desk_id: int) -> None:
    """M4 unread -> handled: a whole-letter mail-thread read stamped the row (card 1451)."""
    mid = int(mail_id)
    did = int(desk_id)
    _safe_put(
        cn,
        activity_type=ActivityType.mail,
        activity_id=mid,
        from_state=State.unread,
        to_state=State.handled,
        reason=Reason.thread_read,
        desk_id=did,
        role="recipient",
        join_key=join_key(mid, did),
        meta=None,
    )


def emit_delivered(cn, *, mail_id: int, desk_id: int) -> None:
    """M10 live -> delivered."""
    mid = int(mail_id)
    did = int(desk_id)
    _safe_put(
        cn,
        activity_type=ActivityType.mail,
        activity_id=mid,
        from_state=State.live,
        to_state=State.delivered,
        reason=Reason.delivered,
        desk_id=did,
        role="recipient",
        join_key=join_key(mid, did),
        meta=None,
    )


def emit_woken(cn, *, mail_id: int, desk_id: int) -> None:
    """M11 delivered -> woken (re-rings reuse the same edge)."""
    mid = int(mail_id)
    did = int(desk_id)
    _safe_put(
        cn,
        activity_type=ActivityType.mail,
        activity_id=mid,
        from_state=State.delivered,
        to_state=State.woken,
        reason=Reason.woken,
        desk_id=did,
        role="recipient",
        join_key=join_key(mid, did),
        meta=None,
    )


def emit_answered(cn, *, mail_id: int, desk_id: int, was_read: bool = False) -> None:
    """M12 unread -> answered (reply before mark); M12 handled -> answered when the desk had read it (card 1454)."""
    mid = int(mail_id)
    did = int(desk_id)
    _safe_put(
        cn,
        activity_type=ActivityType.mail,
        activity_id=mid,
        from_state=State.handled if was_read else State.unread,
        to_state=State.answered,
        reason=Reason.answered,
        desk_id=did,
        role="actor",
        join_key=join_key(mid, did),
        meta=None,
    )


def node_recipients(cn, mail_id: int) -> dict[tuple[int, int], bool]:
    """(letter id, desk id) -> still unread, for a letter and every letter under it on its room tree.

    The node `mill add|remove mail:ID WHO` changes (sp_mail.sql mill_mail_to_node_put). Best effort: {} on a failure.
    """
    try:
        cur = cn.cursor()
        cur.execute(
            "SELECT mt.id, mt.desk_id, mt.opened IS NULL FROM mail_to mt WHERE mt.type = 'mail' AND mt.id IN ("
            " SELECT m.id FROM mail m WHERE m.type = 'mail' AND (m.id = %s OR m.id IN ("
            "  SELECT c.id FROM tree t JOIN tree c ON c.name_id = t.name_id AND c.lft > t.lft AND c.rgt < t.rgt"
            "   AND c.type = 'mail' WHERE t.type = 'mail' AND t.id = %s)))",
            (int(mail_id), int(mail_id)),
        )
        return {(int(a), int(b)): bool(u) for a, b, u in cur.fetchall()}
    except Exception:
        return {}
    finally:
        try:
            cur.close()
        except Exception:
            pass


def log_node_recipient_change(cn, mail_id: int, before: dict[tuple[int, int], bool]) -> None:
    """Write the rows an add or remove caused, from the diff against `before` (card 1454).

    A new unread row is none -> unread add_recipient. A row gone is unread|handled -> removed remove_recipient.
    A new row on a letter below the node arrives already opened (backfill); no edge covers that, so it logs nothing.
    """
    after = node_recipients(cn, mail_id)
    if not before and not after:
        return
    for (mid, did), unread in sorted(after.items()):
        if (mid, did) not in before and unread:
            emit_add_recipient(cn, mail_id=mid, desk_id=did)
    for (mid, did), unread in sorted(before.items()):
        if (mid, did) not in after:
            emit_remove_recipient(cn, mail_id=mid, desk_id=did, was_read=not unread)


def emit_add_recipient(cn, *, mail_id: int, desk_id: int) -> None:
    """M10 none -> unread: `mill add mail:ID WHO` put a desk on a letter (card 1454)."""
    mid = int(mail_id)
    did = int(desk_id)
    if mid <= 0 or did <= 0:
        return
    _safe_put(
        cn,
        activity_type=ActivityType.mail,
        activity_id=mid,
        from_state=State.none,
        to_state=State.unread,
        reason=Reason.add_recipient,
        desk_id=did,
        role="recipient",
        join_key=join_key(mid, did),
        meta=None,
    )


def emit_remove_recipient(cn, *, mail_id: int, desk_id: int, was_read: bool) -> None:
    """M11 unread|handled -> removed: `mill remove mail:ID WHO` took a desk off a letter (card 1454)."""
    mid = int(mail_id)
    did = int(desk_id)
    if mid <= 0 or did <= 0:
        return
    _safe_put(
        cn,
        activity_type=ActivityType.mail,
        activity_id=mid,
        from_state=State.handled if was_read else State.unread,
        to_state=State.removed,
        reason=Reason.remove_recipient,
        desk_id=did,
        role="recipient",
        join_key=join_key(mid, did),
        meta=None,
    )


def _fetch(cn, desk_id: int | None) -> list[dict[str, Any]]:
    cur = cn.cursor(dictionary=True)
    try:
        if desk_id is None or int(desk_id) <= 0:
            cur.execute(
                "SELECT id, activity_id, from_state, to_state, reason, desk_id, join_key, at"
                " FROM transition WHERE activity_type='mail' ORDER BY id"
            )
        else:
            cur.execute(
                "SELECT id, activity_id, from_state, to_state, reason, desk_id, join_key, at"
                " FROM transition WHERE activity_type='mail' AND desk_id=%s ORDER BY id",
                (int(desk_id),),
            )
        return list(cur.fetchall())
    finally:
        cur.close()


def _ms(a, b) -> float | None:
    if a is None or b is None:
        return None
    try:
        return max(0.0, (b - a).total_seconds() * 1000.0)
    except Exception:
        return None


def _summary(vals: list[float]) -> dict[str, Any] | None:
    if not vals:
        return None
    vals = sorted(float(v) for v in vals)
    return {
        "n": len(vals),
        "median": int(statistics.median(vals)),
        "worst": int(vals[-1]),
        "unit": "ms",
    }


def score_view(cn, desk_id: int | None = None) -> dict[str, Any]:
    """Median + worst latencies, re-rings, never-answered from transition rows.

    Empty samples are omitted (card 1019), not published as 0.
    """
    rows = _fetch(cn, desk_id)
    by_key: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        jk = str(r.get("join_key") or "")
        if not jk.startswith("letter:"):
            continue
        by_key.setdefault(jk, []).append(r)

    send_wake: list[float] = []
    wake_answer: list[float] = []
    re_rings = 0
    never = 0

    for jk, events in by_key.items():
        first_in = None
        woken_times: list = []
        answered_at = None
        for e in events:
            to = str(e.get("to_state") or "")
            at = e.get("at")
            if to in ("live", "unread", "delivered") and first_in is None:
                first_in = at
            if to == "woken":
                woken_times.append(at)
            if to == "answered" and answered_at is None:
                answered_at = at
        if woken_times:
            if len(woken_times) > 1:
                re_rings += len(woken_times) - 1
            ms = _ms(first_in, woken_times[0])
            if ms is not None:
                send_wake.append(ms)
            if answered_at is not None:
                ms2 = _ms(woken_times[0], answered_at)
                if ms2 is not None:
                    wake_answer.append(ms2)
            else:
                never += 1
        elif first_in is not None and answered_at is None:
            # delivered/unread with no wake and no answer
            if any(str(e.get("to_state")) in ("delivered", "unread", "live") for e in events):
                never += 1

    out: dict[str, Any] = {"unit": "mail"}
    sw = _summary(send_wake)
    if sw is not None:
        out["send_to_wake_ms"] = sw
    wa = _summary(wake_answer)
    if wa is not None:
        out["wake_to_answer_ms"] = wa
    if re_rings > 0:
        out["re_rings"] = {"n": re_rings, "unit": "count"}
    elif re_rings == 0 and send_wake:
        # measured zero re-rings when we had wakes
        out["re_rings"] = {"n": 0, "unit": "count"}
    if never > 0:
        out["never_answered"] = {"n": never, "unit": "count"}
    elif send_wake or wake_answer:
        out["never_answered"] = {"n": 0, "unit": "count"}
    return out


def score_view_for_name(cn, name: str, desk_id: int | None = None) -> dict[str, Any]:
    """Shape one KPI for mill score NAME."""
    view = score_view(cn, desk_id=desk_id)
    key = {
        KPI_SEND_WAKE: "send_to_wake_ms",
        "send-to-wake": "send_to_wake_ms",
        KPI_WAKE_ANSWER: "wake_to_answer_ms",
        "wake-to-answer": "wake_to_answer_ms",
        KPI_RE_RINGS: "re_rings",
        "re-rings": "re_rings",
        KPI_NEVER: "never_answered",
        "never-answered": "never_answered",
    }.get(name)
    if not key:
        return {}
    part = view.get(key)
    if part is None:
        return {"score": name, "missing": True}
    out = {"score": name, **part}
    return out


def desk_id_for(cn, desk: str | None) -> int | None:
    if not desk:
        return None
    cur = cn.cursor()
    try:
        cur.execute(
            "SELECT id FROM name WHERE type='desk' AND name=%s AND deleted IS NULL LIMIT 1",
            (str(desk).strip(),),
        )
        row = cur.fetchone()
        return int(row[0]) if row else None
    finally:
        cur.close()


def emit_body_replace(cn, *, mail_id: int, desk_id: int) -> None:
    """M15 handled -> unread: a body replace cleared this desk's opened mark (card 1469)."""
    mid = int(mail_id)
    did = int(desk_id)
    _safe_put(
        cn,
        activity_type=ActivityType.mail,
        activity_id=mid,
        from_state=State.handled,
        to_state=State.unread,
        reason=Reason.body_replace,
        desk_id=did,
        role="recipient",
        join_key=join_key(mid, did),
        meta=None,
    )
