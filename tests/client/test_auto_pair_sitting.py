# -*- coding: utf-8 -*-
"""Auto-pair: a fresh shell with no MILL_SOCK (a background subagent shell) rides the one
sitting mill connect of the same OS user on this box, or the one its --desk names."""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from agent_coord.client.seat import sock
from tests.client.test_connect_share_1448 import _sit

pytestmark = pytest.mark.skipif(not sock.supported(), reason="Unix sockets only")

ROOT = Path(__file__).resolve().parents[2]
PY = shlex.quote(sys.executable)


def _clean_env(**extra):
    env = {k: v for k, v in os.environ.items() if k not in (sock.ENV_SOCK, sock.ENV_SESSION, "MILL_TW_CARD")}
    env["PYTHONPATH"] = str(ROOT)
    env.update(extra)
    return env


def _cli(args, env):
    return subprocess.run([sys.executable, "-m", "agent_coord", *args], env=env,
                          capture_output=True, text=True, timeout=60)


def _tw(args, env):
    return subprocess.run([sys.executable, "-m", "agent_coord.client.tw.cli", *args], env=env,
                          capture_output=True, text=True, timeout=60)


def test_fresh_shell_mill_and_tw_ride_the_one_sitting_connect(tmp_path, monkeypatch):
    def body(ep):
        from agent_coord.client.tw.link import serve

        link = serve("hookdesk")
        try:
            env = _clean_env()
            mill = _cli(["inbox"], env)
            tw = _tw(["--card", "7", "true"], env)
            listed = sock.call({"sock": ep["sock"]}, {"op": "pair_list", "secret": ep["secret"]})["sessions"]
            return mill, tw, listed
        finally:
            link.close()

    (mill, tw, listed), _ = _sit(tmp_path, monkeypatch, body)
    assert mill.returncode == 0, mill.stdout + mill.stderr
    assert json.loads(mill.stdout.strip().splitlines()[-1])["ok"] is True
    assert tw.returncode == 0, tw.stderr
    records = [json.loads(l[len("tw-record "):]) for l in tw.stderr.splitlines() if l.startswith("tw-record ")]
    assert records and records[-1]["desk"] == "hookdesk" and records[-1]["card"] == 7, tw.stderr
    assert listed == []  # rides the connect's own session; opens no paired session


def test_no_sitting_connect_keeps_the_existing_hint(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_COORD_MILL_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    env = _clean_env(AGENT_COORD_MILL_HOME=str(tmp_path / "home"), XDG_RUNTIME_DIR=str(tmp_path))
    mill = _cli(["inbox"], env)
    tw = _tw(["--card", "7", "true"], env)
    assert mill.returncode == 1
    assert "No mill connect serves this shell" in mill.stdout
    assert tw.returncode == 1
    assert "no sitting mill connect" in tw.stderr


def _bridge(folder: Path, desk: str, sock_path: str, mode: int = 0o600) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / ("%s.ws.rpc" % desk)
    path.write_text(json.dumps({"desk": desk, "host": "127.0.0.1", "port": 0, "sock": sock_path,
                                "secret": "s-" + desk, "pid": os.getpid(), "parent_pid": 1}) + "\n")
    os.chmod(path, mode)
    return path


def _listener(path: Path, mode: int = 0o600):
    import socket

    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(str(path))
    os.chmod(path, mode)
    return srv


def test_discovery_rules(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("AGENT_COORD_MILL_HOME", str(home))
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    from agent_coord.client import ws as ws_cli

    files = ws_cli._rpc_bridge_files
    folder = tmp_path / "bridges"
    monkeypatch.setattr(ws_cli, "_rpc_bridge_files", lambda: sorted(folder.glob("*.ws.rpc")) if folder.is_dir() else [])
    monkeypatch.setattr(sys, "argv", ["mill", "inbox"])
    assert sock.sitting_same_user() is None  # none

    a_sock = tmp_path / "a.sock"
    b_sock = tmp_path / "b.sock"
    a = _listener(a_sock)
    b = _listener(b_sock)
    try:
        fa = _bridge(folder, "alpha", str(a_sock))
        assert sock.sitting_same_user()["desk"] == "alpha"  # exactly one

        os.chmod(fa, 0o644)  # bridge readable by others: not trusted
        assert sock.sitting_same_user() is None
        os.chmod(fa, 0o600)
        os.chmod(a_sock, 0o666)  # socket open to others: not trusted
        assert sock.sitting_same_user() is None
        os.chmod(a_sock, 0o600)

        real_uid = os.getuid()
        monkeypatch.setattr(os, "getuid", lambda: real_uid + 1)  # another user's files
        try:
            assert sock.sitting_same_user() is None
        finally:
            monkeypatch.setattr(os, "getuid", lambda: real_uid)

        _bridge(folder, "beta", str(b_sock))
        assert sock.sitting_same_user() is None  # two, no --desk: ambiguous
        monkeypatch.setattr(sys, "argv", ["mill", "inbox", "--desk", "beta"])
        assert sock.sitting_same_user()["desk"] == "beta"
        monkeypatch.setattr(sys, "argv", ["mill", "inbox", "--desk=alpha"])
        assert sock.sitting_same_user()["desk"] == "alpha"
        monkeypatch.setattr(sys, "argv", ["mill", "inbox", "--desk", "gamma"])
        assert sock.sitting_same_user() is None  # --desk names no sitting connect
        monkeypatch.setattr(sys, "argv", ["mill", "inbox"])

        os.unlink(b_sock)  # stale bridge whose socket is gone
        assert sock.sitting_same_user()["desk"] == "alpha"
    finally:
        a.close()
        b.close()
    assert files is not None


def test_forget_env_turns_auto_pair_off(monkeypatch):
    monkeypatch.delenv(sock.ENV_SOCK, raising=False)
    monkeypatch.delenv(sock.ENV_SESSION, raising=False)
    calls = []
    monkeypatch.setattr(sock, "sitting_same_user", lambda: calls.append(1) or None)
    monkeypatch.setattr(sock, "_AUTO_DONE", False)
    monkeypatch.setattr(sock, "_AUTO_OFF", False)
    sock.forget_env()
    assert sock.env_endpoint() is None
    assert calls == []
