# -*- coding: utf-8 -*-
"""Cards 1605 and 1606: under tw, in a paired session (pair --redeem or connect DESK -- CMD),
mill connected works as it does outside tw, and mill status names the paired session
alongside the tw watch id."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from agent_coord.client.seat import session, sock
from agent_coord.client.tw.link import serve
from tests.client.test_connect_share_1448 import _sit

pytestmark = pytest.mark.skipif(not sock.supported(), reason="Unix sockets only")

ROOT = Path(__file__).resolve().parents[2]
_TW = "from agent_coord.client.tw.cli import main; raise SystemExit(main())"

# CMD of a second connect: probe the paired session plainly and under tw.
_PROBE = (
    "import json, subprocess, sys\n"
    "py = sys.executable\n"
    "def run(argv):\n"
    "    r = subprocess.run(argv, capture_output=True, text=True, timeout=60)\n"
    "    return {'code': r.returncode, 'out': r.stdout, 'err': r.stderr}\n"
    "res = {\n"
    "    'plain_status': run([py, '-m', 'agent_coord', 'status']),\n"
    "    'tw_status': run([py, '-c', %r, 'mill', 'status']),\n"
    "    'plain_connected': run([py, '-m', 'agent_coord', 'connected']),\n"
    "    'tw_connected': run([py, '-c', %r, 'mill', 'connected']),\n"
    "}\n"
    "print(json.dumps(res))\n"
) % (_TW, _TW)


@pytest.fixture(autouse=True)
def _restore_keep_sit():
    from agent_coord.server import hint_buf

    old = hint_buf.KEEP_SIT_FOR_RUN
    yield
    hint_buf.KEEP_SIT_FOR_RUN = old


def _env(extra: dict) -> dict:
    drop = (sock.ENV_SOCK, sock.ENV_SESSION, "MILL_TW_WATCH")
    env = {k: v for k, v in os.environ.items() if k not in drop}
    env.update(extra)
    env["PYTHONPATH"] = str(ROOT)
    return env


def _run(argv: list[str], extra: dict) -> dict:
    r = subprocess.run(argv, env=_env(extra), stdin=subprocess.DEVNULL,
                       capture_output=True, text=True, timeout=60)
    return {"code": r.returncode, "out": r.stdout, "err": r.stderr}


def _probe(extra: dict) -> dict:
    return {
        "plain_status": _run([sys.executable, "-m", "agent_coord", "status"], extra),
        "tw_status": _run([sys.executable, "-c", _TW, "mill", "status"], extra),
        "plain_connected": _run([sys.executable, "-m", "agent_coord", "connected"], extra),
        "tw_connected": _run([sys.executable, "-c", _TW, "mill", "connected"], extra),
    }


def _json_line(text: str) -> dict:
    rows = [x for x in text.splitlines() if x.strip().startswith("{")]
    assert rows, text
    return json.loads(rows[-1])


def _check(res: dict, name: str) -> None:
    # Control: outside tw the paired session answers both.
    plain_status = res["plain_status"]
    assert plain_status["code"] == 0, plain_status
    assert _json_line(plain_status["out"])["session"] == name
    assert res["plain_connected"]["code"] == 0, res["plain_connected"]

    # Card 1605: under tw, connected works as it does outside tw.
    tw_connected = res["tw_connected"]
    assert tw_connected["code"] == 0, tw_connected["out"] + tw_connected["err"]
    assert _json_line(tw_connected["out"])["ok"] is True

    # Card 1606: under tw, status keeps the watch id and adds the paired session.
    tw_status = res["tw_status"]
    assert tw_status["code"] == 0, tw_status
    row = _json_line(tw_status["out"])
    assert row["desk"] == "hookdesk"
    assert str(row["watch_id"]).startswith("tw-"), row
    assert row.get("session") == name, row


def test_redeem_session_under_tw_connected_and_status(tmp_path, monkeypatch):
    def body(ep):
        link = serve("hookdesk")  # the fake sit serves no tw link; a real connect does
        try:
            return inner(ep)
        finally:
            link.close()

    def inner(ep):
        root = {"sock": ep["sock"], "secret": ep["secret"]}
        code = sock.call(root, {"op": "pair", "secret": ep["secret"], "label": "t"})["code"]
        got = sock.call(root, {"op": "pair_redeem", "code": code})
        res = _probe({sock.ENV_SOCK: ep["sock"], sock.ENV_SESSION: got["secret"]})
        return res, got["name"]

    (res, name), _ = _sit(tmp_path, monkeypatch, body)
    assert name.startswith("s-"), name
    _check(res, name)


def test_connect_cmd_session_under_tw_connected_and_status(tmp_path, monkeypatch, capfd):
    def body(ep):
        link = serve("hookdesk")
        try:
            return session.hold("hookdesk", "tok", parent=os.getppid(), refuse=True,
                            parent_gone=lambda p: True,
                            run=[sys.executable, "-c", _PROBE])
        finally:
            link.close()

    monkeypatch.setenv("PYTHONPATH", str(ROOT))
    code, _ = _sit(tmp_path, monkeypatch, body)
    out, err = capfd.readouterr()
    assert code == 0, err
    assert '"paired": true' in err
    paired = [json.loads(x) for x in err.splitlines() if x.startswith("{") and '"paired"' in x][0]
    res = _json_line(out)
    _check(res, paired["session"])


def test_a_verb_tw_does_not_forward_is_refused_with_the_reason(tmp_path, monkeypatch):
    def body(ep):
        root = {"sock": ep["sock"], "secret": ep["secret"]}
        code = sock.call(root, {"op": "pair", "secret": ep["secret"], "label": "t"})["code"]
        got = sock.call(root, {"op": "pair_redeem", "code": code})
        extra = {sock.ENV_SOCK: ep["sock"], sock.ENV_SESSION: got["secret"]}
        return (_run([sys.executable, "-c", _TW, "mill", "member"], extra),
                _run([sys.executable, "-c", _TW, "mill", "connected", "--history"], extra))

    def wrapped(ep):
        link = serve("hookdesk")
        try:
            return body(ep)
        finally:
            link.close()

    (member, history), _ = _sit(tmp_path, monkeypatch, wrapped)
    assert member["code"] != 0, member
    row = _json_line(member["out"])
    assert row["refusal"].startswith("member is not allowed under tw; tw forwards: "), row
    assert "tw forwards: " in row["refusal"] and "session" in row["refusal"]
    # mill connected --history rides the same RPC word, so it works under tw too.
    assert history["code"] == 0, history
