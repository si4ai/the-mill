"""Off-loop row settlement and unread/waiting wake ringing."""

from __future__ import annotations

import asyncio
import threading

import agent_coord.server.push as _push


def _off_loop(fn, *args) -> None:
    """Run fn(*args) off the event loop: a worker of the running loop, else a thread."""
    try:
        asyncio.get_running_loop().run_in_executor(None, fn, *args)
    except RuntimeError:
        threading.Thread(target=fn, args=args, daemon=True).start()
    except Exception as e:
        _push._bc_log(f"ws off-loop fail err={type(e).__name__}")


def _settle_row(desk: str, rid: int, delivered: bool) -> None:
    """#832 / card 1098 item 5: mark a live-sent row sent, or owed+ring on a real miss."""
    try:
        from agent_coord.server.book import Book
        from agent_coord.server.records import push as rec_push

        with Book() as c:
            if delivered:
                rec_push.mark(c._cn, rid, "sent")
            else:
                # Row was put as queued; flip to missed (owed) then ring.
                rec_push.mark(c._cn, rid, "missed")
                _push.ring_waiting(c._cn, desk, "unsent")
    except Exception as e:
        _push._bc_log(f"push settle err desk={desk} err={type(e).__name__}")


def _ring_after(desk: str, why: str) -> None:
    try:
        from agent_coord.server.book import Book

        with Book() as c:
            _push.ring_waiting(c._cn, desk, why)
    except Exception as e:
        _push._bc_log(f"push ring err desk={desk} why={why} err={type(e).__name__}")


def _webhook_delivery(cn, desk: str) -> bool:
    """True when the join row is armed for webhook. A lookup miss stays websocket."""
    try:
        from agent_coord.server.records import join as rec_join

        return bool(rec_join.wake_state(cn, desk).get("armed"))
    except Exception:
        return False


def ring_waiting(cn, desk: str, why: str) -> str:
    """Wake by the delivery the desk picked at join, not by whether a socket is up.

    websocket: never POST. A live socket already has the frame; a gone socket keeps
    the row queued for the next connect. webhook: POST under the usual lease even
    when a socket is up. sitting | queued | none | post_desk's result.
    """
    from agent_coord.server.mill_json import stamp_mill
    from agent_coord.server.poke_key import FIELD, hint_key, letter_key
    from agent_coord.server.records import push as rec_push
    from agent_coord.server.wake import ADDRESSED, ROOM, post_desk

    sitting = any(k in _push.HUB.rooms for k in _push._desk_room_keys(desk))
    webhook = _push._webhook_delivery(cn, desk)
    if sitting and not webhook:
        return "sitting"
    if not webhook:
        # No POST. An empty queue is still none; a waiting row stays queued for connect.
        try:
            pending = rec_push.waiting(cn, desk)
        except Exception:
            pending = None
        if pending:
            return "queued"
        try:
            unread = _push.unread_mail_frames(cn, desk, limit=1)
        except Exception:
            unread = None
        return "queued" if unread else "none"
    row = rec_push.waiting(cn, desk)
    if not row:
        # #949 / #826: push may be empty after a short connect marked rows sent
        # (push-at-leave: ws ok>=1, run never drained it), while the mailbox
        # letter is still unread. Ring on that unread so the desk wakes.
        unread = _push.unread_mail_frames(cn, desk, limit=1)
        if not unread:
            return "none"
        frame = dict(unread[0])
        kind = "mail"
        reason = ADDRESSED
    else:
        kind = str(row.get("kind") or "hint")
        frame = dict(row.get("payload") or {})
        frame.setdefault("kind", kind)
        reason = ROOM if frame.pop(rec_push.WAKE_REASON, None) == "room" else ADDRESSED
    num = int(frame.get("id") or 0)
    if kind == "mail":
        frame[FIELD] = letter_key(num, desk)
    else:
        frame[FIELD] = hint_key(str(frame.get("type") or ""), num, desk)
    wake_id = int(row["id"]) if row else 0
    return post_desk(
        cn, desk, stamp_mill(frame), hint_id=num, reason=reason, ring=why, wake_id=wake_id
    )
