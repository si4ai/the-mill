# -*- coding: utf-8 -*-
"""Card 1561: macOS has no /proc; liveness, the start token and the tw sample come from ps."""
from __future__ import annotations

import os
import subprocess
import sys

import pytest

from agent_coord.client.tw import sample
from agent_coord.lib import proc

pytestmark = pytest.mark.skipif(os.name == "nt", reason="posix ps")


@pytest.fixture
def no_procfs(monkeypatch):
    monkeypatch.setattr(proc, "_has_procfs", lambda: False)
    monkeypatch.setattr(sample, "_has_procfs", lambda: False)


def test_a_live_parent_is_not_gone_without_procfs(no_procfs):
    assert proc.proc_token(os.getpid()) not in (None, 0)
    assert proc.parent_gone(os.getpid()) is False
    assert proc.proc_token(os.getpid()) == proc.proc_token(os.getpid())


def test_a_dead_process_is_gone_without_procfs(no_procfs):
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    assert proc.parent_gone(child.pid) is True


def test_a_zombie_is_gone_without_procfs(no_procfs):
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    try:
        for _ in range(100):
            if proc._ps_token(child.pid) is None:
                break
            import time

            time.sleep(0.05)
        assert proc.parent_gone(child.pid) is True
    finally:
        child.wait()


def test_the_tw_sample_has_numbers_without_procfs(no_procfs):
    got = sample.take(os.getpid())
    assert got and set(got) <= {"rss", "cpu_ms"}
    assert all(isinstance(v, int) and v >= 0 for v in got.values())
    assert got["rss"] > 0
