"""Desk wake logging, failed-wake runs and fail notes, transport retry with
backoff, same-letter re-rings, and the wake row error / retry_armed records.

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


def _wake_log(desk: str, frame: dict[str, Any], hint_id: int | None, outcome: str) -> None:
    """One line per desk per wake attempt (#625). Never the URL, its host, or the key
    (the same rule as the webhook fail line; mill connect shows the host)."""
    kind = str(frame.get("kind") or "").strip()
    item = f"kind={kind}" if kind and kind != "hint" else f"type={frame.get('type') or 'hint'}"
    ident = hint_id if hint_id is not None else frame.get("id")
    try:
        from agent_coord.server.push import _bc_log

        _bc_log(f"webhook desk={desk} {item} id={ident} wake={outcome}")
    except Exception:
        return


# #838: desk -> its current run of failed wakes {n, since, status, why, host}.
# Server memory only: a restart forgets it, and the next failing wake starts again.
_FAILS: dict[str, dict[str, Any]] = {}
_FAILS_LOCK = threading.Lock()
FAIL_ALERT_N = 3


def _fail_run(cn, desk: str, status: int | None, err: str, host: str) -> None:
    """Count one failed wake. At FAIL_ALERT_N in a row: one Admin letter for this run."""
    import datetime as _dt

    now = _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    with _wake()._FAILS_LOCK:
        run = _wake()._FAILS.setdefault(desk, {"n": 0, "since": now})
        run["n"] += 1
        run.update(status=status, err=err)
        n = run["n"]
        since = run["since"]
    if n != _wake().FAIL_ALERT_N:
        return
    answer = _wake()._answer(status, err)
    _wake()._bc_log_safe(f"webhook desk={desk} failing n={n} since={since}")
    try:
        from agent_coord.server.push import mill_admin_alert

        mill_admin_alert(
            cn,
            f"Webhook wakes for desk {desk} are failing: {n} in a row since {since}, last answer {answer}. "
            f"Its letters stay queued and reach it on its next mill connect. {_wake()._fix_for(status, err, host)}.",
            command="wake",
        )
    except Exception:
        return


def _answer(status: int | None, err: str) -> str:
    """'400 (reason)' for an HTTP answer, else the error type."""
    if status is None:
        return err or "error"
    return f"{status} ({err})" if err else f"{status}"


def _fail_clear(desk: str) -> None:
    with _wake()._FAILS_LOCK:
        _wake()._FAILS.pop(desk, None)


def fail_note(desk: str) -> str:
    """'' or the desk's failing run, for its connect sync wake line (#838)."""
    with _wake()._FAILS_LOCK:
        run = dict(_wake()._FAILS.get(str(desk or "").strip()) or {})
    if not run:
        return ""
    last = _wake()._answer(run.get("status"), str(run.get("err") or ""))
    n = int(run["n"])
    return (f"failing: {n} wake{'' if n == 1 else 's'} in a row since {run['since']}, last {last}; "
            "letters wait for mill connect")


def _bc_log_safe(line: str) -> None:
    try:
        from agent_coord.server.push import _bc_log

        _bc_log(line)
    except Exception:
        return


# Card 827. A failed desk wake retries off the request that queued it. Full jitter
# starts at 5s and doubles, never past 10 min, and the waits stop at about 1 h.
# Every retry posts the same body, so the idempotency key and the lease stay one
# wake, not a new window. A 4xx other than 408 or 429 does not retry. The retry
# stops when the desk connects and the queue drains, or a newer wake for that
# desk succeeds. The timer is process memory: a restart drops it.
RETRY_BASE_S = 5.0
RETRY_CAP_S = 600.0
RETRY_BUDGET_S = 3600.0
RETRY_MAX = 64


def _roll() -> float:
    import random

    return random.random()


def retry_delay(attempt: int, roll: float | None = None) -> float:
    """Full jitter for one retry. Attempt 1 waits up to 5s, then double, never past 10 min.

    roll is 0..1. Omit it to draw one. 1 waits the whole span; 0 waits nothing.
    """
    n = max(1, int(attempt))
    span = min(_wake().RETRY_CAP_S, _wake().RETRY_BASE_S * (2 ** (n - 1)))
    got = _wake()._roll() if roll is None else float(roll)
    if got < 0.0:
        got = 0.0
    elif got > 1.0:
        got = 1.0
    return got * span


def _retryable(status: int | None) -> bool:
    """Timeout, connection error, 408, 429, and 5xx. Any other 4xx or a redirect is not."""
    if status is None:
        return True
    code = int(status)
    if code in (408, 429):
        return True
    return 500 <= code <= 599


# Desk -> how many of its wakes have succeeded. A retry stores the value at arm
# time and stops when a later success moves it.
_OK_GEN: dict[str, int] = {}
_OK_LOCK = threading.Lock()


def _wake_ok(desk: str) -> None:
    """A wake for this desk succeeded. Older retries stop."""
    d = str(desk or "").strip()
    if not d:
        return
    with _wake()._OK_LOCK:
        _wake()._OK_GEN[d] = int(_wake()._OK_GEN.get(d, 0)) + 1


def _ok_gen(desk: str) -> int:
    with _wake()._OK_LOCK:
        return int(_wake()._OK_GEN.get(str(desk or "").strip(), 0))


def _queue_drained(desk: str) -> bool:
    """True when this desk's push queue is empty and no unread mailbox mail remains.

    Card 1005: a short connect can drain push rows without opening the letter.
    Retry must keep going while unread mail alone still needs a wake.
    """
    cn = None
    try:
        from agent_coord.server.records import push as rec_push

        cn = _wake()._book()
        if rec_push.pending(cn, desk) > 0:
            return False
        try:
            from agent_coord.server.push import unread_mail_frames

            if unread_mail_frames(cn, desk, limit=1):
                return False
        except Exception:
            pass
        return True
    except Exception:
        return False
    finally:
        if cn is not None:
            try:
                cn.close()
            except Exception:
                pass


def _arm_retry(
    url: str,
    body: dict[str, Any],
    *,
    key: str | None,
    desk: str,
    hint_id: int | None,
    frame: dict[str, Any],
    status: int | None,
    err: str,
    note: str | None,
    tag: str,
    cn=None,
    wake_id: int = 0,
) -> None:
    """Schedule the next POST off the caller. One line when the budget runs out."""
    _wake()._record_wake_retry(cn, desk, wake_id)
    state: dict[str, Any] = {
        "attempts": 0,
        "spent": 0.0,
        "status": status,
        "err": err,
        "gen": _wake()._ok_gen(desk),
        "alive": True,
    }

    def _stopped() -> bool:
        if not state["alive"]:
            return True
        if _wake()._ok_gen(desk) != state["gen"]:
            state["alive"] = False
            return True
        if frame.get("kind") == "mail":
            cn = None
            try:
                cn = _wake()._book()
                if _wake().mail_picked_up(cn, desk, int(frame.get("id") or 0)):
                    state["alive"] = False
                    return True
            except Exception:
                pass
            finally:
                if cn is not None:
                    try:
                        cn.close()
                    except Exception:
                        pass
        if _wake()._queue_drained(desk):
            state["alive"] = False
            return True
        return False

    def _exhaust() -> None:
        if not state["alive"]:
            return
        state["alive"] = False
        st = state["status"]
        if st is None:
            outcome = f"retry-exhausted attempts={state['attempts']} err={state['err'] or 'Exception'}"
        else:
            outcome = f"retry-exhausted attempts={state['attempts']} status={int(st)}"
        _wake()._wake_log(desk, frame, hint_id, outcome)

    def pump() -> None:
        if not state["alive"]:
            return
        if state["attempts"] >= _wake().RETRY_MAX or state["spent"] >= _wake().RETRY_BUDGET_S:
            _exhaust()
            return
        remain = _wake().RETRY_BUDGET_S - float(state["spent"])
        state["attempts"] = int(state["attempts"]) + 1
        delay = min(_wake().retry_delay(int(state["attempts"])), remain)

        def once() -> None:
            state["spent"] = float(state["spent"]) + delay
            if _stopped():
                return
            st, er = _wake()._post_status(
                url, body, timeout=_wake().WAKE_TIMEOUT_S, key=key, desk=desk, hint_id=hint_id, quiet=True,
            )
            state["status"], state["err"] = st, er
            if st is not None and 200 <= st <= 299:
                state["alive"] = False
                _wake()._wake_ok(desk)
                if note is not None:
                    with _wake()._GATE_LOCK:
                        if _wake()._NOTE.get(desk) == note:
                            _wake()._NOTE.pop(desk, None)
                _wake()._fail_clear(desk)
                _wake()._wake_log(desk, frame, hint_id, f"sent status={st} reason=retry{tag}")
                return
            if not _wake()._retryable(st):
                state["alive"] = False
                return
            pump()

        _wake()._schedule(delay, once)

    pump()


def _rering_wait(desk: str, mid: int, frame: dict[str, Any], *, rkey=None, **kw) -> str:
    """Delay repeated pending mail without delaying a different, NEW letter.

    Card 1615: rkey is the item's re-ring key ((desk, letter id) for mail, a
    non-mail item key otherwise). A non-mail item never goes stuck: past the
    last backoff step it rings again once per last step.
    """
    import time

    key = rkey if rkey is not None else (desk, mid)
    with _wake()._GATE_LOCK:
        state = _wake()._RERINGS.get(key)
        if state is None:
            return ""
        if mid and state["n"] >= len(_wake().RERING_DELAYS):
            if not state.get("stuck"):
                state["stuck"] = True
                _wake()._wake_log(desk, frame, mid, "stuck-ring attempts=4 reason=no-new-mail")
            return "none"
        delay = state["next"] - time.monotonic()
        if delay <= 0:
            return ""
        if state.get("timer"):
            return "deferred"
        state["timer"] = True

    def once():
        with _wake()._GATE_LOCK:
            if _wake()._RERINGS.get(key) is not state:
                return
            state["timer"] = False
        cn = None
        try:
            cn = _wake()._book()
            _wake().post_desk(cn, desk, frame, **kw)
        except Exception as e:
            _wake()._wake_log(desk, frame, mid, f"fail err={type(e).__name__} reason=rering")
        finally:
            if cn is not None:
                cn.close()

    _wake()._schedule(delay, once)
    return "deferred"



def _fail_why(status: int | None, err: str) -> str:
    """Short why token for W9-style meta: no host, url, or receiver text."""
    if status is not None:
        return "http"
    e = str(err or "").lower()
    if "timeout" in e:
        return "timeout"
    if "connect" in e or "refused" in e:
        return "conn"
    return "error"


def _wake_row_for_fail(cn, desk: str, wake_id: int) -> tuple[int, str, int] | None:
    """(id, state, desk_id) for the named wake row, or None.

    A POST with no wake row (wake_id=0: tw.event stall/exit/crash, trailing)
    writes no row state. desk is kept so callers can pass the woken desk.
    """
    if cn is None:
        return None
    wid = int(wake_id or 0)
    if wid <= 0 or not str(desk or "").strip():
        return None
    cur = cn.cursor()
    try:
        cur.execute(
            "SELECT id, state, desk_id FROM wake WHERE id = %s AND type = 'wake'",
            (wid,),
        )
        row = cur.fetchone()
        if not row:
            return None
        return int(row[0]), str(row[1] or ""), int(row[2] or 0)
    finally:
        cur.close()


def _record_wake_fail(
    cn, desk: str, wake_id: int, status: int | None, err: str, *, retry: int
) -> None:
    """missed|queued -> error / wake_fail (card 1111). Best-effort; never raises."""
    try:
        from agent_coord.server import transition as tr
        from agent_coord.server.transition_enums import ActivityType, Reason, State

        got = _wake()._wake_row_for_fail(cn, desk, wake_id)
        if not got:
            return
        wid, state, did = got
        if state not in ("queued", "missed"):
            return
        frm = State.queued if state == "queued" else State.missed
        meta = {
            "status": None if status is None else int(status),
            "why": _wake()._fail_why(status, err),
            "retry": 1 if int(retry or 0) else 0,
        }
        tr.put(
            cn,
            activity_type=ActivityType.wake,
            activity_id=wid,
            from_state=frm,
            to_state=State.error,
            reason=Reason.wake_fail,
            desk_id=did,
            role="office",
            meta=meta,
        )
        cur = cn.cursor()
        try:
            cur.execute(
                "UPDATE wake SET state = 'error' WHERE id = %s AND type = 'wake'"
                " AND state IN ('queued', 'missed')",
                (wid,),
            )
        finally:
            cur.close()
        try:
            from agent_coord.server.records.db import commit as db_commit

            db_commit(cn)
        except Exception:
            pass
    except Exception:
        return


def _record_wake_retry(cn, desk: str, wake_id: int) -> None:
    """error -> retry_armed / wake_retry (card 1111). Best-effort; never raises."""
    try:
        from agent_coord.server import transition as tr
        from agent_coord.server.transition_enums import ActivityType, Reason, State

        got = _wake()._wake_row_for_fail(cn, desk, wake_id)
        if not got:
            return
        wid, state, did = got
        if state != "error":
            return
        tr.put(
            cn,
            activity_type=ActivityType.wake,
            activity_id=wid,
            from_state=State.error,
            to_state=State.retry_armed,
            reason=Reason.wake_retry,
            desk_id=did,
            role="office",
        )
        cur = cn.cursor()
        try:
            cur.execute(
                "UPDATE wake SET state = 'retry_armed' WHERE id = %s AND type = 'wake'"
                " AND state = 'error'",
                (wid,),
            )
        finally:
            cur.close()
        try:
            from agent_coord.server.records.db import commit as db_commit

            db_commit(cn)
        except Exception:
            pass
    except Exception:
        return
