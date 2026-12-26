"""Card 1323: tw leaves a terminal as the child's stdin, and still copies piped stdin."""
from __future__ import annotations

import io
import os
import sys
import time

import pytest

# pty (and termios under it) exists only on POSIX; skip at collection on Windows.
pty = pytest.importorskip("pty", reason="pty requires POSIX termios")

from agent_coord.client.tw.proc.output_pump import _feed_piped_stdin


def test_a_terminal_is_not_piped() -> None:
    master, slave = pty.openpty()
    try:
        with os.fdopen(slave, "rb", closefd=False) as stream:
            assert _feed_piped_stdin(stream) is False
    finally:
        os.close(master)
        os.close(slave)


def test_a_pipe_is_piped() -> None:
    r, w = os.pipe()
    try:
        with os.fdopen(r, "rb", closefd=False) as stream:
            assert _feed_piped_stdin(stream) is True
    finally:
        os.close(r)
        os.close(w)


def test_no_stream_is_not_piped() -> None:
    assert _feed_piped_stdin(None) is False
    assert _feed_piped_stdin(io.BytesIO(b"x")) is True


def test_tw_child_on_a_pty_sees_a_tty_and_finishes_fast(tmp_path) -> None:
    # run_argv is the tw run itself. The child process gets a pty as its stdin.
    # The run time is measured inside, because opening the local link with no
    # office can take seconds on its own.
    child = "\n".join([
        "import sys, time",
        "from agent_coord.client.tw.link import serve",
        "from agent_coord.client.tw.proc.run_argv import run_argv",
        "link = serve('tw-tty-1323')",
        "code = \"import sys; print('tty', sys.stdin.isatty())\"",
        "t0 = time.time()",
        "rc = run_argv('tw-tty-1323', [sys.executable, '-c', code], stdin_stream=sys.stdin.buffer)",
        "print('run_s', round(time.time() - t0, 3))",
        "link.close()",
        "sys.exit(rc)",
    ])
    env = dict(os.environ)
    env["AGENT_COORD_MILL_HOME"] = str(tmp_path)
    pid, fd = pty.fork()
    if pid == 0:
        os.execvpe(sys.executable, [sys.executable, "-c", child], env)
    out = b""
    while True:
        try:
            chunk = os.read(fd, 4096)
        except OSError:
            break
        if not chunk:
            break
        out += chunk
    os.waitpid(pid, 0)
    text = out.decode(errors="replace")
    assert "tty True" in text, text
    run_s = float(text.split("run_s", 1)[1].split()[0])
    assert run_s < 1.0, text
