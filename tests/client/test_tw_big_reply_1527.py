# -*- coding: utf-8 -*-
"""Card 1527: a mill call with a large reply passes the per-run endpoint; a reply past the cap says why."""
from __future__ import annotations

import socket

import pytest

from agent_coord.client.tw import run_ipc
from agent_coord.client.tw.run_ipc import ERR_ENDED, LINE_MAX, REPLY_MAX, RunGate, call_parent, try_forward
from agent_coord.helpers.errors import CoordError

pytestmark = pytest.mark.skipif(not hasattr(socket, "AF_UNIX"), reason="unix socket")


@pytest.fixture
def gate(tmp_path, monkeypatch):
    monkeypatch.setattr("agent_coord.config.mill_home", lambda: tmp_path)
    box = {"size": 0}

    def call_fn(verb, args, watch_id):
        return {"ok": True, "rows": ["x" * 120] * box["size"]}

    one = RunGate("desk-a", "tw-big", call_fn, lambda body: True)
    one.open()
    pointer = {"kind": one.kind, "address": one.address, "pid": one.pid, "start": one.start, "watch_id": "tw-big"}
    monkeypatch.setattr(run_ipc, "lookup_parent", lambda: pointer)
    try:
        yield box
    finally:
        one.close()


def test_the_full_score_list_size_comes_through(gate):
    gate["size"] = 1000  # about 122 KB of JSON, the size of `mill score the-mill`
    assert gate["size"] * 120 > 3 * LINE_MAX
    got = try_forward({"verb": "score", "project": "the-mill"})
    assert got["ok"] is True and len(got["rows"]) == 1000


def test_a_reply_past_the_cap_is_refused_for_what_it_is(gate, monkeypatch):
    monkeypatch.setattr(run_ipc, "REPLY_MAX", 50_000)
    gate["size"] = 1000
    with pytest.raises(CoordError) as err:
        try_forward({"verb": "score", "project": "the-mill"})
    assert str(err.value) == run_ipc.ERR_REPLY_LONG and str(err.value) != ERR_ENDED


def test_a_request_is_still_one_short_line(gate):
    pointer = run_ipc.lookup_parent()
    with pytest.raises(OSError, match=run_ipc.ERR_LONG):
        call_parent(pointer, {"type": "call", "verb": "todo", "args": {"need": "x" * (LINE_MAX + 10)}})
    assert REPLY_MAX > LINE_MAX
