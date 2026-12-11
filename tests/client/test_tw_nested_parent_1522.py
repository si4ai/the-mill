# -*- coding: utf-8 -*-
"""Cards 1522 and 1532: a nested run names its parent on its start hop; python runs without PATH help."""
from __future__ import annotations

import sys

import pytest

from agent_coord.client.tw import proc
from agent_coord.client.tw.link import serve
from agent_coord.client.tw.proc import run_argv


@pytest.fixture
def hops(tmp_path, monkeypatch):
    """A serving link whose posted hops land in a list."""
    monkeypatch.setattr("agent_coord.config.mill_home", lambda: tmp_path)
    monkeypatch.setattr("agent_coord.client.offices.desk_local_file", lambda *a, **k: None)
    posted: list[dict] = []

    def fake_http(body):
        posted.append(dict(body))
        return {"ok": True, "result": {"ok": True}}

    monkeypatch.setattr("agent_coord.client.http.mill_http_call", fake_http)
    link = serve("nest")
    try:
        yield posted
    finally:
        link.drain()
        link.close()


def _start(posted):
    (hop,) = [h for h in posted if h.get("verb") == "tw.event" and h.get("kind") == "start"]
    return hop


def test_a_run_inside_a_run_names_its_parent_on_the_start_hop(hops, monkeypatch):
    monkeypatch.setenv("MILL_TW_WATCH", "tw-outer0000000001")
    assert run_argv("nest", [sys.executable, "-c", "pass"], arm_forward=False) == 0
    assert _start(hops)["parent_watch_id"] == "tw-outer0000000001"


def test_a_top_level_run_has_no_parent(hops, monkeypatch):
    monkeypatch.delenv("MILL_TW_WATCH", raising=False)
    assert run_argv("nest", [sys.executable, "-c", "pass"], arm_forward=False) == 0
    assert "parent_watch_id" not in _start(hops)


@pytest.mark.parametrize("bad", ["has space", "x" * 65, "semi;colon", "tw-self"])
def test_a_parent_the_office_would_refuse_is_not_sent(hops, monkeypatch, bad):
    monkeypatch.setenv("MILL_TW_WATCH", bad)
    assert run_argv("nest", [sys.executable, "-c", "pass"], arm_forward=False, watch_id="tw-self") == 0
    assert "parent_watch_id" not in _start(hops)


def test_python_off_path_runs_under_the_interpreter_tw_runs_under(hops, monkeypatch, capfd):
    monkeypatch.setattr(proc.shutil, "which", lambda name, *a, **k: None)
    assert run_argv("nest", ["python", "-c", "print('hello from python')"], arm_forward=False) == 0
    assert "hello from python" in capfd.readouterr().out
    assert _start(hops)["cmd_word"] == "python"


def test_a_program_that_is_not_there_names_the_fix(hops, capfd):
    assert run_argv("nest", ["no-such-program-1532"], arm_forward=False) == 1
    err = capfd.readouterr().err
    assert "tw: no-such-program-1532 not found on PATH" in err and "Errno" not in err
