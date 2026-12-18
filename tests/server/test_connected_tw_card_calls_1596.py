# -*- coding: utf-8 -*-
"""Card 1596: mill connected shows the tw --card id on live doings, and counts the tw runs a
paired session rides (the connect posts those hops itself, so they carry no session stamp)."""
from __future__ import annotations

from types import SimpleNamespace

import threading

import pytest

from agent_coord.server import desk_sessions


def _sessions(ws):
    return {r["name"]: r for r in desk_sessions.listing([ws])}


def test_a_tw_run_counts_once_on_its_paired_session():
    ws = SimpleNamespace()
    desk_sessions.note(ws, "open", {"name": "s-aaaa11", "tw": "", "label": "sub"})
    assert _sessions(ws)["s-aaaa11"]["calls"] == 0
    desk_sessions.tw_run(ws, "s-aaaa11", "tw-1")
    desk_sessions.tw_run(ws, "s-aaaa11", "tw-1")  # the end record names the same run
    row = _sessions(ws)["s-aaaa11"]
    assert row["calls"] == 1 and row["last_call"] == "tw"
    desk_sessions.tw_run(ws, "s-aaaa11", "tw-2")
    assert _sessions(ws)["s-aaaa11"]["calls"] == 2


def test_the_root_session_and_empty_names_make_no_row():
    ws = SimpleNamespace()
    desk_sessions.tw_run(ws, "root", "tw-1")
    desk_sessions.tw_run(ws, "", "tw-2")
    desk_sessions.tw_run(ws, "s-bbbb22", "")
    assert desk_sessions.listing([ws]) == []


def test_a_mill_call_still_counts_beside_tw_runs():
    ws = SimpleNamespace()
    desk_sessions.note(ws, "open", {"name": "s-cccc33", "tw": "", "label": ""})
    desk_sessions.call(ws, {"name": "s-cccc33"}, "inbox")
    desk_sessions.tw_run(ws, "s-cccc33", "tw-9")
    row = _sessions(ws)["s-cccc33"]
    assert row["calls"] == 2


def test_the_outbox_posts_the_start_session_as_session_name():
    from agent_coord.client.tw.outbox import _post_body

    body = _post_body({"watch_id": "tw-1", "kind": "start", "session": "s-aaaa11"})
    assert body["session_name"] == "s-aaaa11" and "session" not in body
    end = _post_body({"watch_id": "tw-1", "kind": "exit", "session": "s-aaaa11"})
    assert "session_name" not in end


def test_the_connect_link_keeps_the_start_session(tmp_path, monkeypatch):
    """The connect's tw link copies the session name from a start hop into the posted hop."""
    from agent_coord.client.tw import link as link_mod

    monkeypatch.setenv("AGENT_COORD_MILL_HOME", str(tmp_path / "home"))
    link = link_mod.Link.__new__(link_mod.Link)
    kept: list[dict] = []

    class Outbox:
        def add(self, body):
            kept.append(dict(body))
            return 1

    link._outbox = Outbox()
    link._kick = threading.Event()
    link._peers_lock = threading.Lock()
    link._by_watch = {}
    link._remember = lambda wid, msg: None
    peer = SimpleNamespace(watch_ids=set())
    link._event(peer, {"type": "event", "watch_id": "tw-1", "kind": "start", "card": 1596,
                       "session": "s-aaaa11"})
    link._event(peer, {"type": "event", "watch_id": "tw-2", "kind": "start", "session": "bad name!"})
    assert kept[0]["session"] == "s-aaaa11" and kept[0]["card"] == 1596
    assert "session" not in kept[1]


pytest_sql = pytest.mark.sql


@pytest_sql
def test_live_doings_show_the_tw_card(cn):
    from agent_coord.server.api.mill import rpc
    from agent_coord.server.records.doing import live_doings
    from agent_coord.server.records import join

    desk = "d1596"
    join.upsert(cn, "Office", desk, "", "a" * 64)
    rpc._h_tw_event(SimpleNamespace(_cn=cn), {"watch_id": "w1596-a", "kind": "start", "card": 1596}, "", desk)
    rpc._h_tw_event(SimpleNamespace(_cn=cn), {"watch_id": "w1596-b", "kind": "start"}, "", desk)
    cn.commit()
    rows = {d["watch_id"]: d for d in live_doings(cn, [desk])[desk]["doings"]}
    assert rows["w1596-a"]["card"] == 1596
    assert rows["w1596-b"]["card"] is None
