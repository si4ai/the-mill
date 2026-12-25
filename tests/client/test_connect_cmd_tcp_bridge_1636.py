# -*- coding: utf-8 -*-
"""Card 1636: on Windows the connect bridge is 127.0.0.1 TCP and records no sock path.

`mill connect DESK -- CMD` waited for a sock path, so on Windows it never started CMD
(the 0.9.4rc2 and rc3 pytest_windows runs: the connect printed ready and sync, and tw
never printed its start line). CMD and its children also need the inherited session:
MILL_SOCK names the TCP bridge as tcp:HOST:PORT.
"""
from __future__ import annotations

import os
import threading

import pytest

from agent_coord.client import ws
from agent_coord.client.seat import session, sock
from agent_coord.client.tw import link as tw_link


def _tcp_bridge() -> dict:
    return {"pid": os.getpid(), "sock": "", "host": "127.0.0.1", "port": 45678, "secret": "s3cret"}


def test_connect_starts_cmd_on_a_tcp_bridge_and_names_it_in_mill_sock(monkeypatch) -> None:
    monkeypatch.setattr(ws, "read_rpc_bridge", lambda desk: _tcp_bridge())
    monkeypatch.setattr(tw_link, "wait_open", lambda desk, timeout: True)
    seen: list[dict] = []

    class _Popen:
        def __init__(self, argv, env=None, **kw):
            seen.append(dict(env or {}))

    monkeypatch.setattr("subprocess.Popen", _Popen)
    running = session.Running("builder", threading.Event(), {}, None)
    assert session._start_run(running, ["tw", "true"]) is not None
    assert len(seen) == 1
    assert seen[0][sock.ENV_SOCK] == "tcp:127.0.0.1:45678"
    assert seen[0][sock.ENV_SESSION] == "s3cret"


def test_connect_still_passes_the_unix_socket_path(monkeypatch) -> None:
    monkeypatch.setattr(
        ws, "read_rpc_bridge", lambda desk: {"pid": os.getpid(), "sock": "/run/mill/x.sock", "port": 0, "secret": "u"}
    )
    monkeypatch.setattr(tw_link, "wait_open", lambda desk, timeout: True)
    seen: list[dict] = []

    class _Popen:
        def __init__(self, argv, env=None, **kw):
            seen.append(dict(env or {}))

    monkeypatch.setattr("subprocess.Popen", _Popen)
    running = session.Running("builder", threading.Event(), {}, None)
    assert session._start_run(running, ["tw", "true"]) is not None
    assert seen[0][sock.ENV_SOCK] == "/run/mill/x.sock"


def test_connect_does_not_start_cmd_without_a_bridge_address(monkeypatch, capsys) -> None:
    monkeypatch.setattr(session, "_READY_WAIT_S", 0.1)
    monkeypatch.setattr(
        ws, "read_rpc_bridge", lambda desk: {"pid": os.getpid(), "sock": "", "port": 0, "secret": "u"}
    )
    monkeypatch.setattr("subprocess.Popen", lambda *a, **k: pytest.fail("CMD started"))
    running = session.Running("builder", threading.Event(), {}, None)
    assert session._start_run(running, ["tw", "true"]) is None
    assert "CMD not started" in capsys.readouterr().out


def test_inherited_tcp_session_is_read_where_unix_sockets_are_not_used(monkeypatch) -> None:
    monkeypatch.setattr(sock, "supported", lambda: False)
    monkeypatch.setattr(sock, "_AUTO_DONE", True)
    sock._ENV_CACHE.clear()
    asked: list[dict] = []

    def _call(ep, req, timeout=0):
        asked.append(dict(ep))
        return {"ok": True, "desk": "twlive", "as": "root", "link": "C:/millhome/twlive.tw", "pid": 42}

    monkeypatch.setattr(sock, "call", _call)
    monkeypatch.setenv(sock.ENV_SOCK, "tcp:127.0.0.1:45678")
    monkeypatch.setenv(sock.ENV_SESSION, "s3cret")
    ep = sock.env_endpoint()
    assert ep is not None and not ep.get("ended")
    assert ep["desk"] == "twlive" and ep["link"] == "C:/millhome/twlive.tw" and ep["pid"] == 42
    assert ep["host"] == "127.0.0.1" and ep["port"] == 45678 and not ep.get("sock")
    assert asked == [{"host": "127.0.0.1", "port": 45678}]
    sock._ENV_CACHE.clear()


def test_a_unix_socket_session_is_still_ignored_without_unix_sockets(monkeypatch) -> None:
    monkeypatch.setattr(sock, "supported", lambda: False)
    monkeypatch.setattr(sock, "_AUTO_DONE", True)
    monkeypatch.setenv(sock.ENV_SOCK, "/run/mill/x.sock")
    monkeypatch.setenv(sock.ENV_SESSION, "u")
    assert sock.env_endpoint() is None


@pytest.mark.parametrize("value", ["tcp:", "tcp:127.0.0.1", "tcp:127.0.0.1:0", "tcp:127.0.0.1:99999", "tcp:h:x"])
def test_bad_tcp_session_values_are_not_tcp(value) -> None:
    assert sock._tcp_env_target(value) is None
