"""configurable batch wake window for non-urgent mail letters (card 1658).

non-urgent mail letters arriving while no wake lease is held can wait inside a
short batch window (MILL_WAKE_COALESCE_SEC, default 0s = disabled) so bursts
ring once at window expiry instead of forcing repeated cold wakes.

precision/recall and latency tradeoff:
- urgency detection is recall-biased for urgent work: any non-mail frame,
  trailing/ring flush, receipt-required letter, explicit urgent/priority flag,
  or urgent prefix marker bypasses the batch window and wakes immediately.
- non-urgent mail letters pay at most one fixed window delay (measured from
  the first letter in the batch, so steady trickles cannot starve the desk).
- if the desk connects or reads all letters before window expiry, the timer
  cancels or drains with zero webhook post.
"""
from __future__ import annotations

import os
import threading
import time
from typing import Any


_OWNER_DICT: dict | None = None


class _OwnerView:
    """attribute access to one wake module's namespace dict."""

    __slots__ = ("_ns",)

    def __init__(self, ns: dict) -> None:
        object.__setattr__(self, "_ns", ns)

    def __getattr__(self, name: str):
        try:
            return self._ns[name]
        except KeyError:
            raise AttributeError(name) from None


def _wake():
    ns = _OWNER_DICT
    if ns is None:
        import sys

        ns = sys.modules["agent_coord.server.wake"].__dict__
    return _OwnerView(ns)


ENV_COALESCE_S = "MILL_WAKE_COALESCE_SEC"
ENV_COALESCE_LEGACY_S = "AGENT_COORD_WAKE_COALESCE_S"
DEFAULT_COALESCE_S = 0.0

_URGENT_PRIORITIES = frozenset({"urgent", "high", "p0", "p1", "critical"})
_URGENT_PREFIXES = ("[urgent]", "[p0]", "[p1]", "urgent:", "p0:")

_BATCH: dict[str, dict[str, Any]] = {}
_BATCH_SEQ: list[int] = [0]


def coalesce_s() -> float:
    """configured batch wake window in seconds; 0 disables batch coalescing."""
    raw = os.environ.get(ENV_COALESCE_S)
    if raw is None or not str(raw).strip():
        raw = os.environ.get(ENV_COALESCE_LEGACY_S)
    if raw is None or not str(raw).strip():
        return DEFAULT_COALESCE_S
    try:
        return max(0.0, float(str(raw).strip()))
    except ValueError:
        return DEFAULT_COALESCE_S


def _body_is_urgent(body: object) -> bool:
    """true when the first non-empty line carries an explicit urgent marker."""
    text = str(body or "")
    for line in text.splitlines():
        head = line.strip().lower()
        if not head:
            continue
        return any(head.startswith(prefix) for prefix in _URGENT_PREFIXES)
    return False


def is_urgent_wake(
    frame: dict[str, Any],
    *,
    reason: str = "",
    trailing: str = "",
    ring: str = "",
) -> bool:
    """true when this wake must fire immediately instead of waiting in a batch."""
    if trailing or ring:
        return True
    if str(frame.get("kind") or "").strip().lower() != "mail":
        return True
    if int(frame.get("receipt") or 0) == 1:
        return True
    if bool(frame.get("urgent")):
        return True
    prio = str(frame.get("priority") or "").strip().lower()
    if prio in _URGENT_PRIORITIES:
        return True
    if _body_is_urgent(frame.get("body")):
        return True
    return False


def _schedule_batch(delay: float, fn, *args):
    """schedule a cancellable daemon timer for batch expiry."""
    t = threading.Timer(max(0.0, float(delay)), fn, args=args)
    t.daemon = True
    t.start()
    return t


def cancel_batch(desk: str) -> int:
    """cancel any open batch window for desk and return its held item count."""
    d = str(desk or "").strip()
    if not d:
        return 0
    with _wake()._GATE_LOCK:
        entry = _wake()._BATCH.pop(d, None)
    if not entry:
        return 0
    timer = entry.get("timer")
    if timer is not None and hasattr(timer, "cancel"):
        try:
            timer.cancel()
        except Exception:
            pass
    return len(entry.get("keys") or ())


def cancel_all_batches() -> int:
    """cancel every open batch timer (used on shutdown or test reset)."""
    with _wake()._GATE_LOCK:
        entries = list(_wake()._BATCH.values())
        _wake()._BATCH.clear()
    cancelled = 0
    for entry in entries:
        timer = entry.get("timer")
        if timer is not None and hasattr(timer, "cancel"):
            try:
                timer.cancel()
            except Exception:
                pass
        cancelled += 1
    return cancelled


def _batch_hold(
    desk: str,
    frame: dict[str, Any],
    hint_id: int | None,
    reason: str,
    room: str | None,
) -> bool:
    """hold a non-urgent mail letter inside desk's batch window.

    returns true when coalesced into an open or newly opened batch window,
    false when batching is disabled (coalesce_s() <= 0).
    """
    delay = _wake().coalesce_s()
    if delay <= 0:
        return False
    d = str(desk or "").strip()
    if not d:
        return False
    now = time.monotonic()
    key = _wake()._item_key(frame, hint_id)
    token = 0
    start_timer = False
    with _wake()._GATE_LOCK:
        entry = _wake()._BATCH.get(d)
        if entry is None:
            _wake()._BATCH_SEQ[0] += 1
            token = int(_wake()._BATCH_SEQ[0])
            entry = {
                "token": token,
                "until": now + delay,
                "reason": reason,
                "keys": {key},
                "frame": dict(frame),
                "hint_id": hint_id,
                "room": room,
                "timer": None,
            }
            _wake()._BATCH[d] = entry
            start_timer = True
        else:
            if reason == _wake().ADDRESSED:
                entry["reason"] = _wake().ADDRESSED
            entry["keys"].add(key)
            entry["frame"] = dict(frame)
            entry["hint_id"] = hint_id
            entry["room"] = room
    if start_timer:
        timer = _wake()._schedule_batch(delay, _wake()._flush_batch, d, token)
        with _wake()._GATE_LOCK:
            cur = _wake()._BATCH.get(d)
            if cur is not None and cur.get("token") == token:
                cur["timer"] = timer
            elif timer is not None and hasattr(timer, "cancel"):
                try:
                    timer.cancel()
                except Exception:
                    pass
    return True


def _flush_batch(desk: str, token: int) -> str:
    """timer callback when desk's batch wake window expires."""
    d = str(desk or "").strip()
    with _wake()._GATE_LOCK:
        entry = _wake()._BATCH.get(d)
        if entry is None or entry.get("token") != token:
            return "none"
        _wake()._BATCH.pop(d, None)
    try:
        from agent_coord.server.push import desk_sitting

        if desk_sitting(d):
            return "sitting"
    except Exception:
        pass
    cn = None
    try:
        cn = _wake()._book()
        return _wake()._send_trailing(cn, d, entry, "batch")
    except Exception as e:
        _wake()._wake_log(
            d,
            entry.get("frame") or {},
            entry.get("hint_id"),
            f"fail err={type(e).__name__} reason=batch",
        )
        return "error"
    finally:
        if cn is not None:
            try:
                cn.close()
            except Exception:
                pass
