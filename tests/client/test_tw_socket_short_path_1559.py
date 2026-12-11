# -*- coding: utf-8 -*-
"""Card 1559: a desk socket whose natural path is over the unix limit falls back to a short private path."""
from __future__ import annotations

import os
import tempfile
import threading
from pathlib import Path

import pytest

from agent_coord.client.tw.unix_sock import UNIX_PATH_LIMIT, Unix, socket_path

pytestmark = pytest.mark.skipif(os.name == "nt", reason="unix sockets")


@pytest.fixture
def short_runtime(monkeypatch):
    base = tempfile.mkdtemp(prefix="mp", dir="/tmp")
    monkeypatch.setenv("XDG_RUNTIME_DIR", base)
    yield Path(base)
    import shutil

    shutil.rmtree(base, ignore_errors=True)


def test_a_path_that_fits_is_unchanged(tmp_path):
    assert socket_path(Path("/tmp/x"), "grok-tui") == Path("/tmp/x/grok-tui.tw.sock")


def test_a_long_path_falls_back_to_a_short_private_one(short_runtime):
    long_dir = Path("/tmp") / ("d" * 120)
    path = socket_path(long_dir, "grok-tui")
    assert len(os.fsencode(str(path))) < UNIX_PATH_LIMIT
    assert path.parent == short_runtime / "mill"
    assert path.name.endswith(".tw.sock")
    assert socket_path(long_dir, "grok-tui") == path
    assert socket_path(long_dir, "other-desk") != path


def test_a_long_directory_still_binds_and_connects(short_runtime, tmp_path):
    long_dir = tmp_path / ("d" * 120)
    link = Unix("nest", long_dir)
    assert len(os.fsencode(link.address)) < UNIX_PATH_LIMIT
    stop, ready = threading.Event(), threading.Event()
    got: list[bytes] = []

    def on_conn(f):
        got.append(f.readline())

    th = threading.Thread(target=link.serve, args=(stop, on_conn, ready), daemon=True)
    th.start()
    try:
        assert ready.wait(5)
        conn = Unix("nest", long_dir).connect()
        conn.write(b"hello\n")
        conn.close()
        th.join(0.5)
        for _ in range(50):
            if got:
                break
            threading.Event().wait(0.1)
        assert got == [b"hello\n"]
    finally:
        stop.set()
        th.join(3)
