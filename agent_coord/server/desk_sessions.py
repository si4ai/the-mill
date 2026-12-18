"""Card 1448: the child sessions under a desk's live connect.

A desk's connect shares its one /ws with its children and with paired shells.
The bridge stamps each paired shell's calls with {name, tw, label} and sends a
session_note when a pass is redeemed or the parent ends it. This module keeps
that list on the socket (in memory: a session lives only as long as its
connect) and reads it back for `mill connected` and the Wall's GET /api/v1/doing,
the same read, so both show the same rows. Card 1453: when mill connect
--take sits, the list moves onto the new socket so the child sessions stay paired.
"""

from __future__ import annotations

import time
from typing import Any

SESSIONS_MAX = 64  # matches the client's PAIR_MAX
TW_RUNS_KEPT = 256  # card 1596: watch ids remembered per session so a run counts once
_ATTR = "_mill_sessions"


def _clean(sess: Any) -> dict[str, str] | None:
    if not isinstance(sess, dict):
        return None
    name = " ".join(str(sess.get("name") or "").split())[:64]
    if not name:
        return None
    return {
        "name": name,
        "tw": " ".join(str(sess.get("tw") or "").split())[:64],
        "label": " ".join(str(sess.get("label") or "").split())[:80],
    }


def _table(ws: Any) -> dict[str, dict[str, Any]]:
    table = getattr(ws, _ATTR, None)
    if table is None:
        table = {}
        try:
            setattr(ws, _ATTR, table)
        except Exception:
            return {}
    return table


def _row(ws: Any, sess: dict[str, str], now: float) -> dict[str, Any] | None:
    table = _table(ws)
    row = table.get(sess["name"])
    if row is None:
        if len(table) >= SESSIONS_MAX:
            return None
        row = {"since": now, "calls": 0, "last_call": "", "last_at": None}
        table[sess["name"]] = row
    row["tw"] = sess["tw"] or row.get("tw", "")
    row["label"] = sess["label"] or row.get("label", "")
    return row


def note(ws: Any, kind: str, sess: Any, now: float | None = None) -> None:
    """A session_note frame: open (pass redeemed) or end (parent ended it)."""
    s = _clean(sess)
    if s is None:
        return
    t = time.time() if now is None else now
    if kind == "open":
        _row(ws, s, t)
    elif kind == "end":
        _table(ws).pop(s["name"], None)


def call(ws: Any, sess: Any, verb: str, now: float | None = None) -> str:
    """Record one stamped call; returns "via NAME" text for the records ("" when unstamped)."""
    s = _clean(sess)
    if s is None:
        return ""
    t = time.time() if now is None else now
    row = _row(ws, s, t)
    if row is not None:
        row["calls"] += 1
        row["last_call"] = str(verb or "")[:40]
        row["last_at"] = t
    return s["name"]


def tw_run(ws: Any, name: Any, watch_id: Any, now: float | None = None) -> None:
    """Card 1596: count one tw run a paired session rode (its start or end hop names the session).

    The connect posts tw hops itself, so they carry no bridge session stamp. A run counts once,
    whether its start, its end record, or both name the session. The root session is not a row.
    """
    who = " ".join(str(name or "").split())[:64]
    wid = " ".join(str(watch_id or "").split())[:64]
    if not who or not wid or who == "root":
        return
    t = time.time() if now is None else now
    row = _row(ws, {"name": who, "tw": "", "label": ""}, t)
    if row is None:
        return
    seen = row.setdefault("tw_runs", set())
    if wid in seen:
        return
    if len(seen) >= TW_RUNS_KEPT:
        seen.clear()
    seen.add(wid)
    row["calls"] += 1
    row["last_call"] = "tw"
    row["last_at"] = t


def listing(sockets: list[Any], doings: list[dict[str, Any]] | None = None, now: float | None = None) -> list[dict[str, Any]]:
    """Rows for one desk: name, tw, label, doing, last_call, last_call_age_s, age_s, calls.

    doing is the live tw run's text whose watch_id is the session's tw run, so the
    row says what that subagent is doing right now.
    """
    t = time.time() if now is None else now
    by_tw: dict[str, str] = {}
    for d in doings or []:
        wid = str(d.get("watch_id") or "")
        if wid and wid not in by_tw:
            by_tw[wid] = str(d.get("doing") or d.get("text") or "")
    rows = []
    for ws in sockets:
        for name, r in (getattr(ws, _ATTR, None) or {}).items():
            rows.append({
                "name": name,
                "tw": r.get("tw", ""),
                "label": r.get("label", ""),
                "doing": by_tw.get(r.get("tw", ""), ""),
                "calls": r.get("calls", 0),
                "last_call": r.get("last_call", ""),
                "last_call_age_s": int(t - r["last_at"]) if r.get("last_at") else None,
                "age_s": int(t - r["since"]),
            })
    rows.sort(key=lambda x: x["name"])
    return rows



def take_over(dst: Any, src_sockets: list[Any]) -> None:
    """Move the child-session list from the old sockets onto the new sit (card 1453)."""
    merged: dict[str, dict[str, Any]] = {}
    for ws in src_sockets:
        table = getattr(ws, _ATTR, None) or {}
        if isinstance(table, dict):
            merged.update(table)
        try:
            setattr(ws, _ATTR, {})
        except Exception:
            pass
    try:
        existing = getattr(dst, _ATTR, None)
        if isinstance(existing, dict) and existing:
            merged = {**merged, **existing}
        setattr(dst, _ATTR, merged)
    except Exception:
        pass


def for_desk(desk: str, doings: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """The child sessions of desk's live connect ([] when it has none or is not sitting)."""
    from agent_coord.server.push import HUB, _desk_room_keys

    rooms = HUB.rooms or {}
    sockets = [ws for k in _desk_room_keys(desk) for ws in list(rooms.get(k) or ())]
    return listing(sockets, doings)
