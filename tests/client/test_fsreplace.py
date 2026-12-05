"""replace_file retries a refused replace on Windows and only there."""

from __future__ import annotations

import os

import pytest

from agent_coord.client import fsreplace


def _flaky(real, fails):
    state = {"n": 0}

    def fake(src, dst):
        state["n"] += 1
        if state["n"] <= fails:
            raise PermissionError(5, "Access is denied")
        return real(src, dst)

    return fake, state


def test_windows_retries_until_the_reader_lets_go(tmp_path, monkeypatch):
    src, dst = tmp_path / "a.tmp", tmp_path / "a"
    src.write_text("new")
    fake, state = _flaky(os.replace, 3)
    monkeypatch.setattr(fsreplace, "_WINDOWS", True)
    monkeypatch.setattr(fsreplace.os, "replace", fake)
    fsreplace.replace_file(src, dst)
    assert dst.read_text() == "new" and state["n"] == 4


def test_windows_gives_up_after_the_last_try(tmp_path, monkeypatch):
    src, dst = tmp_path / "a.tmp", tmp_path / "a"
    src.write_text("new")
    fake, state = _flaky(os.replace, 10**6)
    monkeypatch.setattr(fsreplace, "_WINDOWS", True)
    monkeypatch.setattr(fsreplace.os, "replace", fake)
    monkeypatch.setattr(fsreplace.time, "sleep", lambda s: None)
    with pytest.raises(PermissionError):
        fsreplace.replace_file(src, dst)
    assert state["n"] == 60


def test_elsewhere_raises_at_once(tmp_path, monkeypatch):
    src, dst = tmp_path / "a.tmp", tmp_path / "a"
    src.write_text("new")
    fake, state = _flaky(os.replace, 10**6)
    monkeypatch.setattr(fsreplace, "_WINDOWS", False)
    monkeypatch.setattr(fsreplace.os, "replace", fake)
    with pytest.raises(PermissionError):
        fsreplace.replace_file(src, dst)
    assert state["n"] == 1


def test_windows_does_not_retry_file_not_found(tmp_path, monkeypatch):
    src, dst = tmp_path / "a.tmp", tmp_path / "a"
    src.write_text("new")
    state = {"n": 0}

    def fake(src, dst):
        state["n"] += 1
        raise FileNotFoundError(2, "No such file or directory")

    monkeypatch.setattr(fsreplace, "_WINDOWS", True)
    monkeypatch.setattr(fsreplace.os, "replace", fake)
    monkeypatch.setattr(fsreplace.time, "sleep", lambda s: None)
    with pytest.raises(FileNotFoundError):
        fsreplace.replace_file(src, dst)
    assert state["n"] == 1
