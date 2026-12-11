"""Card 1508: a sitting connect drains its tw hop outbox whoever launched it.

The link's sender asked look() whether a bridge was visible. look() finds the bridge by the pid of the
shell that launched connect, so once that shell exited (connect reparented) or when several connects
shared one launcher it saw none, and every hop stayed in route.tw.hops.sqlite while connect was alive.
"""
from __future__ import annotations

import os

import pytest

from agent_coord.client import ws
from agent_coord.client.tw.link import serve
from agent_coord.client.tw.outbox import Outbox, outbox_path

pytestmark = pytest.mark.skipif(os.name == "nt", reason="launcher pids are a posix shape here")


def _home(monkeypatch, tmp_path):
    for name in ("MILL_SOCK", "MILL_SESSION", "MILL_TW_WATCH"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("agent_coord.config.mill_home", lambda: tmp_path)
    monkeypatch.setattr("agent_coord.client.offices.desk_local_file", lambda *a, **k: None)
    monkeypatch.setattr("agent_coord.client.offices.current_host_key", lambda: "")


def _bridge(desk: str, *, pid: int, parent_pid: int) -> None:
    ws.write_rpc_bridge(desk, port=1, secret="s", pid=pid, parent_pid=parent_pid)


def _drained(monkeypatch, tmp_path, desk: str) -> list[dict]:
    sent: list[dict] = []
    monkeypatch.setattr(
        "agent_coord.client.http.mill_http_call",
        lambda body: sent.append(dict(body)) or {"ok": True, "result": {"ok": True}},
    )
    # Card 1575: a connect posts over its own bridge, not by its launcher's pid.
    monkeypatch.setattr(
        ws,
        "own_bridge_call",
        lambda desk, body, timeout_s=35.0: sent.append(dict(body)) or {"ok": True, "result": {"ok": True}},
    )
    # connect has opened the link and is sitting: the before-sit flag stays set for the whole sit.
    monkeypatch.setattr("agent_coord.client.http.link_before_sit", lambda: True)
    box = Outbox(outbox_path(desk))
    box.add({"watch_id": "tw-stuck", "kind": "start", "ts_ms": 5, "cmd": "git"})
    box.add({"watch_id": "tw-stuck", "kind": "exit", "ts_ms": 9, "exit_code": 0})
    box.close()
    link = serve(desk)
    try:
        assert link.drain() in ("ok", "empty")
        return [b for b in sent if b.get("verb") == "tw.event"]
    finally:
        link.close()


def test_a_connect_reparented_from_its_launcher_still_sends(tmp_path, monkeypatch) -> None:
    """The launching shell is gone: the bridge records a parent pid that is not this process's parent."""
    _home(monkeypatch, tmp_path)
    _bridge("stall-a", pid=os.getpid(), parent_pid=2147483000)
    assert ws.bridge_for_parent() is None  # what look() sees: no bridge, so the old sender waited
    sent = _drained(monkeypatch, tmp_path, "stall-a")
    assert [(b["watch_id"], b["kind"]) for b in sent] == [("tw-stuck", "start"), ("tw-stuck", "exit")]


def test_connects_that_share_a_launcher_each_send(tmp_path, monkeypatch) -> None:
    """Three connects under one launcher: bridge_for_parent needs exactly one match and finds three."""
    _home(monkeypatch, tmp_path)
    launcher = os.getppid()
    _bridge("stall-b", pid=os.getpid(), parent_pid=launcher)
    _bridge("other-1", pid=os.getppid(), parent_pid=launcher)
    _bridge("other-2", pid=os.getppid(), parent_pid=launcher)
    assert ws.bridge_for_parent() is None
    sent = _drained(monkeypatch, tmp_path, "stall-b")
    assert [b["kind"] for b in sent] == ["start", "exit"]


def test_before_this_connect_publishes_its_bridge_hops_still_wait(tmp_path, monkeypatch) -> None:
    """The gap the flag guards: link open, no bridge of this process yet. Another process's bridge gives no leave."""
    _home(monkeypatch, tmp_path)
    _bridge("someone-else", pid=os.getppid(), parent_pid=2147483000)
    monkeypatch.setattr("agent_coord.client.http.mill_http_call", lambda body: pytest.fail("sent before sit"))
    monkeypatch.setattr("agent_coord.client.http.link_before_sit", lambda: True)
    box = Outbox(outbox_path("stall-c"))
    box.add({"watch_id": "tw-w", "kind": "start", "ts_ms": 5})
    box.close()
    link = serve("stall-c")
    try:
        assert link.drain() == "wait"
    finally:
        link.close()
