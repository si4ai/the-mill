"""Card 1502, the real flow: a tw run on the client, its hops through the link and outbox into the office handler,
then `connected --history` and `connected --run` on the finished run show the same record tw printed."""
from __future__ import annotations

import sys
from types import SimpleNamespace
from uuid import uuid4

import pytest

from agent_coord.client.tw.link import serve
from agent_coord.client.tw.proc import run_argv
from agent_coord.client.tw.protocol import command_word
from agent_coord.helpers import tw_record
from agent_coord.server.api.mill import rpc
from agent_coord.server.records import join

pytestmark = [pytest.mark.sql, pytest.mark.fresh_schema]


def test_a_tw_run_then_history_and_run_show_its_record(cn, tmp_path, monkeypatch, capfd):
    for name in ("MILL_TW_WATCH", "MILL_SOCK", "MILL_SESSION"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("agent_coord.config.mill_home", lambda: tmp_path)
    monkeypatch.setattr("agent_coord.client.offices.desk_local_file", lambda *a, **k: None)
    monkeypatch.setattr("agent_coord.server.wake.post_desk", lambda *a, **k: None)
    desk = "builder-" + uuid4().hex[:8]
    join.upsert(cn, "Office", desk, "", "a" * 64)
    cn.commit()

    def office(body):
        body = dict(body)
        assert body.pop("verb") == "tw.event"
        return {"ok": True, "result": rpc._h_tw_event(SimpleNamespace(_cn=cn), body, "Office", desk)}

    monkeypatch.setattr("agent_coord.client.http.mill_http_call", office)
    link = serve(desk)
    try:
        code = run_argv(desk, [sys.executable, "-c", "import sys; print('x'); sys.exit(4)"], card=1502, watch_id="w-flow")
        assert link.drain() in ("empty", "ok")
    finally:
        link.close()
    assert code == 4
    err = capfd.readouterr().err.splitlines()
    printed = tw_record.parse(err[-1])
    assert printed is not None and printed["exit_code"] == 4  # card 1579: exit_code, as history

    session = lambda **body: rpc._h_session(SimpleNamespace(_cn=cn), body, "Office", desk)  # noqa: E731  (a one-line stand-in for the rpc session handler in this test)
    (row,) = [e for e in session(history=True, desk=desk)["history"] if e["src"] == "doing"]
    assert row["watch_id"] == "w-flow" and row["command"] == command_word([sys.executable]) and row["card"] == 1502
    assert row["exit_code"] == 4 and row["ended_by"] == "failed" and row["duration_ms"] == printed["duration_ms"]
    assert row["start"] == printed["start"] and row["end"] == printed["end"]
    assert row["version"] == printed["version"] and row["session"] == printed["session"]
    assert (row["bytes_in"], row["bytes_out"]) == (printed["bytes_in"], printed["bytes_out"])
    for ask in ("w-flow", str(row["id"])):
        got = session(run=ask)["runs"][0]
        assert got["state"] == "failed" and got["exit_code"] == 4 and got["command"] == command_word([sys.executable])
        assert got["duration_ms"] == printed["duration_ms"] and got["version"] == printed["version"]
