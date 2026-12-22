# -*- coding: utf-8 -*-
"""Card 1514: tw passes a command's last bytes through; a missing pytest totals line is pytest's own -qq."""
from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from agent_coord.client.tw.cli import main
from agent_coord.client.tw.link import serve

pytestmark = pytest.mark.skipif(os.name == "nt", reason="unix socket transport")


def _home(monkeypatch, tmp_path):
    monkeypatch.setattr("agent_coord.config.mill_home", lambda: tmp_path)
    monkeypatch.setattr("agent_coord.client.offices.desk_local_file", lambda *a, **k: None)
    monkeypatch.setattr("agent_coord.client.http.mill_http_call", lambda body: {"ok": True})


def _under_tw(monkeypatch, tmp_path, desk, argv):
    _home(monkeypatch, tmp_path)
    monkeypatch.setattr("agent_coord.client.tokens.resolve_desk_owner", lambda *_a, **_k: desk)
    link = serve(desk)
    try:
        return main(argv)
    finally:
        link.close()


def test_a_big_burst_then_an_unterminated_last_line_arrives_whole(tmp_path, monkeypatch, capsysbinary) -> None:
    child = (
        "import sys\n"
        "sys.stdout.write(('x' * 79 + '\\n') * 1500)\n"
        "sys.stderr.write('err tail')\n"
        "sys.stdout.write('last line, no newline')\n"
    )
    # Card 1613: output over 16384 bytes is capped for the caller; --full prints it whole.
    code = _under_tw(monkeypatch, tmp_path, "tw-last", ["--full", sys.executable, "-c", child])
    got = capsysbinary.readouterr()
    assert code == 0
    assert got.out == (b"x" * 79 + b"\n") * 1500 + b"last line, no newline"
    # Card 1502: tw ends the unterminated stderr line, then prints its one record line.
    assert got.err.split(b"tw-record ")[0].endswith(b"err tail\n")


def test_a_big_burst_keeps_its_unterminated_last_line_in_the_capped_tail(tmp_path, monkeypatch, capsysbinary) -> None:
    child = (
        "import sys\n"
        "sys.stdout.write(('x' * 79 + '\\n') * 1500)\n"
        "sys.stderr.write('err tail')\n"
        "sys.stdout.write('last line, no newline')\n"
    )
    whole = (b"x" * 79 + b"\n") * 1500 + b"last line, no newline"
    code = _under_tw(monkeypatch, tmp_path, "tw-last-cap", [sys.executable, "-c", child])
    got = capsysbinary.readouterr()
    assert code == 0
    assert got.out != whole and len(got.out) <= 16384
    assert got.out.endswith(b"last line, no newline")  # the tail keeps the last bytes
    assert b"tw: output capped:" in got.err
    logs = list(tmp_path.rglob("*.log"))
    logs = [p.read_bytes() for p in logs]
    assert any(len(d) == len(whole) + len(b"err tail") and d.count(b"x") == whole.count(b"x") and b"err tail" in d for d in logs)


def _tiny_suite(tmp_path: Path) -> Path:
    suite = tmp_path / "suite"
    suite.mkdir()
    (suite / "test_tiny.py").write_text("def test_a():\n    pass\n\n\ndef test_b():\n    assert 0\n", encoding="utf-8")
    (suite / "pytest.ini").write_text("[pytest]\naddopts = -q\n", encoding="utf-8")
    return suite


def _last_stdout_line(text: str) -> str:
    lines = [ln for ln in text.splitlines() if ln.strip()]
    return re.sub(r"in \d+\.\d+s", "in Ns", lines[-1]) if lines else ""


@pytest.mark.parametrize("extra, has_totals", [([], True), (["-q"], False)])
def test_tw_shows_the_same_last_line_as_pytest_run_directly(tmp_path, monkeypatch, capsysbinary, extra, has_totals) -> None:
    suite = _tiny_suite(tmp_path)
    argv = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", *extra, "test_tiny.py"]
    monkeypatch.chdir(suite)
    direct = subprocess.run(argv, capture_output=True, text=True, cwd=str(suite), timeout=120)
    code = _under_tw(monkeypatch, tmp_path, "tw-pytest", argv)
    got = capsysbinary.readouterr().out.decode("utf-8", "replace")
    assert code == direct.returncode == 1
    assert _last_stdout_line(got) == _last_stdout_line(direct.stdout)
    # addopts -q plus an explicit -q is -qq: pytest leaves out the totals, with or without tw.
    assert ("1 failed, 1 passed" in _last_stdout_line(got)) is has_totals


class _Turns:
    """Hands out reads to two streams in strict turn, so a byte of one lands between bytes of the other."""

    def __init__(self) -> None:
        self.cond = threading.Condition()
        self.turn = "out"
        self.open = {"out", "err"}

    def wait(self, who: str) -> None:
        with self.cond:
            other = "err" if who == "out" else "out"
            self.cond.wait_for(lambda: self.turn == who or other not in self.open, timeout=5)
            self.turn = other
            self.cond.notify_all()

    def close(self, who: str) -> None:
        with self.cond:
            self.open.discard(who)
            self.cond.notify_all()


class _TurnStream:
    def __init__(self, turns: _Turns, who: str, data: bytes) -> None:
        self.turns, self.who, self.data = turns, who, data

    def read(self, n: int) -> bytes:
        self.turns.wait(self.who)
        if not self.data:
            self.turns.close(self.who)
            return b""
        head, self.data = self.data[:n], self.data[n:]
        return head


def test_stdout_and_stderr_bytes_never_split_each_others_log_lines(tmp_path) -> None:
    from agent_coord.client.tw import proc

    turns = _Turns()
    out = _TurnStream(turns, "out", b"x" * 40 + b"\nlast line, no newline")
    err = _TurnStream(turns, "err", b"err tail")
    lock = threading.Lock()
    counters: dict[str, int] = {}
    log = tmp_path / "turns.log"
    with open(log, "wb") as sink:
        pumps = [
            threading.Thread(target=proc._pump, args=(out, sink, "stdout", lock, counters, None)),
            threading.Thread(target=proc._pump, args=(err, sink, "stderr", lock, counters, None)),
        ]
        for pump in pumps:
            pump.start()
        for pump in pumps:
            pump.join(10)
    data = log.read_bytes()
    assert len(data) == 40 + 1 + len(b"last line, no newline") + len(b"err tail")
    assert b"x" * 40 + b"\n" in data
    assert b"err tail" in data
    assert b"last line, no newline" in data

