# -*- coding: utf-8 -*-
"""Card 1515: connect printed ready and tw refused with no sitting connect.

The seat is released before the leaving connect closes its tw link, so the next connect can
hold the seat while its own link is still waiting to adopt the desk. CMD must not start then.
"""
from __future__ import annotations

import os
import threading
import time

import pytest

from agent_coord.client.tw import link as tw_link
from agent_coord.client.tw.link import Link, open_session, pointer_path, serve

pytestmark = pytest.mark.skipif(os.name == "nt", reason="unix socket transport")


def _home(monkeypatch, tmp_path):
    monkeypatch.setattr("agent_coord.config.mill_home", lambda: tmp_path)
    monkeypatch.setattr("agent_coord.client.offices.desk_local_file", lambda *a, **k: None)
    monkeypatch.setattr("agent_coord.client.http.mill_http_call", lambda body: {"ok": True})


def _register(session, key):
    return session.request({"type": "register", "key": key, "argv": ["true"]})


def _adopting(desk: str) -> tuple[Link, threading.Event]:
    """A second link whose adopt loop sees the old link until `go` is set."""
    go = threading.Event()
    link = Link(desk)
    link._transport.live = lambda: not go.is_set()
    link.start()
    return link, go


def test_the_gap_exists_after_the_old_connect_leaves(tmp_path, monkeypatch) -> None:
    _home(monkeypatch, tmp_path)
    old = serve("tw-gap")
    new, go = _adopting("tw-gap")
    try:
        old.close()
        # The old connect's link is gone and the new connect already holds the seat: a tw now refuses.
        with pytest.raises(OSError):
            open_session("tw-gap")
        assert new.wait_open(0.05) is False
        go.set()
        assert new.wait_open(5.0) is True
        session = open_session("tw-gap")
        try:
            assert _register(session, "tw:after-gap")["ok"] is True
        finally:
            session.close()
    finally:
        new.close()


def test_wait_open_gives_up_when_the_adopt_failed(tmp_path, monkeypatch) -> None:
    _home(monkeypatch, tmp_path)
    old = serve("tw-giveup")
    new, go = _adopting("tw-giveup")
    try:
        monkeypatch.setattr(new, "_open", lambda: (_ for _ in ()).throw(OSError("bind")))
        old.close()
        go.set()
        assert new.wait_open(5.0) is False
    finally:
        new.close()


def test_a_link_that_opened_at_once_and_a_desk_without_one_do_not_wait(tmp_path, monkeypatch) -> None:
    _home(monkeypatch, tmp_path)
    assert tw_link.wait_open("tw-none", 0.0) is True
    link = serve("tw-now")
    try:
        started = time.monotonic()
        assert tw_link.wait_open("tw-now", 5.0) is True
        assert time.monotonic() - started < 1.0
        assert pointer_path("tw-now").is_file()
    finally:
        link.close()
    assert tw_link.wait_open("tw-now", 0.0) is True


def test_connect_starts_cmd_only_after_its_link_serves(monkeypatch) -> None:
    from agent_coord.client import ws
    from agent_coord.client.seat import session

    order: list[str] = []
    monkeypatch.setattr(
        ws, "read_rpc_bridge", lambda desk: {"pid": os.getpid(), "sock": "/s", "secret": "x"}
    )
    monkeypatch.setattr(tw_link, "wait_open", lambda desk, timeout: order.append("link") or True)

    class _Popen:
        def __init__(self, argv, env=None):
            order.append("cmd")

    monkeypatch.setattr("subprocess.Popen", _Popen)
    running = session.Running("builder", threading.Event(), {}, None)
    assert session._start_run(running, ["tw", "true"]) is not None
    assert order == ["link", "cmd"]


def test_connect_still_starts_cmd_and_says_so_when_the_link_never_serves(monkeypatch, capsys) -> None:
    from agent_coord.client import ws
    from agent_coord.client.seat import session

    monkeypatch.setattr(
        ws, "read_rpc_bridge", lambda desk: {"pid": os.getpid(), "sock": "/s", "secret": "x"}
    )
    monkeypatch.setattr(tw_link, "wait_open", lambda desk, timeout: False)
    started: list[list[str]] = []

    class _Popen:
        def __init__(self, argv, env=None):
            started.append(list(argv))

    monkeypatch.setattr("subprocess.Popen", _Popen)
    running = session.Running("builder", threading.Event(), {}, None)
    assert session._start_run(running, ["tw", "true"]) is not None
    assert started == [["tw", "true"]]
    assert "the tw link is not serving yet" in capsys.readouterr().err
