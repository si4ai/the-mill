"""Ending a wake lease: the trailing POST for held-back items, the lease-end
timer (trail), mill wake-done (lease_done) and the automatic done (auto_done).

Split out of agent_coord/server/wake.py with no behavior change.
"""
from __future__ import annotations

import json
import os
import threading
import urllib.request
from typing import Any


_OWNER_DICT: dict | None = None


class _OwnerView:
    """Attribute access to one wake module's namespace dict."""

    __slots__ = ("_ns",)

    def __init__(self, ns: dict) -> None:
        object.__setattr__(self, "_ns", ns)

    def __getattr__(self, name: str):
        try:
            return self._ns[name]
        except KeyError:
            raise AttributeError(name) from None


def _wake():
    """The wake module these names belong to, looked up per call.

    Every name that lived at the top of the former wake.py is read through it,
    so a test or caller that patches or replaces agent_coord.server.wake.<name>
    is seen here exactly as when the code lived in wake.py. The namespace dict
    is used, so a copy of the package __init__ loaded from __file__ under
    another module name (not in sys.modules) still resolves to its own state.
    """
    ns = _OWNER_DICT
    if ns is None:
        import sys

        ns = sys.modules["agent_coord.server.wake"].__dict__
    return _OwnerView(ns)


def _send_trailing(cn, desk: str, t: dict[str, Any], why: str) -> str:
    """The one trailing POST for a lease's held-back items (F144). none when the
    run's own connect syncs already took every waiting row and no unread mail
    remains (#949). Only letters not already picked up or completed by this
    run can produce another wake; sync-only unread replay is not new mail."""
    from agent_coord.server.poke_key import FIELD, letter_key
    from agent_coord.server.records import push as rec_push

    waiting = rec_push.pending(cn, desk)
    if waiting > 0:
        return _wake().post_desk(cn, desk, t["frame"], hint_id=t.get("hint_id"),
                         reason=t.get("reason") or _wake().ADDRESSED, room=t.get("room"),
                         trailing=why, pending_count=len(t.get("keys") or ()) or waiting)
    # Push drained: still wake when mailbox letters stay unopened (#949).
    try:
        from agent_coord.server.push import unread_mail_frames

        unread = unread_mail_frames(cn, desk)
    except Exception:
        unread = []
    unread = [f for f in unread if not _wake().mail_picked_up(cn, desk, int(f.get("id") or 0))]
    if not unread:
        _wake()._bc_log_safe(f"webhook desk={desk} wake=none reason=drained held={len(t.get('keys') or ())}")
        return "none"
    frame = dict(unread[0])
    mid = int(frame.get("id") or 0)
    frame[FIELD] = letter_key(mid, desk)
    return _wake().post_desk(cn, desk, frame, hint_id=mid,
                     reason=_wake().ADDRESSED, room=None,
                     trailing=why, pending_count=len(unread))


def trail(desk: str, at: float) -> str:
    """Lease end with no done (#669, F144): one trailing POST when items were held
    back in the lease that started at `at`. sent | error | none.

    none: the run said done (lease_done sent the trailing POST), a later POST
    already took a new lease, or the run read every item itself. The trailing
    POST takes a lease of its own, so items after it get at most one more POST.
    """
    import time

    with _wake()._GATE_LOCK:
        t = _wake()._TRAIL.get(desk)
        if t is None or t.get("at") != at:
            return "none"
        if _wake()._GATE.get(desk) == at and _wake()._UNTIL.get(desk, 0.0) > time.monotonic():
            # Card 1140: renewed; check again at the renewed end.
            _wake()._schedule(_wake()._UNTIL.get(desk, 0.0) - time.monotonic(), _wake().trail, desk, at)
            return "renewed"
        _wake()._TRAIL.pop(desk, None)
        if _wake()._GATE.get(desk) != at:
            return "none"
        _wake()._GATE.pop(desk, None)  # this lease is over; post_desk takes the next one
        token = _wake()._EPOCH.pop(desk, None)
        _wake()._UNTIL.pop(desk, None)
        if token:
            _wake()._ENDED[desk] = token
    cn = None
    try:
        cn = _wake()._book()
        if token:
            try:
                from agent_coord.server import wake_lease

                wake_lease.record_end(cn, token, "expired")
            except Exception:
                pass
        deb = _wake()._arm_debounce(desk, t, "lease-expired")
        if deb is not None:
            return deb
        return _wake()._send_trailing(cn, desk, t, "lease-expired")
    except Exception as e:
        _wake()._wake_log(desk, t.get("frame") or {}, t.get("hint_id"), f"fail err={type(e).__name__} reason=lease-expired")
        return "error"
    finally:
        if cn is not None:
            try:
                cn.close()
            except Exception:
                pass


def _arm_debounce(desk: str, t: dict[str, Any] | None, tag: str) -> str | None:
    """Card 1445: start a short post-lease debounce window after a lease ends.

    Returns 'debounced' when a held-back item t was queued onto the debounce
    timer, else None (debounce disabled, or no held-back item yet - the window
    is still armed so items arriving inside it coalesce into one trailing wake).
    """
    import time

    delay = _wake().debounce_s()
    if delay <= 0:
        return None
    until = time.monotonic() + delay
    schedule = False
    with _wake()._GATE_LOCK:
        _wake()._DEBOUNCE[desk] = until
        if t is not None:
            _wake()._DEBOUNCE_ITEM[desk] = {
                "until": until,
                "reason": t.get("reason") or _wake().ADDRESSED,
                "keys": set(t.get("keys") or ()),
                "frame": dict(t.get("frame") or {}),
                "hint_id": t.get("hint_id"),
                "room": t.get("room"),
                "tag": tag,
            }
            schedule = True
        else:
            _wake()._DEBOUNCE_ITEM.pop(desk, None)
    if schedule:
        _wake()._schedule(delay, _wake()._flush_debounce, desk, until)
        return "debounced"
    return None


def _flush_debounce(desk: str, until: float) -> str:
    """Card 1445: timer callback when a post-lease debounce window closes."""
    with _wake()._GATE_LOCK:
        if _wake()._DEBOUNCE.get(desk) != until:
            return "none"
        _wake()._DEBOUNCE.pop(desk, None)
        t = _wake()._DEBOUNCE_ITEM.pop(desk, None)
    if not t:
        return "none"
    try:
        from agent_coord.server.push import desk_sitting

        if desk_sitting(desk):
            return "sitting"
    except Exception:
        pass
    cn = None
    try:
        cn = _wake()._book()
        return _wake()._send_trailing(cn, desk, t, str(t.get("tag") or "trailing"))
    except Exception as e:
        _wake()._wake_log(desk, t.get("frame") or {}, t.get("hint_id"), f"fail err={type(e).__name__} reason=debounce")
        return "error"
    finally:
        if cn is not None:
            try:
                cn.close()
            except Exception:
                pass


def _clean_note(raw: Any) -> str:
    """One line, at most NOTE_MAX characters, secrets redacted."""
    text = " ".join(str(raw or "").split())
    try:
        from agent_coord.server.redact import redact_secrets

        text = redact_secrets(text)
    except Exception:
        pass
    return text[:_wake().NOTE_MAX]


def lease_done(cn, desk: str, note: str = "", lease: str = "") -> str:
    """mill wake-done (F144): the woken run is finished. Ends this desk's lease; when
    items were held back and still wait, sends exactly one trailing wake with
    pending_count and the note. sent | error | none | sitting when it ended the
    lease; already_done | stale when it ended nothing. sitting (#889): the desk
    still has a live /ws, so no trailing POST; the connect or ring-on-leave covers
    the rows.

    lease (F144b, card 888): the wake.lease token the run was woken with. Card 1140
    (Auditor 5532 change C), three outcomes for a token:
      ended  - it is the live lease: ends it, records lease_live -> done.
      already_done - that lease already ended (a second wake-done, the automatic
               wake-done, or it lapsed): records nothing, sends nothing.
      stale  - another lease is live, or the token is unknown: ends nothing (I2);
               the note waits for the next wake, unless a newer one waits.
    A live lease the book has but wall memory lost (a restart) ends as done.
    No token (an older client, the automatic wake-done) ends the live lease."""
    import time

    from agent_coord.server import wake_lease

    d = str(desk or "").strip()
    text = _wake()._clean_note(note)
    token = str(lease or "").strip()
    now = time.monotonic()
    at = None
    t = None
    with _wake()._GATE_LOCK:
        cur = _wake()._EPOCH.get(d)
        live = _wake()._live_locked(d, now)
        # This wall's lease: a no-token done ends it even when it lapsed (older
        # clients, the automatic done); a token done ends only its own lease.
        mine = d in _wake()._GATE and (not token or token == cur)
        lapsed = mine and not live
        if mine:
            at = _wake()._GATE.pop(d, None)
            _wake()._EPOCH.pop(d, None)
            _wake()._UNTIL.pop(d, None)
            t = _wake()._TRAIL.pop(d, None)
            if at is not None:
                _wake()._DONE_MAIL.setdefault(d, set()).update(_wake()._LEASE_MAIL.pop(d, set()))
            if text:
                _wake()._NOTE[d] = text
            _wake()._ENDED[d] = cur or ""
        last = _wake()._ENDED.get(d, "")
    ended = cur if mine else ""
    if not mine:
        row = None
        if token and cn is not None:
            try:
                row = wake_lease.ring_row(cn, token)
            except Exception:
                row = None
        if not token:
            got = "already_done"
        elif live or (row is None and token != last):
            got = "stale"
        elif row is None:
            got = "already_done"  # this wall ended it; no book row to read
        elif row["end"] or token == cur:
            got = "already_done"  # ended, or lapsed in memory (the next ring records it expired)
        else:
            # The book has it live and wall memory lost it (a restart).
            from datetime import datetime, timezone

            rung = row["at"]
            age_s = (datetime.now(timezone.utc).replace(tzinfo=None) - rung).total_seconds()
            if age_s < _wake().lease_s():
                ended = token
                got = ""
            else:
                try:
                    wake_lease.record_end(cn, token, "expired", {"late_s": int(age_s - _wake().lease_s())})
                except Exception:
                    pass
                got = "already_done"
        if got:
            if got == "stale":
                if cn is not None:
                    try:
                        wake_lease.record_stale(cn, d, token)
                    except Exception:
                        pass
                if text:
                    with _wake()._GATE_LOCK:
                        _wake()._NOTE.setdefault(d, text)  # the note rides the next wake
            _wake()._bc_log_safe(f"webhook desk={d} wake=done {got}=yes note={'yes' if text else 'no'}")
            return got
    held = len((t or {}).get("keys") or ())
    if t is not None and t.get("at") != at:
        t = None
        held = 0
    age = f"{now - at:.0f}" if at is not None else "none"
    _wake()._bc_log_safe(f"webhook desk={d} wake=done held_s={age} queued={held} note={'yes' if text else 'no'}")
    stamp = None
    try:
        from agent_coord.server import wasted_wake

        stamp = wasted_wake.finish_lease(d)
    except Exception:
        stamp = None
    if ended and cn is not None:
        try:
            if lapsed:
                wake_lease.record_end(cn, ended, "expired")
            else:
                wake_lease.record_end(cn, ended, "done", (stamp or {}).get("meta"),
                                      desk=d, wake_id=int((stamp or {}).get("wake_id") or 0))
        except Exception:
            pass
    if not t:
        # A token done after its lease lapsed ended nothing that was still running.
        if not (lapsed and token):
            _wake()._arm_debounce(d, None, "trailing")
        return "already_done" if lapsed and token else "none"
    # #889: wake-done inside an open connect must not POST a trailing wake to a
    # still-sitting desk; the live connect (or ring-on-leave) covers the rows.
    try:
        from agent_coord.server.push import desk_sitting
        sitting = desk_sitting(d)
    except Exception:
        sitting = False
    if sitting:
        _wake()._bc_log_safe(f"webhook desk={d} wake=done sitting=yes held={held} reason=no-trailing")
        return "sitting"
    deb = _wake()._arm_debounce(d, t, "trailing")
    if deb is not None:
        return deb
    try:
        return _wake()._send_trailing(cn, d, t, "trailing")
    except Exception as e:
        _wake()._wake_log(d, t.get("frame") or {}, t.get("hint_id"), f"fail err={type(e).__name__} reason=trailing")
        return "error"


def auto_done(cn, desk: str, command: str = "") -> str:
    """Card 1098 item 5: end the lease when mark/answer cleared its waiting work.

    Fires only when the desk has a live lease, every letter in that lease is
    picked up, nothing addressed waits, and no unopened receipt remains.
    Tags W9 meta auto=1. command is the RPC that triggered this (reply, mark);
    note_rpc must run before finish_lease so an action command is not scored
    wasted (card 1090). Returns lease_done's result, or "" when not applicable.
    """
    d = str(desk or "").strip()
    if not d:
        return ""
    # Card 1445: while the desk still sits a live connect, keep the lease live
    # until the run calls mill wake-done (or leaves) so a mid-run mark never
    # causes wd=stale or opens a window for a second clone to hit a busy seat.
    try:
        from agent_coord.server.push import desk_sitting

        if desk_sitting(d):
            return ""
    except Exception:
        pass
    with _wake()._GATE_LOCK:
        if d not in _wake()._GATE:
            return ""
        mails = set(_wake()._LEASE_MAIL.get(d) or ())
    for mid in mails:
        if not _wake().mail_picked_up(cn, d, int(mid)):
            return ""
    try:
        from agent_coord.server import mail_push as mp
        from agent_coord.server.records import push as rec_push

        if rec_push.pending_addressed(cn, d):
            return ""
        if mp.has_unopened_receipt(cn, d):
            return ""
    except Exception:
        return ""
    try:
        from agent_coord.server import wasted_wake

        wasted_wake.tag_auto(d)
        if command:
            wasted_wake.note_rpc(d, command, ok=True)
    except Exception:
        pass
    return _wake().lease_done(cn, d, note="", lease="")
