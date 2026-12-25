"""Card 1284: a failed wake poke ends a plain connect (sit-exit), not seated."""
from __future__ import annotations

import json
import threading

import agent_coord.server.hint_buf as hint_buf
from agent_coord.server.hint_buf import HintBuf, _drain_one


def test_failed_wake_poke_triggers_sit_exit(tmp_path, monkeypatch, capsys) -> None:
    def boom(*_args, **_kwargs):
        raise RuntimeError("wake webhook connection refused")

    monkeypatch.setattr("agent_coord.client.dispatch.dispatch_hint", boom)
    monkeypatch.setattr(hint_buf, "KEEP_SIT_FOR_RUN", False)
    buf = HintBuf("builder")
    stop = threading.Event()
    outcome: dict = {}
    frame = {"kind": "mail", "id": 6795, "hint": "MAIL", "desk": "builder"}

    _drain_one(buf, frame, "MAIL", 0.0, False, stop, outcome)

    assert stop.is_set()
    assert outcome.get("sit_exit") == frame
    lines = [json.loads(ln) for ln in capsys.readouterr().out.splitlines() if ln.strip()]
    assert any(row.get("connector") == "error" for row in lines)
    assert any(row.get("mode") == "sit-exit" for row in lines)


def test_successful_wake_poke_keeps_connect_seated(tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.setattr("agent_coord.client.dispatch.dispatch_hint", lambda *a, **k: "wake")
    monkeypatch.setattr(hint_buf, "KEEP_SIT_FOR_RUN", False)
    buf = HintBuf("builder")
    stop = threading.Event()
    outcome: dict = {}
    frame = {"kind": "mail", "id": 6796, "hint": "MAIL", "desk": "builder"}

    _drain_one(buf, frame, "MAIL", 0.0, False, stop, outcome)

    assert not stop.is_set()
    assert "sit_exit" not in outcome


def test_failed_wake_poke_keeps_sit_for_connect_cmd(tmp_path, monkeypatch, capsys) -> None:
    def boom(*_args, **_kwargs):
        raise RuntimeError("wake webhook timeout")

    monkeypatch.setattr("agent_coord.client.dispatch.dispatch_hint", boom)
    monkeypatch.setattr(hint_buf, "KEEP_SIT_FOR_RUN", True)
    buf = HintBuf("builder")
    stop = threading.Event()
    outcome: dict = {}
    frame = {"kind": "mail", "id": 6797, "hint": "MAIL", "desk": "builder"}

    _drain_one(buf, frame, "MAIL", 0.0, False, stop, outcome)

    assert not stop.is_set()
    assert "sit_exit" not in outcome
