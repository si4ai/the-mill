# -*- coding: utf-8 -*-
"""holds: take (`hold`), release (`drop`) and the peek list, plus the poke for
holds a reset or retire freed.
"""
from __future__ import annotations

from typing import Any

from agent_coord.const import (
    CONST_ROSTER,
)
from agent_coord.helpers.errors import CoordError
from agent_coord.server.book import Book

import agent_coord.server.api.mill.rpc as _rpc
from .rosters import _next, _office, _stored

def _poke_freed_holds(c: Book, hold_ids: list, *, owner: str | None) -> None:
    """Card 881 / H12-H13: when reset or retire frees holds, send the same hold
    hint a drop sends so a desk waiting on `watch hold NAME` wakes."""
    for hid in hold_ids:
        if hid:
            _rpc._poke(c, "hold", hid, "drop", owner=owner)


def _h_hold(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    from agent_coord.server.records import hold as rec_hold
    from agent_coord.server.records.name import by_id as name_by_id

    from agent_coord.helpers.bounds import resource_name

    # The lock is global. 0.7.x clients send no roster; the record is tagged Office.
    project = project or _office(getattr(c, "_cn", None))
    _rpc._require_live_project(getattr(c, "_cn", None), project, "hold")
    # No resource is the lock list, with or without peek (#326).
    if not str(body.get("resource") or "").strip():
        return _hold_list(c, project)
    key = resource_name(str(body.get("resource") or ""))
    # Read path never takes (#223). Takes never refresh a held row (#1267).
    if body.get("peek"):
        out = rec_hold.peek(c._cn, _stored(project), key)
        if out.get("id") is None:
            # A name never held: say so, so a roster typed here is not a silent free peek.
            from agent_coord.server.records import name as rec_name

            what = " (%s is a roster)" % key if rec_name.get(c._cn, key, CONST_ROSTER) is not None else ""
            out["hint"] = "no hold named %s%s; mill hold --peek lists every lock" % (key, what)
        return out
    from agent_coord.helpers.hold_key import is_kh, key_hash

    kh = body.get("kh")
    if not is_kh(kh):
        raise CoordError("hold: kh must be a sha256; use mill hold NAME to make the release key")
    old_key = body.get("key")
    rows = rec_hold.upsert(
        c._cn, _stored(project), _stored(owner or ""), key, kh,
        old_kh=key_hash(old_key) if old_key is not None else None,
    )
    rec = rows[0] if rows else {}
    ok = int(rec.get("ok") or 0) == 1
    holder_id = int(rec.get("desk_id") or 0)
    holder = _stored(name_by_id(c._cn, holder_id) or "") if holder_id else None
    out = {
        "ok": ok,
        "resource": key,
        "id": rec.get("id"),
        "owner": owner if ok else holder,
        "held": ok,
        "since": str(rec.get("since"))[:26] if rec.get("since") is not None else None,
    }
    if not ok:
        out.update({
            "refused": "held",
            "holder": holder,
            "reason": f"{key} is already held by {holder or 'another caller'}; a second take never refreshes it",
            "next": f"wait, or mill hold {key} --peek; the key holder may mill drop {key} --key KEY",
        })
    elif rec.get("handoff"):
        out["handoff"] = True
    # A refused hold is not news. Poking would look like a new lease (#142).
    if ok:
        _rpc._poke(c, "hold", rec.get("id"), "hold", owner=owner)
    return out


def _h_drop(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    from agent_coord.server.records import hold as rec_hold

    from agent_coord.helpers.bounds import resource_name

    project = project or _office(getattr(c, "_cn", None))
    _rpc._require_live_project(getattr(c, "_cn", None), project, "drop")
    key = resource_name(str(body.get("resource") or ""))
    out = rec_hold.drop(c._cn, _stored(project), _stored(owner or ""), key, body.get("key"))
    if out.get("released"):
        _rpc._poke(c, "hold", out.get("id"), "drop", owner=owner)
    return out


def _hold_list(c: Book, project: str) -> Any:
    """hold --peek with no resource: every lock held. Read only (#234)."""
    from agent_coord.server.records import hold as rec_hold
    from agent_coord.server.records import name as rec_name

    who = _stored(project)
    if not who or rec_name.get(c._cn, who, CONST_ROSTER) is None:
        raise CoordError(_next("hold: unknown roster %s" % (who or "(empty)"), "list them: mill member"))
    holds = []
    for rec in rec_hold.find(c._cn, held=True) or []:
        desk = _stored(str(rec.get("desk") or ""))
        if not desk:
            continue
        resource = rec.get("resource")
        if resource is None or str(resource) == "":
            continue
        holds.append(
            {
                "resource": str(resource),
                "owner": desk,
                "id": rec.get("id"),
                "since": rec.get("updated"),
                # Roster and labels for --group-by (#274); holds list flat by default.
                "roster": _stored(rec.get("roster") or "") or None,
                "labels": _rpc._json_names(rec.get("labels")),
            }
        )
    return {"ok": True, "project": who, "holds": holds}
