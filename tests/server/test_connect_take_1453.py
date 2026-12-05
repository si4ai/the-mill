# -*- coding: utf-8 -*-
"""Card 1453: pair child sessions across mill connect --take, and log busy and superseded as rows."""
from __future__ import annotations

import asyncio

import pytest

from agent_coord.server import connect_activity as ca
from agent_coord.server import desk_sessions
from agent_coord.server.push import Hub, WS_REPLACED


def _desk_id(cn, name: str) -> int:
    cur = cn.cursor()
    try:
        cur.execute(
            "SELECT id FROM name WHERE type='desk' AND name=%s AND deleted IS NULL LIMIT 1",
            (name,),
        )
        row = cur.fetchone()
        assert row, name
        return int(row[0])
    finally:
        cur.close()


def _rows(cn, desk_id: int):
    cur = cn.cursor(dictionary=True)
    try:
        cur.execute(
            "SELECT activity_type, from_state, to_state, reason, join_key, meta"
            " FROM transition WHERE activity_type='doing' AND join_key LIKE %s ORDER BY id",
            (f"connect:{desk_id}:%",),
        )
        return list(cur.fetchall())
    finally:
        cur.close()


@pytest.mark.sql
def test_emit_busy_and_superseded_rows(cn, monkeypatch):
    from tests.server.records.conftest import seed_names

    monkeypatch.setenv("AGENT_COORD_TRANSITION_MODE", "capture")
    seed_names(cn, ("c1453", "roster"), ("desk1453", "desk"))
    did = _desk_id(cn, "desk1453")
    ca.reset_for_tests()
    sid = ca.emit_connect(cn, desk_id=did, session_id=14531)
    ca.emit_busy(cn, desk_id=did, since="2026-12-04T18:00:00Z")
    ca.emit_superseded(cn, desk_id=did)
    new_sid = ca.emit_connect(cn, desk_id=did, session_id=14532)
    cn.commit()

    got = _rows(cn, did)
    keys = {(r["from_state"], r["to_state"], r["reason"]) for r in got}
    assert ("seated", "connected", "connect") in keys
    assert ("connected", "connected", "busy") in keys
    assert ("connected", "seated", "superseded") in keys
    busy = next(r for r in got if r["reason"] == "busy")
    assert busy["join_key"] == ca.join_key(did, sid)
    meta = busy.get("meta") or {}
    if isinstance(meta, str):
        import json

        meta = json.loads(meta)
    assert meta.get("since") == "2026-12-04T18:00:00Z"
    superseded = next(r for r in got if r["reason"] == "superseded")
    assert superseded["join_key"] == ca.join_key(did, sid)
    connects = [r for r in got if r["reason"] == "connect"]
    assert any(r["join_key"] == ca.join_key(did, new_sid) for r in connects)
    # the holder is still logged on its own session; busy does not invent a third key
    assert sid != new_sid


@pytest.mark.sql
def test_busy_does_not_end_the_live_session(cn, monkeypatch):
    from tests.server.records.conftest import seed_names

    monkeypatch.setenv("AGENT_COORD_TRANSITION_MODE", "capture")
    seed_names(cn, ("c1453b", "roster"), ("desk1453b", "desk"))
    did = _desk_id(cn, "desk1453b")
    ca.reset_for_tests()
    sid = ca.emit_connect(cn, desk_id=did, session_id=14533)
    ca.emit_busy(cn, desk_id=did)
    ca.emit_disconnect(cn, desk_id=did)
    cn.commit()
    got = _rows(cn, did)
    disc = next(r for r in got if r["reason"] == "disconnect")
    assert disc["join_key"] == ca.join_key(did, sid)
    assert disc["to_state"] == "seated"


class _FakeWS:
    def __init__(self, name: str = "") -> None:
        self.name = name
        self.sent: list[str] = []
        self.closed: list[int] = []

    async def send_text(self, text: str) -> None:
        self.sent.append(text)

    async def close(self, code: int = 1000) -> None:
        self.closed.append(code)


def test_take_over_moves_session_list():
    old, new = _FakeWS("old"), _FakeWS("new")
    desk_sessions.note(old, "open", {"name": "tw-1453", "tw": "tw-1453", "label": "card 1453"}, now=10.0)
    desk_sessions.call(old, {"name": "tw-1453", "tw": "tw-1453"}, "inbox", now=11.0)
    desk_sessions.take_over(new, [old])
    rows = desk_sessions.listing([new], now=20.0)
    assert [r["name"] for r in rows] == ["tw-1453"]
    assert rows[0]["calls"] == 1
    assert rows[0]["label"] == "card 1453"
    assert desk_sessions.listing([old], now=20.0) == []


def test_sessions_pair_across_take(monkeypatch) -> None:
    monkeypatch.setattr("agent_coord.server.push._mark_join_socket", lambda desk, *, up: None)
    monkeypatch.setattr("agent_coord.server.push._emit_superseded", lambda desk: None)
    hub = Hub()
    old, new = _FakeWS("old"), _FakeWS("new")
    desk_sessions.note(old, "open", {"name": "helper", "tw": "tw-1", "label": "pair"}, now=1.0)

    async def go() -> None:
        await hub.add("DESK_1453", old)
        await hub.add("DESK_1453", new, refuse=False)

    asyncio.run(go())
    assert hub.rooms.get("DESK_1453") == {new}
    assert old.closed == [WS_REPLACED]
    rows = desk_sessions.listing([new], now=30.0)
    assert [r["name"] for r in rows] == ["helper"]
    assert rows[0]["tw"] == "tw-1"
    assert desk_sessions.listing([old], now=30.0) == []
