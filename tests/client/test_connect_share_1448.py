# -*- coding: utf-8 -*-
"""Card 1448: children of a connect share it through MILL_SOCK/MILL_SESSION; another
shell joins with a single-use pass; the parent can end any session it issued."""
from __future__ import annotations

import asyncio
import json
import os
import stat
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from agent_coord.client.seat import sock

pytestmark = pytest.mark.skipif(not sock.supported(), reason="Unix sockets only")


def test_a_pass_is_spent_by_its_first_redeem():
    keys = sock.Keys()
    code = keys.issue("run-1", "builder", label="pytest")["code"]
    got = keys.redeem(code)
    assert got["name"] == "run-1" and keys.who(got["secret"]) == "run-1"
    with pytest.raises(ValueError, match="used or expired"):
        keys.redeem(code)


def test_a_pass_expires_after_five_minutes_unused():
    keys = sock.Keys()
    code = keys.issue("late", "builder", now=1000.0)["code"]
    with pytest.raises(ValueError, match="used or expired"):
        keys.redeem(code, now=1000.0 + sock.PAIR_TTL_S + 1)


def test_the_parent_ends_a_session_by_name_or_tw_id():
    keys = sock.Keys()
    got = keys.redeem(keys.issue("sess-1", "builder", tw="run-77")["code"])
    assert keys.resolve("run-77") == "sess-1"
    assert keys.revoke(keys.resolve("run-77"))
    assert keys.who(got["secret"]) is None
    assert keys.ended(got["secret"]) == sock.ERR_ENDED_BY_PARENT
    assert keys.who(keys.root) == sock.ROOT


def test_only_the_root_session_may_pair_list_or_end():
    keys = sock.Keys()
    child = keys.redeem(keys.issue("peer", "builder")["code"])["secret"]
    for op in ("pair", "pair_list", "pair_end"):
        reply = sock.handle_op(keys, "builder", {"op": op, "secret": child, "name": "x", "label": "x"})
        assert reply == {"ok": False, "error": sock.ERR_ROOT_ONLY}
    assert sock.handle_op(keys, "builder", {"op": "status", "secret": child})["as"] == "peer"
    assert sock.handle_op(keys, "builder", {"op": "status", "secret": "wrong"})["ok"] is False


def test_the_socket_is_private_to_this_user(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    folder = sock.runtime_dir()
    path = folder / sock.socket_name("builder")
    srv = sock.bind(path)
    try:
        assert stat.S_IMODE(os.lstat(folder).st_mode) == 0o700
        assert stat.S_IMODE(os.lstat(path).st_mode) == 0o600
    finally:
        srv.close()


def _sit(tmp_path, monkeypatch, body):
    """Run a real sitting bridge (fake /ws that answers every call), then body(ep, env)."""
    from agent_coord.client import ws as ws_cli
    from agent_coord.server.hint_buf import HintBuf

    monkeypatch.setenv("AGENT_COORD_MILL_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))

    class FakeWS:
        def __init__(self) -> None:
            self.sent: list[dict] = []
            self._q = None

        async def send(self, text: str) -> None:
            msg = json.loads(text)
            self.sent.append(msg)
            if "id" in msg:
                self._q.put_nowait(json.dumps({"id": msg["id"], "ok": True, "result": {"verb": msg.get("verb")}}))

        async def recv(self) -> str:
            return await self._q.get()

    stop = threading.Event()
    fake = FakeWS()
    out: dict = {}

    async def go() -> None:
        fake._q = asyncio.Queue()
        sit = asyncio.create_task(ws_cli._sit_session(fake, "hookdesk", stop, HintBuf("hookdesk", maxsize=8)))
        ep = None
        for _ in range(200):
            ep = ws_cli.read_rpc_bridge("hookdesk")
            if ep:
                break
            await asyncio.sleep(0.02)
        assert ep and ep.get("sock"), ep
        out["result"] = await asyncio.get_running_loop().run_in_executor(None, body, ep)
        stop.set()
        sit.cancel()
        try:
            await sit
        except asyncio.CancelledError:
            pass

    asyncio.run(go())
    return out["result"], fake.sent


_CHILD = (
    "import json; from agent_coord.client import ws;"
    "print(json.dumps(ws.mill_ws_call({'verb': 'inbox', 'args': {}}, token='', desk='')))"
)


def test_a_grandchild_reaches_the_connect_with_no_flag(tmp_path, monkeypatch):
    def body(ep):
        env = dict(os.environ, MILL_SOCK=ep["sock"], MILL_SESSION=ep["secret"])
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[2])
        # bash -c then python: the caller is two levels under the shell that holds the env.
        run = subprocess.run(
            ["bash", "-c", '"$0" -c "$1"', sys.executable, _CHILD],
            env=env, capture_output=True, text=True, timeout=60,
        )
        return run

    run, sent = _sit(tmp_path, monkeypatch, body)
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout.strip().splitlines()[-1])["ok"] is True
    assert [m.get("verb") for m in sent if "id" in m] == ["inbox"]


def test_a_wrong_secret_is_refused_and_does_not_delete_the_bridge(tmp_path, monkeypatch):
    def body(ep):
        bad = dict(ep, secret="wrong-secret")
        reply = sock.call(bad, {"id": "r1", "verb": "inbox", "args": {}, "secret": bad["secret"]})
        return reply, Path(ep["sock"]).exists()

    (reply, remains), sent = _sit(tmp_path, monkeypatch, body)
    assert reply["ok"] is False and reply["error"] == sock.ERR_AUTH
    assert remains
    assert not [m for m in sent if "id" in m]


def test_a_paired_shell_is_stamped_and_ended_by_the_parent(tmp_path, monkeypatch):
    def body(ep):
        root = {"sock": ep["sock"], "secret": ep["secret"]}
        code = sock.call(root, {"op": "pair", "secret": ep["secret"], "label": "docs", "tw": "run-9"})["code"]
        got = sock.call(root, {"op": "pair_redeem", "code": code})
        again = sock.call(root, {"op": "pair_redeem", "code": code})
        peer = {"sock": ep["sock"], "secret": got["secret"]}
        first = sock.call(peer, {"id": "k1", "verb": "inbox", "args": {}, "secret": got["secret"]})
        ended = sock.call(root, {"op": "pair_end", "secret": ep["secret"], "name": "run-9"})
        after = sock.call(peer, {"id": "k2", "verb": "inbox", "args": {}, "secret": got["secret"]})
        return again, first, ended, after

    (again, first, ended, after), sent = _sit(tmp_path, monkeypatch, body)
    assert again["ok"] is False and again["error"] == sock.ERR_CODE
    assert first["ok"] is True
    assert ended["found"] is True
    assert after["ok"] is False and after["error"] == sock.ERR_ENDED_BY_PARENT
    calls = [m for m in sent if "id" in m]
    assert len(calls) == 1
    assert calls[0]["session"]["name"] == session_name(calls[0]) and calls[0]["session"]["tw"] == "run-9"
    assert calls[0]["args"]["watch_id"] == "run-9"
    notes = [m.get("session_note") for m in sent if "session_note" in m]
    assert notes == ["open", "end"]


def session_name(call: dict) -> str:
    return str(call["session"]["name"])


def test_two_mill_homes_never_share_a_socket_path(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_COORD_MILL_HOME", str(tmp_path / "a"))
    a = sock.socket_name("builder", "office-a")
    monkeypatch.setenv("AGENT_COORD_MILL_HOME", str(tmp_path / "b"))
    b = sock.socket_name("builder", "office-a")
    assert a != b and a.endswith("-builder.sock") and b.endswith("-builder.sock")


def test_redeem_refuses_a_terminal_and_does_not_spend_the_pass(tmp_path, monkeypatch, capfd):
    """A terminal would show MILL_SESSION; redeem must refuse before spending the pass."""
    from types import SimpleNamespace

    from agent_coord.client.seat import pair

    def body(ep):
        root = {"sock": ep["sock"], "secret": ep["secret"]}
        code = sock.call(root, {"op": "pair", "secret": ep["secret"], "label": "docs"})["code"]
        monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
        rc = pair.run_pair(SimpleNamespace(pair_redeem=code, pair_list=False, pair_end="", label="", tw=""))
        out = capfd.readouterr()
        again = sock.call(root, {"op": "pair_redeem", "code": code})
        return rc, out.out, out.err, again, code

    (rc, out, err, again, code), _ = _sit(tmp_path, monkeypatch, body)
    assert rc == 1
    text = out + err
    assert "export %s=" % sock.ENV_SOCK not in text
    assert "export %s=" % sock.ENV_SESSION not in text
    assert again.get("ok") is True and again.get("secret")
    assert again["secret"] not in text


def test_redeem_eval_exports_a_session_the_child_inherits(tmp_path, monkeypatch):
    """eval \"$(mill pair --redeem CODE)\" sets MILL_SESSION when stdout is not a terminal."""
    def body(ep):
        root = {"sock": ep["sock"], "secret": ep["secret"]}
        code = sock.call(root, {"op": "pair", "secret": ep["secret"], "label": "docs"})["code"]
        env = {k: v for k, v in os.environ.items() if k not in (sock.ENV_SOCK, sock.ENV_SESSION)}
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[2])
        script = (
            "import sys\n"
            "from types import SimpleNamespace\n"
            "from agent_coord.client.seat import pair\n"
            "sys.exit(pair.run_pair(SimpleNamespace("
            "pair_redeem=sys.argv[1], pair_list=False, pair_end='', label='', tw='')))\n"
        )
        run = subprocess.run(
            [
                "bash", "-c",
                'eval "$("$1" -c "$2" "$3")" && "$1" -c "$4"',
                "bash", sys.executable, script, code,
                "import json, os; from agent_coord.client.seat import sock; "
                "ep={'sock': os.environ['MILL_SOCK'], 'secret': os.environ['MILL_SESSION']}; "
                "print(json.dumps(sock.call(ep, {'id': 'k1', 'verb': 'inbox', 'args': {}, 'secret': ep['secret']})))",
            ],
            env=env, capture_output=True, text=True, timeout=60,
        )
        return run

    run, sent = _sit(tmp_path, monkeypatch, body)
    assert run.returncode == 0, run.stderr
    assert sock.ENV_SESSION not in run.stderr
    assert json.loads(run.stdout.strip().splitlines()[-1])["ok"] is True
    assert [m.get("verb") for m in sent if "id" in m] == ["inbox"]
