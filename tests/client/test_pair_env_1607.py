# -*- coding: utf-8 -*-
"""Card 1607: eval of `mill pair --env LABEL --card N` gives a same-user shell on this box its
paired session and tw card in one line, with no hand-passed code."""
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
MILL = PY + " -m agent_coord"

_STATUS = (
    "import json, os; from agent_coord.client.seat import sock; "
    "ep={'sock': os.environ['MILL_SOCK']}; "
    "print(json.dumps(sock.call(ep, {'op': 'status', 'secret': os.environ['MILL_SESSION']})))"
)


def _clean_env():
    env = {k: v for k, v in os.environ.items() if k not in (sock.ENV_SOCK, sock.ENV_SESSION, "MILL_TW_CARD")}
    env["PYTHONPATH"] = str(ROOT)
    return env


def _bash(script, env):
    return subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True, timeout=120)


def _pair_env(args, env):
    return subprocess.run(
        [sys.executable, "-m", "agent_coord", "pair", "--env", *args],
        env=env, capture_output=True, text=True, timeout=60,
    )


def test_env_exports_a_paired_session_and_the_tw_card(tmp_path, monkeypatch):
    def body(ep):
        root = {"sock": ep["sock"], "secret": ep["secret"]}
        script = "\n".join([
            "eval \"$(%s pair --env helper --card 1607)\" || exit 9" % MILL,
            "%s -c %s" % (PY, shlex.quote(_STATUS)),
            "%s -c %s" % (PY, shlex.quote("import os; print(os.environ.get('MILL_TW_CARD'))")),
        ])
        run = _bash(script, _clean_env())
        listed = sock.call(root, {"op": "pair_list", "secret": ep["secret"]})["sessions"]
        return run, listed, ep["secret"]

    (run, listed, root_secret), _ = _sit(tmp_path, monkeypatch, body)
    assert run.returncode == 0, run.stderr
    lines = run.stdout.strip().splitlines()
    status = json.loads(lines[-2])
    assert status["ok"] is True and status["desk"] == "hookdesk"
    assert status["as"] not in (None, "", sock.ROOT)  # its own paired session
    assert lines[-1] == "1607"
    assert root_secret not in run.stdout + run.stderr  # the holder's secret is never printed
    assert any(s.get("label") == "helper" for s in listed), listed


def test_env_tw_run_carries_the_exported_card(tmp_path, monkeypatch):
    def body(ep):
        from agent_coord.client.tw.link import serve

        link = serve("hookdesk")  # the fake sit has no tw link; a real connect serves one
        try:
            return inner()
        finally:
            link.close()

    def inner():
        script = "\n".join([
            "eval \"$(%s pair --env tw-helper --card 1607)\" || exit 9" % MILL,
            "%s -m agent_coord.client.tw.cli true" % PY,
        ])
        return _bash(script, _clean_env())

    run, _ = _sit(tmp_path, monkeypatch, body)
    records = [json.loads(l[len("tw-record "):]) for l in run.stderr.splitlines() if l.startswith("tw-record ")]
    assert run.returncode == 0, run.stderr
    assert records and records[-1]["card"] == 1607, run.stderr
    assert records[-1]["desk"] == "hookdesk"


def test_env_refuses_a_terminal_and_opens_no_session(tmp_path, monkeypatch, capfd):
    from types import SimpleNamespace

    from agent_coord.client.seat import pair

    def body(ep):
        root = {"sock": ep["sock"], "secret": ep["secret"]}
        monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
        for k in (sock.ENV_SOCK, sock.ENV_SESSION):
            monkeypatch.delenv(k, raising=False)
        rc = pair.run_pair(SimpleNamespace(pair_env=True, pair_card="1607", pair_desk="",
                                           pair_redeem="", pair_list=False, pair_end="", label="x", tw=""))
        out = capfd.readouterr()
        listed = sock.call(root, {"op": "pair_list", "secret": ep["secret"]})["sessions"]
        return rc, out.out + out.err, listed

    (rc, text, listed), _ = _sit(tmp_path, monkeypatch, body)
    assert rc == 1
    assert "terminal" in text
    assert "export MILL_" not in text
    assert listed == []


def test_env_with_no_sitting_connect_is_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_COORD_MILL_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    run = _pair_env(["nobody"], _clean_env())
    assert run.returncode == 1
    assert "no sitting mill connect" in run.stdout
    assert "export " not in run.stdout


def test_env_bad_card_is_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_COORD_MILL_HOME", str(tmp_path / "home"))
    run = _pair_env(["x", "--card", "abc"], _clean_env())
    assert run.returncode == 1
    assert "positive integer" in run.stdout
