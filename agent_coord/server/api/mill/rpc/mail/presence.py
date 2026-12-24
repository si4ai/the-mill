# -*- coding: utf-8 -*-
"""offline recipient and webhook wake presence notices."""
from __future__ import annotations

from typing import Any

from agent_coord.const import (
    CONST_DESK,
    CONST_MAIL,
    CONST_ROSTER,
)
from agent_coord.helpers.errors import CoordError
from agent_coord.helpers.ident import desk as desk_stem
from agent_coord.server.book import Book

import agent_coord.server.api.mill.rpc as _rpc
from ..rosters import _connect_roster, _live_dest_kind, _next, _stored


def _offline_warning(desks: list[str]) -> str:
    """One line listing desks that were not sitting (#152)."""
    tail = "(not on Hub / no recent join); mail is stored until they connect"
    if len(desks) == 1:
        return f"desk {desks[0]!r} looks offline {tail}"
    listed = ", ".join(repr(name) for name in desks)
    return f"desks {listed} look offline {tail}"

def _webhook_wake_line(rows: list[tuple[str, str | None]]) -> str:
    """Card 1277: an armed desk will wake by webhook. Last stamp only when the book has one."""
    parts: list[str] = []
    for name, last in rows:
        bit = repr(name)
        if last:
            bit = f"{bit} (last {last})"
        parts.append(bit)
    noun = "desk" if len(parts) == 1 else "desks"
    listed = parts[0] if len(parts) == 1 else ", ".join(parts)
    return f"{noun} {listed} will wake by webhook"

def _webhook_fail_line(rows: list[tuple[str, str]]) -> str:
    """Card 1277: a recent failure replaces the wake line. The note is the server's own run text."""
    parts = [f"{name!r} {note}" for name, note in rows]
    if len(parts) == 1:
        return f"desk {parts[0]}"
    return "desks " + "; ".join(parts)

def _presence_lines(c: Book, offline: list[str]) -> list[str]:
    """Card 1277: split the offline list by the book.

    Armed is the seat webhook (wake_reach). A desk with no wake keeps the offline
    line. An armed desk says it will wake by webhook, unless the server still has
    a failing run (fail_note), in which case that failure is the line.
    A reach miss leaves the old offline line.
    """
    if not offline:
        return []
    names: list[str] = []
    seen: set[str] = set()
    for name in offline:
        if name in seen:
            continue
        seen.add(name)
        names.append(name)
    try:
        from agent_coord.server.records import join as rec_join

        reach = rec_join.wake_reach(c._cn, names) or {}
    except Exception:
        reach = {}
    from agent_coord.server.wake import fail_note

    quiet: list[str] = []
    waking: list[tuple[str, str | None]] = []
    failing: list[tuple[str, str]] = []
    for name in names:
        row = reach.get(name) or {}
        if not row.get("armed"):
            quiet.append(name)
            continue
        note = ""
        try:
            note = str(fail_note(name) or "")
        except Exception:
            note = ""
        if note:
            failing.append((name, note))
            continue
        last = row.get("last_wake")
        waking.append((name, str(last) if last else None))
    lines: list[str] = []
    if quiet:
        lines.append(_offline_warning(quiet))
    if waking:
        lines.append(_webhook_wake_line(waking))
    if failing:
        lines.append(_webhook_fail_line(failing))
    return lines

def _offline_dests(c: Book, project: str, resolved, via_roster) -> list[str]:
    """Explicit desk targets that look offline, in send order (#152).

    Not sitting in a push room and no seat touched in the last 10 minutes. One
    seat read for the whole dest list, by desk id (#176, F23). It used to be the
    project's full seat list (activity JSON per seat) scanned in python.
    """
    from datetime import datetime

    from agent_coord.server.records import join as rec_join
    from agent_coord.server.records import name as rec_name

    offline: list[str] = []
    looked: list[tuple[str, int | None]] = []
    for kind_a, to in resolved:
        if kind_a != CONST_DESK or to in via_roster:
            continue
        try:
            from agent_coord.server.push import HUB

            desk_id = rec_name.get(c._cn, to, CONST_DESK)
            room_key = desk_stem(to)
            if desk_id is not None and room_key and room_key in (HUB.rooms or {}):
                continue
            looked.append((to, None if desk_id is None else int(desk_id)))
        except Exception:
            pass
    seats: dict[int, Any] | None = None
    if any(d is not None for _to, d in looked):
        try:
            seats = rec_join.seen(c._cn, _stored(project), [d for _to, d in looked if d is not None])
        except Exception:
            seats = None
    for to, desk_id in looked:
        fresh = False
        if desk_id is not None:
            if seats is None:
                continue
            upd = seats.get(desk_id)
            if upd is not None:
                try:
                    age = (datetime.now() - upd.replace(tzinfo=None)).total_seconds()
                except Exception:
                    age = 99999
                fresh = age <= 600
        if not fresh:
            offline.append(_stored(to))
    return offline
