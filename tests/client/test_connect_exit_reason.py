"""A connect that exits before its session names why, in tw and in desk commands."""
from __future__ import annotations

import json
import sys
import threading

from agent_coord.client import ws
from agent_coord.client.fail_out import emit_failure
from agent_coord.client.session_errors import CONNECT_NO_WEBSOCKETS, connect_exited
from agent_coord.helpers.errors import CoordError


def test_a_connect_exit_is_its_own_code_and_carries_the_reason(capsys):
    assert emit_failure(CoordError(connect_exited("unknown office nope"))) == 1
    obj = json.loads(capsys.readouterr().out)
    assert obj["code"] == "connect_exited" and obj["class"] == "transport"
    assert obj["refusal"] == "connect exited: unknown office nope"
    assert "office refused" not in obj["next"]


def test_missing_websockets_fails_the_connect_and_leaves_the_reason(monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "websockets", None)  # import raises ImportError
    stop = threading.Event()
    outcome: dict = {}
    ws.run_ws_loop("builder", "", stop, None, outcome)
    assert stop.is_set()
    assert outcome == {"exit": 1, "error": CONNECT_NO_WEBSOCKETS}
    line = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert line["ok"] is False and line["error"] == CONNECT_NO_WEBSOCKETS
    assert ws.fail_for_parent() == CONNECT_NO_WEBSOCKETS


def test_an_unknown_office_connect_leaves_the_reason_for_its_shell(capsys):
    from agent_coord.__main__ import main

    assert main(["--office", "nope", "connect", "builder"]) == 1
    assert "unknown office nope" in capsys.readouterr().err
    assert ws.fail_for_parent() == "connect exited: unknown office nope"


def test_tw_names_the_connect_exit_not_the_shell_shape(monkeypatch, capsys):
    from agent_coord.client.tw import cli

    ws.write_connect_fail("builder", CONNECT_NO_WEBSOCKETS)
    monkeypatch.setattr(ws, "SITTING_FIRST_WAIT_S", 0.0)
    monkeypatch.setattr(ws, "SITTING_BRIDGE_RETRY_WAIT_S", 0.0)
    monkeypatch.setattr("agent_coord.client.tw.run_ipc.lookup_parent", lambda *a, **k: None)
    assert cli.main(["true"]) == 1
    err = capsys.readouterr().err
    assert CONNECT_NO_WEBSOCKETS in err
    assert "same parent process" not in err
