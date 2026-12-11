"""Card 1575: one hop must not hold a desk's tw outbox, and a stall says so.

The 0.8.22 remeasure found two connects with about 1700 and 980 queued hops and a silent log.
The link's sender posted through mill_http_call, which finds the desk by the launching shell's
pid. Both connects had been reparented (that shell exited), so every post found no desk, waited
3 s and raised. Card 1508's tests stubbed mill_http_call, so the real path was never run.
"""
from __future__ import annotations

import os
import threading
import time

import pytest

from agent_coord.client import ws
from agent_coord.client.tw import link as link_mod
from agent_coord.client.tw.link import serve
from agent_coord.client.tw.outbox import REFUSALS_BEFORE_QUARANTINE, Outbox, outbox_path, send_pending

pytestmark = pytest.mark.skipif(os.name == "nt", reason="launcher pids are a posix shape here")


def _home(monkeypatch, tmp_path):
    for name in ("MILL_SOCK", "MILL_SESSION", "MILL_TW_WATCH"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("agent_coord.config.mill_home", lambda: tmp_path)
    monkeypatch.setattr("agent_coord.client.offices.desk_local_file", lambda *a, **k: None)
    monkeypatch.setattr("agent_coord.client.offices.current_host_key", lambda: "")
    monkeypatch.setattr("agent_coord.client.http.link_before_sit", lambda: True)


def _queue(desk: str, n: int) -> None:
    box = Outbox(outbox_path(desk))
    for i in range(n):
        box.add({"watch_id": "tw-%d" % i, "kind": "start", "ts_ms": i, "cmd": "git"})
    box.close()


def test_a_reparented_connect_posts_its_hops_over_its_own_socket(tmp_path, monkeypatch) -> None:
    _home(monkeypatch, tmp_path)
    ws.write_rpc_bridge("poison-a", port=1, secret="s", pid=os.getpid(), parent_pid=2147483000)
    assert ws.bridge_for_parent() is None  # the launching shell is gone
    sent: list[dict] = []

    def own(desk, body, *, timeout_s=35.0):
        assert desk == "poison-a"
        sent.append(dict(body))
        return {"ok": True, "result": {}}

    monkeypatch.setattr(ws, "own_bridge_call", own)
    monkeypatch.setattr(
        "agent_coord.client.http.mill_http_call", lambda body: pytest.fail("posted by launcher pid")
    )
    _queue("poison-a", 3)
    link = serve("poison-a")
    try:
        link.drain()
        assert [b["watch_id"] for b in sent if b.get("verb") == "tw.event"] == ["tw-0", "tw-1", "tw-2"]
    finally:
        link.close()


def test_a_row_the_office_keeps_refusing_moves_aside_and_the_rest_send(tmp_path, monkeypatch) -> None:
    _home(monkeypatch, tmp_path)
    box = Outbox(outbox_path("poison-b"))
    for i in range(3):
        box.add({"watch_id": "tw-%d" % i, "kind": "start", "ts_ms": i})
    sent: list[str] = []
    notes: list[str] = []

    def call(body):
        if body["watch_id"] == "tw-0":
            return {"ok": False, "error": "tw.event: exit_code must be an integer"}
        sent.append(body["watch_id"])
        return {"ok": True}

    results = [send_pending(box, call, notes.append) for _ in range(REFUSALS_BEFORE_QUARANTINE + 2)]
    assert results[: REFUSALS_BEFORE_QUARANTINE - 1] == ["down"] * (REFUSALS_BEFORE_QUARANTINE - 1)
    assert sent == ["tw-1", "tw-2"]
    assert box.count() == 0
    dead = box._db.execute("SELECT watch_id, error FROM hop_dead").fetchall()
    assert [tuple(r) for r in dead] == [("tw-0", "tw.event: exit_code must be an integer")]
    assert len(notes) == 1 and "hop_dead" in notes[0] and "exit_code must be an integer" in notes[0]
    box.close()


def test_busy_and_no_answer_never_move_a_row_aside(tmp_path, monkeypatch) -> None:
    _home(monkeypatch, tmp_path)
    box = Outbox(outbox_path("poison-c"))
    box.add({"watch_id": "tw-0", "kind": "exit", "exit_code": 0, "ts_ms": 1})
    for _ in range(REFUSALS_BEFORE_QUARANTINE + 2):
        assert send_pending(box, lambda body: {"ok": False, "code": "busy", "msg": "busy"}) == "busy"
    for _ in range(REFUSALS_BEFORE_QUARANTINE + 2):
        assert send_pending(box, lambda body: (_ for _ in ()).throw(OSError("unreachable"))) == "down"
    assert box.count() == 1 and box.last_error == "unreachable"
    box.close()


def test_a_stalled_outbox_logs_once_with_reason_and_backlog(tmp_path, monkeypatch, capsys) -> None:
    _home(monkeypatch, tmp_path)
    ws.write_rpc_bridge("poison-d", port=1, secret="s", pid=os.getpid(), parent_pid=2147483000)
    state = {"up": False}

    def own(desk, body, *, timeout_s=35.0):
        if not state["up"]:
            raise OSError("socket closed")
        return {"ok": True}

    monkeypatch.setattr(ws, "own_bridge_call", own)
    _queue("poison-d", 2)
    link = serve("poison-d")
    try:
        link.drain()
        link.drain()
        err = capsys.readouterr().err
        assert err.count("tw hops not reaching the office") == 1
        assert "2 queued" in err and "socket closed" in err
        state["up"] = True
        link.drain()
        assert "tw hops reaching the office again" in capsys.readouterr().err
    finally:
        link.close()


def test_a_nonzero_exit_does_not_wait_on_a_backlog(tmp_path, monkeypatch) -> None:
    """Card 1577: with hops queued ahead, the errors post makes no office call at all."""
    _home(monkeypatch, tmp_path)
    ws.write_rpc_bridge("poison-e", port=1, secret="s", pid=os.getpid(), parent_pid=2147483000)
    calls: list[str] = []

    def own(desk, body, *, timeout_s=35.0):
        if threading.current_thread() is threading.main_thread():
            calls.append(body.get("watch_id"))  # the exit path, not the background sender
        return {"ok": False, "error": "ws rpc: sitting socket closed"}  # rows stay queued

    monkeypatch.setattr(ws, "own_bridge_call", own)
    _queue("poison-e", 50)
    link = serve("poison-e")
    try:
        calls.clear()
        assert link._post_for_errors({"watch_id": "tw-x", "kind": "exit", "exit_code": 1, "ts_ms": 9}) is None
        assert calls == []
        assert link._outbox.count() == 51
    finally:
        link.close()


def test_the_errors_post_waits_at_most_two_seconds(tmp_path, monkeypatch) -> None:
    """Card 1577: the bound is a literal 2 s here, so changing the constant is caught."""
    _home(monkeypatch, tmp_path)
    ws.write_rpc_bridge("poison-f", port=1, secret="s", pid=os.getpid(), parent_pid=2147483000)
    seen: list[float] = []

    def own(desk, body, *, timeout_s=35.0):
        if body.get("watch_id") == "tw-y":
            seen.append(timeout_s)
        return {"ok": True, "result": {"errors": {"kind": "exit", "count": 2}}}

    monkeypatch.setattr(ws, "own_bridge_call", own)
    link = serve("poison-f")
    try:
        link._post_for_errors({"watch_id": "tw-y", "kind": "exit", "exit_code": 1, "ts_ms": 9})
        assert seen == [2.0]
    finally:
        link.close()


BRIDGE_AND_TRANSIENT_REPLIES = [
    {"ok": False, "error": "ws rpc: sitting socket closed"},
    {"ok": False, "error": "ws rpc: no reply in 30s for tw.event (id x); it may have applied"},
    {"ok": False, "error": "ws rpc: superseded (4000): another connect took this seat"},
    {"ok": False, "error": "OperationalError"},
    {"ok": False, "error": "1213 (40001): Deadlock found when trying to get lock"},
    {"ok": False, "msg": "unreachable"},
    {"ok": False},
]


@pytest.mark.parametrize("reply", BRIDGE_AND_TRANSIENT_REPLIES)
def test_a_transport_or_transient_reply_never_moves_a_row_aside(tmp_path, monkeypatch, reply) -> None:
    """Validator's probe: a 3 s bridge blip moved 6 of 20 rows to hop_dead. Only the office's own
    tw.event refusal counts; every other reply leaves the row queued however often it comes."""
    _home(monkeypatch, tmp_path)
    box = Outbox(outbox_path("poison-g"))
    box.add({"watch_id": "tw-0", "kind": "start", "ts_ms": 1})
    for _ in range(REFUSALS_BEFORE_QUARANTINE * 3):
        send_pending(box, lambda body: reply)
    assert box.count() == 1
    assert box._db.execute("SELECT COUNT(*) FROM hop_dead").fetchone()[0] == 0
    box.close()


def test_a_blip_keeps_every_row_and_all_are_delivered(tmp_path, monkeypatch) -> None:
    """Validator's probe on this build: 20 rows, a bridge that answers 'socket closed' for a while, then ok."""
    _home(monkeypatch, tmp_path)
    ws.write_rpc_bridge("poison-h", port=1, secret="s", pid=os.getpid(), parent_pid=2147483000)
    state = {"up": False}
    sent: list[str] = []

    def own(desk, body, *, timeout_s=35.0):
        if not state["up"]:
            return {"ok": False, "error": "ws rpc: sitting socket closed"}
        sent.append(body["watch_id"])
        return {"ok": True, "result": {}}

    monkeypatch.setattr(ws, "own_bridge_call", own)
    _queue("poison-h", 20)
    link = serve("poison-h")
    try:
        for _ in range(10):
            link.drain()
        assert link._outbox.count() == 20
        state["up"] = True
        link.drain(limit=64)
        assert sorted(sent) == sorted("tw-%d" % i for i in range(20))
        assert link._outbox.count() == 0
        assert link._outbox._db.execute("SELECT COUNT(*) FROM hop_dead").fetchone()[0] == 0
    finally:
        link.close()


def test_rows_an_earlier_build_stranded_on_a_transport_error_come_back(tmp_path, monkeypatch) -> None:
    """0.8.23rc1 moved rows to hop_dead on 'socket closed'. The next start puts them back, and leaves a
    real office refusal in hop_dead."""
    _home(monkeypatch, tmp_path)
    box = Outbox(outbox_path("poison-i"))
    for i in range(3):
        box.add({"watch_id": "tw-%d" % i, "kind": "start", "ts_ms": i, "cmd": "git"})
    rows = box._db.execute("SELECT id FROM hop ORDER BY id").fetchall()
    for n, row in enumerate(rows):
        item = box.next_row(set())
        error = "ws rpc: sitting socket closed" if n < 2 else "tw.event: unknown kind"
        box.quarantine(item, error)
    box.add({"watch_id": "tw-live", "kind": "start", "ts_ms": 9})
    assert box.count() == 1
    box.close()
    again = Outbox(outbox_path("poison-i"))
    try:
        assert again.requeued == 2
        order = [r["watch_id"] for r in again._db.execute("SELECT watch_id FROM hop ORDER BY id")]
        assert sorted(order) == ["tw-0", "tw-1", "tw-live"] and order.index("tw-0") < order.index("tw-1")
        dead = [tuple(r) for r in again._db.execute("SELECT watch_id, error FROM hop_dead")]
        assert dead == [("tw-2", "tw.event: unknown kind")]
        back = again.next_row({"tw-live", "tw-1"})
        assert back["watch_id"] == "tw-0" and back["cmd"] == "git" and back["kind"] == "start"
    finally:
        again.close()
