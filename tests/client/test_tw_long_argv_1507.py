# -*- coding: utf-8 -*-
"""Card 1507: a long command line must run, and a refused run must say why."""
from __future__ import annotations

import os
import sys

from agent_coord.client.route_chain import load_routes
from agent_coord.client.tw import protocol, run_ipc
from agent_coord.client.tw.link import serve
from agent_coord.client.tw.proc import run_argv
from agent_coord.client.tw.protocol import fit_argv

NODE_IDS = ["tests/client/test_tw_example_%03d.py::test_case[%d]" % (n, n) for n in range(300)]


def _home(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr("agent_coord.config.mill_home", lambda: tmp_path)
    monkeypatch.setattr("agent_coord.client.offices.desk_local_file", lambda *a, **k: None)
    monkeypatch.setattr(
        "agent_coord.client.http.mill_http_call",
        lambda body: {"ok": True, "result": {"ok": True}},
    )


def test_fit_argv_keeps_a_short_command_whole() -> None:
    assert fit_argv(["pytest", "-q", "tests"]) == ["pytest", "-q", "tests"]


def test_fit_argv_cuts_a_long_command_and_says_how_much() -> None:
    out = fit_argv(["pytest"] + NODE_IDS)
    assert out[0] == "pytest"
    assert out[-1].startswith("[+") and "more args" in out[-1]
    line = protocol.dumps({"type": "register", "key": "tw-0123456789abcdef", "argv": out})
    assert len(line) <= protocol.LINE_MAX


def test_fit_argv_cuts_one_huge_argument() -> None:
    out = fit_argv(["x" * 100000, "tail"])
    line = protocol.dumps({"type": "register", "key": "tw-0123456789abcdef", "argv": out})
    assert len(line) <= protocol.LINE_MAX
    assert out[-1].startswith("[+")


def test_run_with_hundreds_of_arguments_runs_and_is_listed(tmp_path, monkeypatch) -> None:
    _home(monkeypatch, tmp_path)
    link = serve("tw-long")
    try:
        code = run_argv("tw-long", [sys.executable, "-c", "import sys; sys.exit(len(sys.argv) - 1)"] + NODE_IDS)
        # The child exits 300. POSIX keeps only the low 8 bits of an exit status; Windows keeps the full 32-bit code.
        assert code == (300 if os.name == "nt" else 300 % 256)
        rows = load_routes("tw-long")
        assert len(rows) == 1
        assert "more args" in rows[0][1]
    finally:
        link.close()


def test_a_refused_register_is_not_silent(tmp_path, monkeypatch, capsys) -> None:
    _home(monkeypatch, tmp_path)

    class Refusing:
        def request(self, body):
            return {"type": "error", "code": "line_too_long", "max": 8192}

        def close(self) -> None:
            pass

    monkeypatch.setattr("agent_coord.client.tw.proc.open_session", lambda who: Refusing())
    assert run_argv("tw-refused", [sys.executable, "-c", "pass"]) == 1
    assert "line_too_long" in capsys.readouterr().err


def test_a_nested_run_sends_a_child_frame_inside_the_line_limit(monkeypatch) -> None:
    seen: list = []

    def fake_call(pointer, frame):
        seen.append(frame)
        return {"ok": True, "watch_id": "tw-child", "desk": "tw-long"}

    monkeypatch.setattr(run_ipc, "call_parent", fake_call)
    run_ipc.open_child({"kind": "unix", "address": "x"}, ["pytest"] + NODE_IDS * 40)
    line = protocol.dumps(seen[0])
    assert len(line) <= run_ipc.LINE_MAX
