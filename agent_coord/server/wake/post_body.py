"""The desk webhook POST body (wake_body), the wake reason and wake-on words,
the desk roster named in a wake, and the join test POST (test_fire).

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


# The frame keys a receiver's walk reads (client.dispatch public_frame), and no others.
FRAME_KEYS = ("kind", "type", "id", "hint", "detail", "idem")


def wake_body(
    desk: str,
    frame: dict[str, Any],
    *,
    pending: int,
    test: bool = False,
    roster: str = "",
    reason: str | None = None,
    room: str | None = None,
    pending_count: int = 0,
    last_note: str | None = None,
    lease: str | None = None,
) -> dict[str, Any]:
    """The POST body: the same frame a sitting desk gets on /ws (with its poke key, idem),
    trimmed to the keys the redirector walk reads, plus one wake block. No letter or card text.

    #627: roster sits next to desk, so a receiver that routes many desks (a room
    barker) knows the target. wake.reason is addressed or room (null on the join
    test); wake.room is the room name, or null off a room.

    F144: pending_count is how many items the last lease held back (0 on a
    fresh wake); last_note is the note the last run left with mill wake-done, or null.
    """
    from agent_coord.server.mill_json import stamp_mill

    body: dict[str, Any] = {k: frame[k] for k in _wake().FRAME_KEYS if frame.get(k) not in (None, "")}
    if test:
        # #669: a join test POST has its own id, so a receiver can log and dedupe it.
        # It never takes or counts toward the window (test_fire posts directly).
        import uuid

        body = {"kind": "wake-test", "id": f"wake-test-{uuid.uuid4().hex[:12]}"}
    body["desk"] = desk
    body["roster"] = str(roster or "") or None
    body["wake"] = {
        "reason": None if test else (reason or _wake().ADDRESSED),
        "room": None if test else (room or None),
        "pending": int(pending),
        "pending_count": 0 if test else int(pending_count),
        "last_note": None if test else (last_note or None),
        "lease": None if test else (lease or None),
        "window_s": int(_wake().lease_s()),
        "cap_s": int(_wake().cap_s()),
        "next": (
            "nothing to do: this is the join test"
            if test
            else f"mill connect -r {desk}: the sync line hands over every waiting hint and letter, "
            "and this desk's routes walk them. A busy answer means another session has the seat "
            "and gets these letters: stop. Last step of the run: mill wake-done --lease LEASE --note TEXT "
            "(LEASE is wake.lease; one wake at a time; letters that came meanwhile ring once after it). "
            "export MILL_LEASE=LEASE first: every mill command then renews the lease, up to cap_s"
        ),
    }
    return stamp_mill(body)


ADDRESSED = "addressed"
# Card 1141: tw.event kinds that ring on an empty queue.
TW_ALERTS = frozenset({"stall", "match"})
ROOM = "room"
# #628: the desk's choice at join. addressed: a room-only item does not POST.
WAKE_ON_ALL = "all"
WAKE_ON = (WAKE_ON_ALL, ADDRESSED)


def desk_roster(cn, desk: str) -> str:
    """The roster a wake names next to the desk (#627): the desk's one roster
    other than Office, else Office. The same rule a send uses for its sender roster."""
    try:
        from agent_coord.server.api.mill.rpc import _seat_roster

        return str(_seat_roster(cn, desk) or "")
    except Exception:
        return ""


def _fix_for(status: int | None, err: str, host: str) -> str:
    if status is None:
        return f"could not reach {host} ({err or 'error'}); check the URL and that the routine exists, then run it again"
    if status in (401, 403):
        return f"{host} refused the key ({status}); copy the key from the routine again and re-run mill join with it"
    if status == 404:
        return f"{host} has no webhook at that URL (404); copy the URL from the routine again"
    if 300 <= status <= 399:
        return f"{host} answered with a redirect ({status}); a wake never follows one; use the routine's final URL"
    return f"{host} answered {status}; try again, or check the routine"


def test_fire(url: str, key: str, desk: str, *, roster: str = "") -> dict[str, Any]:
    """One test POST. {ok, status, host, fix?}. Never the URL path or the key."""
    try:
        url, host = _wake().check_url(url)
    except _wake().WakeRefused as e:
        return {"ok": False, "status": None, "host": "", "fix": str(e)}
    if not _wake().public_host(host):
        return {"ok": False, "status": None, "host": host,
                "fix": f"{host} does not resolve to a public address from this wall"}
    status, err = _wake()._post_status(url, _wake().wake_body(desk, {}, pending=0, test=True, roster=roster),
                               timeout=_wake().WAKE_TIMEOUT_S, key=key, desk=desk, hint_id=None)
    ok = status is not None and 200 <= status <= 299
    out: dict[str, Any] = {"ok": ok, "status": status, "host": host}
    if not ok:
        out["fix"] = _wake()._fix_for(status, err, host)
    return out
