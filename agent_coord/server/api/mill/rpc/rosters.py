# -*- coding: utf-8 -*-
"""roster and project name lookups shared by every domain module.

This is the leaf of the package: it imports no sibling module. Each helper
reads the name table and either returns a stored name or refuses with a
CoordError that names the valid choices.
"""
from __future__ import annotations

from typing import Any

from agent_coord.const import (
    CONST_DESK,
    CONST_OFFICE,
    CONST_ROSTER,
)
from agent_coord.helpers.errors import CoordError

def _stored(value: Any) -> str:
    """Catalog name as stored."""
    return str(value or "").strip()


def _live_projects(cn) -> list[str]:
    """Live project names. Office first, then the rest by name."""
    from agent_coord.server.records import name as rec_name

    names: list[str] = []
    # Rosters only, in id order: the catalog minus desks, labels, trees, files (F23).
    for raw in rec_name.live_roster_names(cn) or []:
        nm = _stored(raw)
        if nm:
            names.append(nm)
    office = _office(cn)
    names.sort(key=lambda s: (s != office, s.lower()))
    return names


def _office(cn) -> str:
    """Stored name of the Office roster, id 1 (an Admin may rename it, #722)."""
    from agent_coord.server.admin.guard import office_name

    return office_name(cn)


def _project_alias(cn, project: str) -> str:
    """The protocol name Office means roster id 1, whatever it is called now (#722)."""
    if project and project.casefold() == CONST_OFFICE.casefold() and cn is not None:
        return _office(cn)
    return project


def _next(text: str, step: str) -> str:
    """Card 735: a not-found line names the command that lists the valid names."""
    from agent_coord.helpers.next_cmd import with_next

    return with_next(text, step)


def _require_live_project(cn, project: str, command: str) -> str:
    """Refuse an unknown, retired, or empty project before any write (#237)."""
    from agent_coord.helpers.projects import project_refusal
    from agent_coord.server.records import name as rec_name

    who = _stored(project)
    # One indexed lookup on the happy path; the roster list only for the refusal (F23).
    if who and cn is not None:
        got = rec_name.live_roster(cn, who)
        if got is not None and _stored(got) == who:
            return who
    err = project_refusal(command, who, _live_projects(cn))
    if err:
        raise CoordError(err)
    return who


def _check_roster(cn, command: str, name: str) -> None:
    """Refuse a sender roster that is not a live roster (#241). Any roster works (0.7.0)."""
    from agent_coord.server.records import name as rec_name

    if not name:
        return
    if len(name) > 64 or rec_name.get(cn, name, CONST_ROSTER) is None:
        raise CoordError(f"{command}: no such roster {name[:64]}")


def _seat_roster(cn, desk: str) -> str:
    """Sender roster from the seat: the desk's single non-Office roster (Admin counts), else Office."""
    from agent_coord.server.records import member as rec_member

    office = _office(cn)
    if not desk:
        return office
    names = {str(r.get("slot") or "") for r in (rec_member.select(cn, "", desk, CONST_ROSTER) or [])}
    names.discard("")
    names.discard(office)
    return names.pop() if len(names) == 1 else office


def _connect_roster(cn, desk: str, name: str) -> str:
    """Sender roster named at mill connect ROSTER DESK (#337); the desk must be on it."""
    from agent_coord.server.records import member as rec_member

    want = _project_alias(cn, _stored(name))
    office = _office(cn)
    if want == office:
        return office
    names = {_stored(r.get("slot")) for r in (rec_member.select(cn, "", desk, CONST_ROSTER) or [])}
    if want not in names:
        raise CoordError(
            f"mail: {desk} is not on roster {want[:64]}, the roster this connect named; "
            "pass --roster NAME, or connect on a roster this desk is on"
        )
    return want


def _live_dest_kind(cn, name: str) -> str:
    """desk or roster already in the name table. Desk wins when the bare string is shared."""
    from agent_coord.server.records import name as rec_name

    for kind in (CONST_DESK, CONST_ROSTER):
        if rec_name.get(cn, name, kind) is not None:
            return kind
    return ""
