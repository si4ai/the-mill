# -*- coding: utf-8 -*-
"""Card 1595: mill pair --redeem names a missing or unreachable connect socket apart from a
bad code, and mill status honors the paired session in MILL_SOCK/MILL_SESSION."""
from __future__ import annotations

import json
import os
import socket as socketlib
import subprocess
import sys
from pathlib import Path

import pytest

from agent_coord.client.seat import pair, sock
from tests.client.test_connect_share_1448 import _sit

pytestmark = pytest.mark.skipif(not sock.supported(), reason="Unix sockets only")

ROOT = Path(__file__).resolve().parents[2]


def _redeem_cli(code: str, env_extra: dict) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k not in (sock.ENV_SOCK, sock.ENV_SESSION)}
    env.update(env_extra)
    env["PYTHONPATH"] = str(ROOT)
    return subprocess.run(
        [sys.executable, "-m", "agent_coord", "pair", "--redeem", code],
        env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60,
    )


def _status_cli(env_extra: dict) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k not in (sock.ENV_SOCK, sock.ENV_SESSION)}
    env.update(env_extra)
    env["PYTHONPATH"] = str(ROOT)
    return subprocess.run(
        [sys.executable, "-m", "agent_coord", "status"],
        env=env, capture_output=True, text=True, timeout=60,
    )


def test_redeem_with_no_connect_socket_does_not_blame_the_code(tmp_path, monkeypatch):
    empty = tmp_path / "other-runtime"
    empty.mkdir()

    def body(ep):
        root = {"sock": ep["sock"], "secret": ep["secret"]}
        code = sock.call(root, {"op": "pair", "secret": ep["secret"], "label": "t"})["code"]
        run = _redeem_cli(code, {"XDG_RUNTIME_DIR": str(empty)})
        # The pass was not spent: redeeming it where the socket is still works.
        ok = _redeem_cli(code, {"XDG_RUNTIME_DIR": str(tmp_path)})
        return run, ok

    (run, ok), _ = _sit(tmp_path, monkeypatch, body)
    assert run.returncode == 1
    row = json.loads(run.stdout.strip().splitlines()[-1])
    assert row["ok"] is False
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(empty))
    assert row["error"] == pair.no_socket_error()
    assert "no local connect socket found" in row["error"]
    assert str(empty / "mill") in row["error"]  # names the searched directory
    assert "unknown, used or expired" not in row["error"]
    assert "XDG_RUNTIME_DIR" in row["next"]
    assert ok.returncode == 0, ok.stderr
    assert "export %s=" % sock.ENV_SESSION in ok.stdout


def test_redeem_with_an_unreachable_socket_says_so(tmp_path, monkeypatch):
    stale_dir = tmp_path / "stale"
    (stale_dir / "mill").mkdir(parents=True)
    os.chmod(stale_dir / "mill", 0o700)
    dead = stale_dir / "mill" / ("0" * 8 + "-hookdesk.sock")
    srv = socketlib.socket(socketlib.AF_UNIX, socketlib.SOCK_STREAM)
    srv.bind(str(dead))
    srv.close()  # a socket file nobody listens on

    def body(ep):
        root = {"sock": ep["sock"], "secret": ep["secret"]}
        code = sock.call(root, {"op": "pair", "secret": ep["secret"], "label": "t"})["code"]
        return _redeem_cli(code, {"XDG_RUNTIME_DIR": str(stale_dir)})

    run, _ = _sit(tmp_path, monkeypatch, body)
    assert run.returncode == 1
    row = json.loads(run.stdout.strip().splitlines()[-1])
    assert row["error"] == pair.ERR_UNREACHABLE


def test_redeem_with_a_bad_code_on_a_live_socket_still_says_unknown(tmp_path, monkeypatch):
    def body(ep):
        return _redeem_cli("hookdesk-0000000000000000", {"XDG_RUNTIME_DIR": str(tmp_path)})

    run, _ = _sit(tmp_path, monkeypatch, body)
    assert run.returncode == 1
    row = json.loads(run.stdout.strip().splitlines()[-1])
    assert row["error"] == sock.ERR_CODE


def test_status_in_a_paired_shell_reports_the_session(tmp_path, monkeypatch):
    def body(ep):
        root = {"sock": ep["sock"], "secret": ep["secret"]}
        code = sock.call(root, {"op": "pair", "secret": ep["secret"], "label": "t"})["code"]
        got = sock.call(root, {"op": "pair_redeem", "code": code})
        paired = _status_cli({sock.ENV_SOCK: ep["sock"], sock.ENV_SESSION: got["secret"]})
        bad = _status_cli({sock.ENV_SOCK: ep["sock"], sock.ENV_SESSION: "wrong-secret"})
        none = _status_cli({})
        return paired, bad, none, got["name"]

    (paired, bad, none, name), _ = _sit(tmp_path, monkeypatch, body)
    assert paired.returncode == 0, paired.stderr
    row = json.loads(paired.stdout.strip().splitlines()[-1])
    assert row == {"desk": "hookdesk", "watch_id": None, "session": name}
    assert bad.returncode == 1 and "no sitting mill connect" in bad.stderr
    # Auto-pair: a fresh shell with no MILL_SOCK rides the one sitting connect of this user.
    assert none.returncode == 0, none.stderr
    assert json.loads(none.stdout.strip().splitlines()[-1]) == {
        "desk": "hookdesk", "watch_id": None, "session": sock.ROOT}
