"""Event detail shaping, admin alerts, fanout, and emit."""

from __future__ import annotations

import json
import time
from agent_coord.const import CONST_ADMIN, CONST_ROSTER
from agent_coord.server.redact import redact_format

import agent_coord.server.push as _push


def _cheap_detail(cn, type: str, id: int, watchers: list[dict], *, when: str = "") -> str:
    """NULL watcher.hint default: what/when/state, light tree crumbs, watcher count. No body dump.

    state comes from mill_activity_get (same rule as mill_activity_select): deleted
    (any type), sent (live letter), or None. One primary-key read, not the newest 40 rows.
    """
    import json as _json

    what = str(type or "")
    stamp = str(when or "")
    when = ""
    state = None
    crumbs: list[dict] = []
    try:
        from agent_coord.server.records import activity as rec_activity

        r = rec_activity.get(cn, what, int(id))
        if r:
            when = str(r.get("updated") or r.get("created") or "")
            state = r.get("state") or None
    except Exception:
        pass
    if stamp:
        when = stamp
    try:
        cur = cn.cursor(dictionary=True)
        try:
            cur.execute(
                "SELECT name_id, lft, rgt FROM tree WHERE type=%s AND id=%s LIMIT 3",
                (what, int(id)),
            )
            for r in cur.fetchall() or []:
                crumbs.append(
                    {
                        "tree": int(r.get("name_id") or 0),
                        "lft": int(r.get("lft") or 0),
                        "rgt": int(r.get("rgt") or 0),
                    }
                )
        finally:
            cur.close()
    except Exception:
        pass
    return _json.dumps(
        {
            "what": what,
            "id": int(id),
            "when": when,
            "state": state,
            "watchers": len(watchers or []),
            "tree": crumbs,
        },
        default=str,
        separators=(",", ":"),
    )[:4096]


def mill_admin_alert(cn, text: str, *, command: str = "") -> None:
    """Backchannel/API host faults -> MAIL dest Admin (W3). Not CoordError 400s."""
    v = (command or "").strip().lower()
    if v in ("heartbeat", "session"):
        return
    try:
        from agent_coord.server.records import mail as rec_mail
        from agent_coord.server.records import member as rec_member

        rows = rec_member.select(cn, CONST_ADMIN, "", CONST_ROSTER)
        if not rows:
            return
        src = str(rows[0].get("desk") or "").strip()
        if not src:
            return
        from agent_coord.server.redact import redact_text

        body = redact_text(text or "mill-wall")[0][:4000]
        from agent_coord.server.admin.guard import office_name

        ins = rec_mail.insert(cn, office_name(cn), src, CONST_ADMIN, body, 0, dst_kind=CONST_ROSTER)
        mid = int((ins[0] or {}).get("id") or 0) if ins else 0
        if mid:
            from agent_coord.server.mail_push import push_mail

            push_mail(cn, mid)
    except Exception as e:
        _push._log.warning("%s", redact_format("mill_admin_alert: %s", e))


def fanout(
    cn,
    type: str,
    id: int,
    hint: str,
    *,
    rows: list[dict] | None = None,
    skip_desk: str = "",
    when: str = "",
) -> list[dict]:
    """After a records write: poke watchers (ws / webhook / poll no-op).

    skip_desk leaves out the desk whose own act caused the write. Its /ws connect
    runs before its socket sits in the Hub, so without this the desk's own DOING
    would be queued as missed and handed straight back in its connect sync.

    rows, when passed, is the watcher list to poke. probe-delete reads it before
    the delete procedure drops those rows, then stamps, then pokes (#185).

    when, when passed, is the hint time; a write that leaves the activity row
    alone (a label) passes its own time so the hint is not stale (#280).

    Inside a request transaction (#818) the pokes wait for its commit and are
    dropped if it rolls back; the return is then [].
    """
    import time

    from agent_coord.server.records.db import after_commit, in_request_tx

    if in_request_tx(cn):
        after_commit(cn, lambda: _push.fanout(cn, type, id, hint, rows=rows, skip_desk=skip_desk, when=when))
        return []
    t0 = time.perf_counter()
    try:
        from agent_coord.server.wake import post_desk
        from agent_coord.server.records import watcher as rec_w

        if rows is None:
            rows = rec_w.select(cn, type, int(id)) or []
        else:
            rows = list(rows)
        cheap = _push._cheap_detail(cn, type, int(id), rows, when=when)
        n_sit = n_hook = n_miss = 0
        skip_keys = _push._desk_room_keys(skip_desk) if skip_desk else []
        for row in rows:
            try:
                desk = str(row.get("desk") or "")
                if skip_keys and _push._desk_room_keys(desk) == skip_keys:
                    continue
                mode = str(row.get("delivery_mode") or "polling")
                url = str(row.get("endpoint_url") or "")
                wh = row.get("hint")
                detail = str(wh).strip() if wh not in (None, "") else cheap
                # hint stays type.upper() for route_key; detail = per-listener recipe
                from agent_coord.server.mill_json import stamp_mill

                payload = stamp_mill({"type": type, "id": int(id), "hint": hint, "detail": detail})
                from agent_coord.server.poke_key import FIELD, hint_key

                payload[FIELD] = hint_key(type, int(id), desk)
                keys = _push._desk_room_keys(desk)
                report = {
                    "kind": "hint",
                    "type": type,
                    "id": int(id),
                    "hint": hint,
                    "detail": detail,
                }
                from agent_coord.server.records import push as rec_push

                # #832 / card 1098 item 5: row goes in first as queued. A real miss
                # (not sitting) flips queued->missed (owed); a live send marks sent.
                rid = 0
                try:
                    rid = rec_push.row_id(rec_push.put(cn, desk, "hint", report, "queued"))
                except Exception as e:
                    _push._bc_log(f"push log err desk={desk} kind=hint err={e}")
                sitting = any(k in _push.HUB.rooms for k in keys)
                if sitting:
                    n_sit += 1
                    try:
                        _push._notify_rooms(keys or [desk], payload, row=(desk, rid))
                    except Exception as e:
                        _push._mark_error(cn, rid)
                        _push._bc_log(f"fanout notify err desk={desk} err={e}")
                elif mode == "webhook" and url:
                    # Real miss: owed hop, then doorbell. Connect sync still hands it over.
                    try:
                        if rid:
                            rec_push.mark(cn, rid, "missed")
                    except Exception as e:
                        _push._bc_log(f"push mark err desk={desk} kind=hint err={type(e).__name__}")
                    try:
                        got = post_desk(cn, desk, payload, hint_id=int(id), wake_id=rid)
                    except Exception as e:
                        got = "error"
                        _push._bc_log(f"webhook desk={desk} id={id} err={type(e).__name__}")
                    if got in ("sent", "error"):
                        n_hook += 1
                    else:
                        n_miss += 1
                    # post_desk logged this desk's wake line (#625).
                else:
                    n_miss += 1
                    try:
                        if rid:
                            rec_push.mark(cn, rid, "missed")
                    except Exception as e:
                        _push._bc_log(f"push mark err desk={desk} kind=hint err={type(e).__name__}")
                    _push._bc_log(f"fanout miss desk={desk} type={type} id={id} hint={hint} mode={mode}")
            except Exception as e:
                _push._bc_log(f"fanout row err type={type} id={id} err={e}")
        ms = (time.perf_counter() - t0) * 1000.0
        _push._bc_log(
            f"fanout type={type} id={id} hint={hint} watchers={len(rows)} sit={n_sit} hook={n_hook} miss={n_miss} ms={ms:.1f}"
        )
        frame_b = len(json.dumps({"type": type, "id": int(id), "hint": hint, "detail": cheap}, default=str).encode("utf-8"))
        _push.perf_log(
            "fanout",
            ms,
            type=type,
            id=id,
            hint=hint,
            watchers=len(rows),
            sit=n_sit,
            miss=n_miss,
            frame_b=frame_b,
        )
        return rows
    except Exception as e:
        try:
            _push.perf_log("fanout", (time.perf_counter() - t0) * 1000.0, type=type, id=id, ok=0, err=str(e)[:160])
        except Exception:
            pass
        _push._bc_log(f"fanout fail type={type} id={id} hint={hint} err={e}")
        try:
            _push.mill_admin_alert(cn, f"fanout {type} {id}: {e}", command="fanout")
        except Exception:
            pass
        return []


def _notify_rooms(rooms: list[str], frame: dict, row: tuple | None = None) -> None:
    """One /ws send. If the frame has an idempotency key, a raised send retries once.

    row (#832): (desk, push_queue id); the broadcast marks that row sent.
    """
    from agent_coord.server.poke_key import FIELD

    idem = str((frame or {}).get(FIELD) or "")
    extra = {"row": row} if row and row[1] else {}  # no stored row: nothing to settle
    for room in rooms:
        try:
            _push.HUB.notify(room, frame, **extra)
        except Exception:
            if not idem:
                raise
            _push.HUB.notify(room, frame, **extra)


def _mark_error(cn, rid: int) -> None:
    """#832: a live send that raised leaves its row as error (still waiting)."""
    try:
        from agent_coord.server.records import push as rec_push

        rec_push.mark(cn, rid, "error")
    except Exception as e:
        _push._bc_log(f"push mark err id={rid} err={type(e).__name__}")


def emit(cn, desk: str, kind: str, payload: dict, *, reason: str = "addressed", room: str | None = None) -> str:
    """Hand one async item to a sitting socket, and keep it for the sync report.

    Card 1098 item 5: put as queued first. Return is sent | missed | error | queued
    (deferred inside a #818 request transaction). Addressed (or receipt-pending)
    with no live socket flips queued->missed (owed) before the wake POST. A room
    copy that is not sitting stays queued until sync (no owed hop, no POST).
    """
    from agent_coord.server.mill_json import stamp_mill
    from agent_coord.server.poke_key import FIELD, letter_key, receipt_key
    from agent_coord.server.records import push as rec_push
    from agent_coord.server.records.db import after_commit, in_request_tx

    if in_request_tx(cn):
        # #818: the letter goes out after its command commits, never for a rolled-back one.
        after_commit(cn, lambda: _push.emit(cn, desk, kind, payload, reason=reason, room=room))
        return "deferred"
    frame = dict(payload)
    frame.setdefault("kind", kind)
    who = str(desk or "").strip()
    mid = int(frame.get("id") or 0)
    live = dict(frame)
    if kind == "receipt":
        live[FIELD] = receipt_key(mid, who)
    else:
        live[FIELD] = letter_key(mid, who)
    if reason == "room":
        # #627: kept on the stored row only, so a later wake knows the burst
        # held no addressed item; take() drops it before the sync.
        frame[rec_push.WAKE_REASON] = "room"
    # #832 / card 1098 item 5: row goes in first as queued so a fast sync finds it.
    rid = 0
    try:
        rid = rec_push.row_id(rec_push.put(cn, desk, kind, frame, "queued"))
    except Exception as e:
        _push._bc_log(f"push log err desk={desk} kind={kind} err={e}")
    outcome = "queued"
    keys = _push._desk_room_keys(desk)
    sitting = any(k in _push.HUB.rooms for k in keys)
    # Receipt dests arrive as reason=addressed via mail_push.wake_reason_for_dest
    # (card 1093); no per-letter receipt override needed.
    real_miss = reason == "addressed" or kind in ("hint", "receipt")
    webhook = _push._webhook_delivery(cn, desk)
    if sitting:
        try:
            _push._notify_rooms(keys or [desk], stamp_mill(live), row=(who, rid))
            outcome = "sent"
        except Exception as e:
            outcome = "error"
            _push._mark_error(cn, rid)
            _push._bc_log(f"push notify err desk={desk} kind={kind} err={e}")
    elif real_miss:
        # websocket with no socket: owed until the next connect. No POST.
        try:
            if rid:
                rec_push.mark(cn, rid, "missed")
        except Exception as e:
            _push._bc_log(f"push mark err desk={desk} kind={kind} err={type(e).__name__}")
        outcome = "missed"
    # Room copies stay queued. A webhook POST is only for an addressed item.
    if webhook and reason != "room" and kind in ("mail", "receipt", "hint"):
        # The join said webhook. POST even when a socket is up.
        try:
            from agent_coord.server.wake import post_desk

            post_desk(
                cn,
                desk,
                live,
                hint_id=mid,
                reason=reason,
                room=room,
                wake_id=rid,
            )
        except Exception as e:
            _push._bc_log(f"webhook desk={desk} kind={kind} err={type(e).__name__}")
    # else: room copy, not sitting - stays queued until sync; no owed, no POST.
    return outcome
