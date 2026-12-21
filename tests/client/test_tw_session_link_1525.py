# -*- coding: utf-8 -*-
"""Cards 1525 and 1531: tw finds the connect's link from the session; tw takes -- before the command."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from agent_coord.client.seat import sock as seat_sock
from agent_coord.client.tw import proc
from agent_coord.client.tw.cli import _peel_links
from agent_coord.client.tw.link import open_session, pointer_path, serve


def test_status_names_the_link_and_the_connect_pid(tmp_path, monkeypatch):
    monkeypatch.setattr("agent_coord.config.mill_home", lambda: tmp_path)
    monkeypatch.setattr("agent_coord.client.offices.desk_local_file", lambda *a, **k: None)
    keys = seat_sock.Keys()
    got = seat_sock.handle_op(keys, "sessdesk", {"op": "status", "secret": keys.root})
    assert got["ok"] is True and got["desk"] == "sessdesk" and got["pid"] == os.getpid()
    assert got["link"] == str(pointer_path("sessdesk"))


def test_a_session_finds_the_link_without_the_desk_in_its_own_mill_home(tmp_path, monkeypatch):
    connect_home = tmp_path / "connect"
    narrow_home = tmp_path / "narrow"
    narrow_home.mkdir()
    monkeypatch.setattr("agent_coord.client.offices.desk_local_file", lambda *a, **k: None)
    monkeypatch.setattr("agent_coord.config.mill_home", lambda: connect_home)
    link = serve("sessdesk")
    pointer = pointer_path("sessdesk")
    try:
        # The tw process has a different, empty mill home: its own lookup finds nothing.
        monkeypatch.setattr("agent_coord.config.mill_home", lambda: narrow_home)
        monkeypatch.setattr(seat_sock, "env_endpoint", lambda: None)
        with pytest.raises(OSError):
            open_session("sessdesk")
        # With the session naming the connect's link, the same call reaches it.
        monkeypatch.setattr(
            seat_sock, "env_endpoint",
            lambda: {"desk": "sessdesk", "link": str(pointer), "pid": os.getpid(), "env": True},
        )
        session = open_session("sessdesk")
        session.close()
    finally:
        link.close()


def test_a_session_for_another_desk_or_an_ended_one_is_not_used(tmp_path, monkeypatch):
    monkeypatch.setattr("agent_coord.config.mill_home", lambda: tmp_path)
    monkeypatch.setattr("agent_coord.client.offices.desk_local_file", lambda *a, **k: None)
    from agent_coord.client.tw.link import _session_link

    monkeypatch.setattr(seat_sock, "env_endpoint", lambda: {"desk": "other", "link": "/x/y.tw", "pid": 5})
    assert _session_link("sessdesk") is None
    monkeypatch.setattr(seat_sock, "env_endpoint", lambda: {"ended": True})
    assert _session_link("sessdesk") is None
    monkeypatch.setattr(seat_sock, "env_endpoint", lambda: {"desk": "sessdesk", "link": "", "pid": 5})
    assert _session_link("sessdesk") is None  # an older connect names no link
    monkeypatch.setattr(seat_sock, "env_endpoint", lambda: {"desk": "sessdesk", "link": "/x/y.tw", "pid": 5})
    assert _session_link("sessdesk") == (Path("/x/y.tw"), 5)


def test_a_live_session_with_a_dead_link_does_not_say_there_is_no_connect(monkeypatch, capsys):
    monkeypatch.setattr(seat_sock, "env_endpoint", lambda: {"desk": "d", "link": "/x/y.tw", "pid": 5})
    proc._link_failed(FileNotFoundError())
    err = capsys.readouterr().err
    assert "connect is up" in err and "no sitting mill connect" not in err


def test_no_session_keeps_the_recipe(monkeypatch, capsys):
    monkeypatch.setattr(seat_sock, "env_endpoint", lambda: None)
    called = []
    monkeypatch.setattr(proc, "_recipe", lambda: called.append(1))
    proc._link_failed(FileNotFoundError())
    assert called == [1]


@pytest.mark.parametrize(
    "args,want",
    [
        (["--card", "3", "--", "git", "status"], ("ok", 3, None, ["git", "status"], False)),
        (["--", "git", "status"], ("ok", None, None, ["git", "status"], False)),
        (["--card", "3", "--pr", "4", "--", "x", "--", "y"], ("ok", 3, 4, ["x", "--", "y"], False)),
        (["git", "--", "x"], ("ok", None, None, ["git", "--", "x"], False)),
        (["--"], ("ok", None, None, [], False)),
        (["--", "--card", "3"], ("ok", None, None, ["--card", "3"], False)),
        (["--card", "3", "git"], ("ok", 3, None, ["git"], False)),
    ],
)
def test_the_double_dash_ends_tw_flags(args, want):
    assert _peel_links(args) == want
