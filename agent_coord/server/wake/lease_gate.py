"""The in-memory wake lease per desk: lease state, lease length, taking and
checking the lease, holding back items during a lease, lease renewal, sync
and clear, and the presence hint.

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


# F144: the default wake lease. One POST per desk until its run says done or
# this many seconds pass (wake_lease_s or AGENT_COORD_WAKE_LEASE_S overrides).
WAKE_WINDOW_S = 900.0
def lease_s() -> float:
    """F144: seconds a wake lease lasts without a done. wake_lease_s in the wall
    config, else AGENT_COORD_WAKE_LEASE_S, else WAKE_WINDOW_S. A bad value is the default."""
    raw: Any = None
    try:
        from agent_coord.config import settings

        raw = settings().get("wake_lease_s")
    except Exception:
        raw = None
    if raw in (None, ""):
        raw = os.environ.get("AGENT_COORD_WAKE_LEASE_S") or ""
    try:
        got = float(raw)
    except (TypeError, ValueError):
        return _wake().WAKE_WINDOW_S
    return got if got > 0 else _wake().WAKE_WINDOW_S


# F144: desk -> the time its wake lease started. This wall serves one office
# (one book), so a seat in two offices holds two independent leases.
# Card 1445: short post-lease debounce window (seconds). Precision-biased for
# wake/trigger/action tools: trading a few seconds of wake latency eliminates
# bursty empty/duplicate wakes after a lease ends while coalescing all waiting
# and newly arriving items into one trailing wake with pending_count.
# wake_debounce_s in wall config or AGENT_COORD_WAKE_DEBOUNCE_S overrides (0 disables).
WAKE_DEBOUNCE_S = 5.0


def debounce_s() -> float:
    """Card 1445: seconds to debounce trailing/new wakes after a lease ends (0 disables)."""
    raw: Any = None
    try:
        from agent_coord.config import settings

        raw = settings().get("wake_debounce_s")
    except Exception:
        raw = None
    if raw in (None, ""):
        raw = os.environ.get("AGENT_COORD_WAKE_DEBOUNCE_S") or ""
    if raw in (None, ""):
        return max(0.0, float(_wake().WAKE_DEBOUNCE_S))
    try:
        got = float(raw)
    except (TypeError, ValueError):
        return max(0.0, float(_wake().WAKE_DEBOUNCE_S))
    return got if got >= 0 else max(0.0, float(_wake().WAKE_DEBOUNCE_S))


_GATE: dict[str, float] = {}
_GATE_LOCK = threading.Lock()
# Card 1445: desk -> monotonic deadline of post-lease debounce window, and the
# coalesced trailing item waiting for that window to flush.
_DEBOUNCE: dict[str, float] = {}
_DEBOUNCE_ITEM: dict[str, dict[str, Any]] = {}
# Card 1141 step 2: _hold_or_take returns this when the empty re-check under
# the gate lock finds nothing waiting (not a lease token; hex tokens cannot
# collide with this string).
_SKIP_EMPTY = "skipped-empty"
# #669: desk -> the lease its held-back items belong to (the gate time), the
# latest of them and the distinct item keys, for the one trailing POST.
_TRAIL: dict[str, dict[str, Any]] = {}
# F144: desk -> the note its last run left with mill wake-done, for the next wake.
_NOTE: dict[str, str] = {}
# F144b (card 888): desk -> the token of its current lease, sent as wake.lease;
# mill wake-done --lease TOKEN ends only that lease.
_EPOCH: dict[str, str] = {}
# #949: only letters actually handed to this run are completed by wake-done.
# Mail arriving after its last sync remains eligible for the trailing wake.
_LEASE_MAIL: dict[str, set[int]] = {}
_DONE_MAIL: dict[str, set[int]] = {}
# Same-letter re-rings: four retries at 1, 2, 4, 8 minutes, then a health signal.
# Like the lease and transport retry state, this is wall-process memory.
_RERINGS: dict[tuple[str, Any], dict[str, Any]] = {}  # card 1615: key is (desk, letter id) or (desk, item key)
RERING_DELAYS = (60.0, 120.0, 240.0, 480.0)
# Card 1615: repeat rings of the same unchanged non-mail item (a hint or receipt
# row rung again on leave / unsent, or by a trailing POST) back off 5, 15, 60
# minutes, then once per 60 minutes. Mail keeps RERING_DELAYS (card 949).
# AGENT_COORD_WAKE_ITEM_RERING_S="300,900,3600" overrides; a bad value is the default.
ITEM_RERING_DELAYS = (300.0, 900.0, 3600.0)


def item_rering_delays() -> tuple[float, ...]:
    """Card 1615: the non-mail re-ring backoff steps, the last one repeated."""
    raw = os.environ.get("AGENT_COORD_WAKE_ITEM_RERING_S") or ""
    try:
        got = tuple(float(x) for x in raw.split(",") if x.strip())
    except ValueError:
        got = ()
    if got and all(x > 0 for x in got):
        return got
    return _wake().ITEM_RERING_DELAYS


def _rering_key(desk: str, frame: dict[str, Any], hint_id: int | None, mid: int):
    """Card 1615: the per-item re-ring key. Mail: (desk, letter id), as card 949.
    Other items: (desk, "item:" + idem or kind:type:id), never an int."""
    if mid:
        return (desk, mid)
    ident = hint_id if hint_id is not None else frame.get("id")
    if not str(frame.get("idem") or "").strip() and not ident:
        return None  # no item identity: never damped
    if frame.get("watch_id") and frame.get("kind") in _wake().TW_ALERTS:
        return None  # card 1141: tw stall / match are mid-run alerts, never damped
    return (desk, "item:" + _wake()._item_key(frame, hint_id))
# Card 1140: desk -> the renewed end of its lease (monotonic), when a command
# carrying the live token pushed it past lease start + lease_s().
_UNTIL: dict[str, float] = {}
# Card 1140: desk -> tokens of leases that lapsed in memory with no record yet;
# the next ring records each as expired.
_LAPSED: dict[str, list[str]] = {}
# Card 1140: desk -> the token of the lease this wall ended last (done or
# lapse), so a second wake-done on it is already_done, not stale.
_ENDED: dict[str, str] = {}
# Card 1242: desk -> (lease token, or "" with no live lease; monotonic time) of the
# last presence hint a --desk borrow got. Wall-process memory, like the lease.
_PRESENCE: dict[str, tuple[str, float]] = {}
PRESENCE_DETAIL = (
    "this desk shows offline to peers while it works: a --desk borrow is not presence. "
    "Sit a connect for the whole wake run"
    " (the one-liner in docs/protocol/models/grok-bot/SKILL.md, step 1)."
)


def _live_locked(desk: str, now: float) -> bool:
    """Caller holds _GATE_LOCK. True while the desk's lease runs (renewal counted)."""
    at = _wake()._GATE.get(desk)
    if at is None:
        return False
    return now < max(at + _wake().lease_s(), _wake()._UNTIL.get(desk, 0.0))


def presence_hint(cn, desk: str) -> dict[str, Any] | None:
    """Card 1242: the sync item for a --desk borrow by a desk whose webhook is armed,
    once per wake lease (with no live lease, once per lease_s()); else None."""
    import time

    from agent_coord.server.records import join as rec_join

    d = str(desk or "").strip()
    if not d or not rec_join.wake_state(cn, d).get("armed"):
        return None
    now = time.monotonic()
    with _wake()._GATE_LOCK:
        token = _wake()._EPOCH.get(d, "") if _wake()._live_locked(d, now) else ""
        last = _wake()._PRESENCE.get(d)
        if token:
            due = last is None or last[0] != token
        else:
            due = last is None or now - last[1] >= _wake().lease_s()
        if not due:
            return None
        _wake()._PRESENCE[d] = (token, now)
    return {"kind": "hint", "hint": "PRESENCE", "detail": _wake().PRESENCE_DETAIL}


def wake_healthy(desk: str) -> bool:
    """Card 1242: False once the desk's wakes keep failing (#838: FAIL_ALERT_N in a row)."""
    with _wake()._FAILS_LOCK:
        run = _wake()._FAILS.get(str(desk or "").strip()) or {}
    return int(run.get("n") or 0) < _wake().FAIL_ALERT_N


def cap_s() -> float:
    """Card 1140: a renewed lease never runs past this many seconds from its ring."""
    from agent_coord.server.wake_lease import CAP_LEASES

    return CAP_LEASES * _wake().lease_s()


def _new_lease(desk: str, now: float) -> str:
    """Start a lease and return its id. Caller holds _GATE_LOCK."""
    import uuid

    token = uuid.uuid4().hex[:12]
    old = _wake()._EPOCH.get(desk)
    if old:
        _wake()._LAPSED.setdefault(desk, []).append(old)
    _wake()._UNTIL.pop(desk, None)
    _wake()._GATE[desk] = now
    _wake()._EPOCH[desk] = token
    _wake()._LEASE_MAIL[desk] = set()
    return token


def _gate_take(desk: str, now: float) -> bool:
    """True when this desk may be POSTed now; then the lease starts."""
    with _wake()._GATE_LOCK:
        if _wake()._live_locked(desk, now):
            return False
        _wake()._new_lease(desk, now)
        return True


def _gate_open(desk: str, now: float) -> bool:
    """True when no window is running for this desk. Takes nothing."""
    with _wake()._GATE_LOCK:
        return not _wake()._live_locked(desk, now)


def gate_clear(desk: str, cn=None) -> None:
    """Drop the desk's lease and held-back items with no trailing POST (an Admin
    reset, a test). A connect sync no longer calls this (F144): mill wake-done does.
    Card 1140: with cn, the lease's record ends cleared."""
    d = str(desk or "").strip()
    with _wake()._GATE_LOCK:
        _wake()._GATE.pop(d, None)
        token = _wake()._EPOCH.pop(d, None)
        _wake()._UNTIL.pop(d, None)
        _wake()._LAPSED.pop(d, None)
        _wake()._TRAIL.pop(d, None)
        _wake()._DEBOUNCE.pop(d, None)
        _wake()._DEBOUNCE_ITEM.pop(d, None)
        _wake()._LEASE_MAIL.pop(d, None)
        _wake()._DONE_MAIL.pop(d, None)
        for key in [k for k in _wake()._RERINGS if k[0] == d]:
            _wake()._RERINGS.pop(key, None)
    try:
        _wake().cancel_batch(d)
    except Exception:
        pass
    try:
        _wake().clear_dedup(d)
    except Exception:
        pass
    try:
        from agent_coord.server import wasted_wake

        wasted_wake.clear_lease(d)
    except Exception:
        pass
    if cn is not None:
        try:
            from agent_coord.server import wake_lease

            if not token:  # wall memory lost it (a restart); the book may still have it live
                token = (wake_lease.live_in_book(cn, d, _wake().cap_s()) or ("", 0.0))[0]
            if token:
                wake_lease.record_end(cn, token, "cleared")
        except Exception:
            pass


def lease_synced(desk: str, frames=()) -> None:
    """F144: a connect sync handed over the queue. The lease stays held; the
    items it held back so far were delivered, so pending_count starts again."""
    d = str(desk or "").strip()
    with _wake()._GATE_LOCK:
        if d in _wake()._GATE:
            _wake()._LEASE_MAIL.setdefault(d, set()).update(
                int(f["id"]) for f in frames
                if f.get("kind") == "mail" and f.get("id")
            )
        t = _wake()._TRAIL.get(d)
        if t is not None:
            t["keys"] = set()
    try:
        _wake().cancel_batch(d)
    except Exception:
        pass


def _schedule(delay: float, fn, *args) -> None:
    """Run fn(*args) once after delay seconds on a daemon timer thread."""
    t = threading.Timer(max(0.0, float(delay)), fn, args=args)
    t.daemon = True
    t.start()


def _book():
    """A book connection of the timer's own (the caller's has gone by window end)."""
    from agent_coord.server.records.db import connect

    return connect()


def _item_key(frame: dict[str, Any], hint_id: int | None) -> str:
    """One key per item, so a repeated item counts once in pending_count (F144)."""
    idem = str(frame.get("idem") or "").strip()
    if idem:
        return idem
    ident = hint_id if hint_id is not None else frame.get("id")
    return f"{frame.get('kind') or ''}:{frame.get('type') or ''}:{ident}"


def _hold_locked(desk: str, now: float, frame: dict[str, Any], hint_id: int | None,
                 reason: str, room: str | None) -> float | None:
    """Caller holds _GATE_LOCK. When a live lease is held, record the item under
    it and return the lease start if this is its first held-back item (the
    caller schedules the lease-end check), else -1.0. None: no live lease."""
    if not _wake()._live_locked(desk, now):
        return None
    at = _wake()._GATE[desk]
    t = _wake()._TRAIL.get(desk)
    first = t is None or t.get("at") != at
    if first:
        t = _wake()._TRAIL[desk] = {"at": at, "reason": reason, "keys": set()}
    elif reason == _wake().ADDRESSED:
        t["reason"] = _wake().ADDRESSED  # #627: the burst is addressed when any item is
    t["keys"].add(_wake()._item_key(frame, hint_id))
    t.update(frame=dict(frame), hint_id=hint_id, room=room)
    return at if first else -1.0


def _hold_or_take(desk: str, frame: dict[str, Any], hint_id: int | None, reason: str, room: str | None,
                  *, take: bool, cn=None, empty_check: bool = False) -> str | None:
    """One lock hold (F144a, card 887). A live lease: record the item it holds back
    and return "" (the first one in a lease schedules the lease-end check, #669).
    No live lease: None, or with take=True start a lease in the same hold and
    return its id, which the caller puts on its POST as is (F144b: never read
    _EPOCH again, a done or a newer take may have changed it since).

    empty_check (card 1141 step 2, V16/V17): when take=True and the gate is
    free, re-read the empty skip under this lock so work another run handled
    between the first check and the take is not woken for again. Returns
    _SKIP_EMPTY instead of a lease when nothing waits. The re-check ends
    cn's open REPEATABLE READ snapshot first (commit if a transaction is
    open), so a sent mark committed on another connection is visible. A
    fresh Book() here would miss uncommitted waiting rows on cn (put/mark
    in push.py before post_desk) and can stall the pool under this lock.
    """
    import time

    now = time.monotonic()
    with _wake()._GATE_LOCK:
        first = _wake()._hold_locked(desk, now, frame, hint_id, reason, room)
        if first is None:
            if take and empty_check and cn is not None:
                try:
                    if getattr(cn, "in_transaction", False):
                        cn.commit()
                    if not _wake()._waiting_work(cn, desk, locked=True):
                        return _wake()._SKIP_EMPTY
                except Exception:
                    pass
            return _wake()._new_lease(desk, now) if take else None
    if first >= 0:
        _wake()._schedule(first + _wake().lease_s() - time.monotonic(), _wake().trail, desk, first)
    return ""


def expire_lapsed_leases(cn, desk: str = "", *, skip_token: str = "") -> int:
    """Card 1325: close open book leases past lease_s() that wall memory lost."""
    if cn is None:
        return 0
    with _wake()._GATE_LOCK:
        live = {tok for tok in _wake()._EPOCH.values() if tok}
    if skip_token:
        live.add(skip_token)
    try:
        from agent_coord.server import wake_lease

        return wake_lease.expire_lapsed(
            cn, desk, max_age_s=_wake().lease_s(), skip_tokens=live,
        )
    except Exception:
        return 0


def _debounce_hold(
    desk: str,
    frame: dict[str, Any],
    hint_id: int | None,
    reason: str,
    room: str | None,
) -> bool:
    """Card 1445: while a desk is in its post-lease debounce window, coalesce
    arriving items into one trailing wake instead of ringing immediately."""
    import time

    now = time.monotonic()
    schedule_until: float | None = None
    with _wake()._GATE_LOCK:
        until = _wake()._DEBOUNCE.get(desk, 0.0)
        if until <= now:
            if until:
                _wake()._DEBOUNCE.pop(desk, None)
            return False
        item = _wake()._DEBOUNCE_ITEM.get(desk)
        first = item is None or item.get("until") != until
        if first:
            item = _wake()._DEBOUNCE_ITEM[desk] = {
                "until": until,
                "reason": reason,
                "keys": set(),
            }
            schedule_until = until
        elif reason == _wake().ADDRESSED:
            item["reason"] = _wake().ADDRESSED
        item["keys"].add(_wake()._item_key(frame, hint_id))
        item.update(frame=dict(frame), hint_id=hint_id, room=room)
    if schedule_until is not None:
        _wake()._schedule(max(0.0, schedule_until - time.monotonic()), _wake()._flush_debounce, desk, schedule_until)
    return True


def _adopt_from_book(cn, desk: str) -> None:
    """Card 1140: wall memory has no lease for this desk (a restart) but the book
    has a live one: take it back into memory, so this item is held under it and
    rings once when it ends, instead of a second live lease (a double wake).
    Card 1325: any older open lease in the book past lease_s() is recorded expired."""
    import time

    with _wake()._GATE_LOCK:
        if desk in _wake()._GATE:
            return
    try:
        from agent_coord.server import wake_lease

        got = wake_lease.live_in_book(cn, desk, _wake().lease_s())
    except Exception:
        return
    if not got:
        _wake().expire_lapsed_leases(cn, desk)
        return
    token, age = got
    with _wake()._GATE_LOCK:
        if desk in _wake()._GATE:
            return
        _wake()._GATE[desk] = time.monotonic() - max(0.0, age)
        _wake()._EPOCH[desk] = token
        _wake()._LEASE_MAIL[desk] = set()
    _wake().expire_lapsed_leases(cn, desk, skip_token=token)


def _record_ring(cn, desk: str, token: str, wake_id: int) -> None:
    """Card 1140/1325: record leases that lapsed unrecorded as expired, then this ring."""
    with _wake()._GATE_LOCK:
        lapsed = _wake()._LAPSED.pop(desk, [])
    try:
        from agent_coord.server import wake_lease

        for old in lapsed:
            wake_lease.record_end(cn, old, "expired")
        _wake().expire_lapsed_leases(cn, desk, skip_token=token)
        wake_lease.record_ring(cn, desk, token, wake_id)
    except Exception as e:
        _wake()._bc_log_safe(f"webhook desk={desk} lease=record err={type(e).__name__}")


def lease_renew(cn, desk: str, token: str) -> str:
    """Card 1140 (Auditor 5532 Q3): a command that carries the live lease token
    pushes the lease end to now + lease_s(), never past ring + cap_s().
    renewed | refused (an older or unknown token, or a lapsed lease: renews nothing)."""
    import time

    d = str(desk or "").strip()
    tok = str(token or "").strip()
    now = time.monotonic()
    with _wake()._GATE_LOCK:
        if not tok or tok != _wake()._EPOCH.get(d) or not _wake()._live_locked(d, now):
            return "refused"
        at = _wake()._GATE[d]
        _wake()._UNTIL[d] = max(_wake()._UNTIL.get(d, 0.0), min(now + _wake().lease_s(), at + _wake().cap_s()))
    return "renewed"


def _coalesced(desk: str, frame: dict[str, Any], hint_id: int | None, reason: str, room: str | None) -> bool:
    """True when a live lease held the item back (recorded in the same lock hold
    as the check, so a wake-done can never land between them; F144a)."""
    return _wake()._hold_or_take(desk, frame, hint_id, reason, room, take=False) == ""


def mail_picked_up(cn, desk: str, mid: int, *, locked: bool = False) -> bool:
    """One stop rule shared by fresh, leave, trailing and replay wake paths.

    locked=True when the caller already holds _GATE_LOCK (the empty re-check
    under that lock must not acquire it again).
    """
    if locked:
        seen = mid in _wake()._DONE_MAIL.get(desk, ())
    else:
        with _wake()._GATE_LOCK:
            seen = mid in _wake()._DONE_MAIL.get(desk, ())
    if seen:
        return True
    from agent_coord.server.records import opened

    return mid in opened.picked_up_ids(cn, [mid], desk)


def _waiting_work(cn, desk: str, *, locked: bool = False) -> bool:
    """True when the empty skip must not fire: a not-yet-sent push row,
    unread mail the run has not picked up, or an unopened receipt."""
    from agent_coord.server import mail_push as mp
    from agent_coord.server.records import push as rec_push
    from agent_coord.server.push import unread_mail_frames

    pending0 = rec_push.pending(cn, desk)
    unread = [
        f
        for f in unread_mail_frames(cn, desk)
        if not _wake().mail_picked_up(cn, desk, int(f.get("id") or 0), locked=locked)
    ]
    return mp.counts_as_waiting(
        pending=pending0,
        unread=bool(unread),
        unopened_receipt=mp.has_unopened_receipt(cn, desk),
    )
