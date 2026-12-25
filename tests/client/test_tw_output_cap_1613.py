# -*- coding: utf-8 -*-
"""Card 1613: tw caps the command output it prints at 16384 bytes; the log keeps all of it."""
from __future__ import annotations

import subprocess
import sys

from agent_coord.client.tw.cap import CAP_BYTES, HEAD_BYTES
from agent_coord.client.tw.cli import main
from agent_coord.client.tw.link import serve
from agent_coord.client.tw.proc import log_file, run_argv
from agent_coord.helpers import tw_record

BIG = (
    "import sys\n"
    "for i in range(1600):\n"
    "    sys.stdout.write('line-%05d ' % i + 'x' * 54 + '\\n')\n"
    "sys.stdout.flush()\n"
)
FAIL = "import sys\nprint('boom')\nsys.exit(1)\n"


def _home(monkeypatch, tmp_path):
    for name in ("MILL_TW_WATCH", "MILL_SOCK", "MILL_SESSION"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("agent_coord.config.mill_home", lambda: tmp_path)
    monkeypatch.setattr("agent_coord.client.offices.desk_local_file", lambda *a, **k: None)


def _run(desk, argv, watch_id, **kw):
    link = serve(desk)
    try:
        code = run_argv(desk, argv, watch_id=watch_id, **kw)
        link.drain()
    finally:
        link.close()
    return code


def _records(err: bytes) -> list[bytes]:
    return [x for x in err.split(b"\n") if x.startswith(tw_record.PREFIX.encode())]


def _assert_record_is_last_tw_line(err: bytes) -> None:
    """The record is the last line tw writes on stderr (docs/protocol/tw-record.md).

    These tests host the sitting connect's link in the same process, so the connect's
    own stderr notes ("mill: ...", card 1575) share the captured fd and can land after
    the record when the sender is late and drain() posts the queued hops. Those notes
    are not tw output. In the connect they go to the connect's stderr, not the run's.
    """
    (record,) = _records(err)
    tw_lines = [x for x in err.split(b"\n") if x and not x.startswith(b"mill: ")]
    assert tw_lines[-1] == record


def test_small_output_passes_through_unchanged(tmp_path, monkeypatch, capfdbinary) -> None:
    _home(monkeypatch, tmp_path)
    child = "import sys\nsys.stdout.write('a' * 8000 + '\\n')\nsys.stderr.write('e' * 8000)\n"
    bare = subprocess.run([sys.executable, "-c", child], capture_output=True, check=False)
    assert len(bare.stdout) + len(bare.stderr) <= CAP_BYTES
    assert _run("tw-cap-small", [sys.executable, "-c", child], "w-small") == 0
    seen = capfdbinary.readouterr()
    assert seen.out == bare.stdout
    assert b"output capped" not in seen.err
    # A tw notice line can land between stderr bytes, so count them instead of matching one run.
    assert seen.err.count(b"e") >= 8000


def test_large_output_is_capped_and_the_log_is_complete(tmp_path, monkeypatch, capfdbinary) -> None:
    _home(monkeypatch, tmp_path)
    bare = subprocess.run([sys.executable, "-c", BIG], capture_output=True, check=False)
    assert len(bare.stdout) > CAP_BYTES
    assert _run("tw-cap-big", [sys.executable, "-c", BIG], "w-big") == 0
    seen = capfdbinary.readouterr()
    log = log_file("tw-cap-big", "w-big").read_bytes()
    assert log == bare.stdout
    assert seen.out.startswith(bare.stdout[:HEAD_BYTES])
    assert seen.out.endswith(bare.stdout[-100:])
    assert len(seen.out) <= CAP_BYTES
    marker = [x for x in seen.err.split(b"\n") if x.startswith(b"tw: output capped:")]
    assert len(marker) == 1
    assert b"%d bytes, 1600 lines" % len(bare.stdout) in marker[0]
    assert str(log_file("tw-cap-big", "w-big")).encode() in marker[0]
    _assert_record_is_last_tw_line(seen.err)


def test_full_prints_everything(tmp_path, monkeypatch, capfdbinary) -> None:
    _home(monkeypatch, tmp_path)
    bare = subprocess.run([sys.executable, "-c", BIG], capture_output=True, check=False)
    assert _run("tw-cap-full", [sys.executable, "-c", BIG], "w-full", full=True) == 0
    seen = capfdbinary.readouterr()
    assert seen.out == bare.stdout
    assert b"output capped" not in seen.err


def test_full_is_a_leading_flag_only(tmp_path, monkeypatch, capfdbinary) -> None:
    _home(monkeypatch, tmp_path)
    bare = subprocess.run([sys.executable, "-c", BIG], capture_output=True, check=False)
    link = serve("tw-cap-cli")
    try:
        monkeypatch.setattr("agent_coord.client.tw.cli._sitting", lambda: "tw-cap-cli")
        monkeypatch.setattr("agent_coord.client.tokens.resolve_desk_owner", lambda _x: "tw-cap-cli")
        assert main(["--full", sys.executable, "-c", BIG]) == 0
        link.drain()
    finally:
        link.close()
    assert capfdbinary.readouterr().out == bare.stdout
    from agent_coord.client.tw.cli import _peel_links

    assert _peel_links(["--card", "5", "--full", "--", "echo", "--full"]) == ("ok", 5, None, ["echo", "--full"], True)
    assert _peel_links(["echo", "--full"]) == ("ok", None, None, ["echo", "--full"], False)


def test_repeat_of_the_same_large_output_and_the_same_failure_warns_once(tmp_path, monkeypatch, capfdbinary) -> None:
    _home(monkeypatch, tmp_path)
    desk = "tw-cap-rep"
    _run(desk, [sys.executable, "-c", BIG], "w-r1")
    first = capfdbinary.readouterr()
    assert b"tw: repeat:" not in first.err
    _run(desk, [sys.executable, "-c", BIG], "w-r2")
    second = capfdbinary.readouterr()
    lines = [x for x in second.err.split(b"\n") if x.startswith(b"tw: repeat:")]
    assert len(lines) == 1 and b"same" in lines[0] and b"w-r1" in lines[0]
    _assert_record_is_last_tw_line(second.err)
    (record,) = _records(second.err)
    assert second.err.index(lines[0]) < second.err.index(record)

    _run(desk, [sys.executable, "-c", FAIL], "w-f1")
    assert b"tw: repeat:" not in capfdbinary.readouterr().err
    assert _run(desk, [sys.executable, "-c", FAIL], "w-f2") == 1
    again = capfdbinary.readouterr()
    lines = [x for x in again.err.split(b"\n") if x.startswith(b"tw: repeat:")]
    assert len(lines) == 1 and b"failed 1 time(s)" in lines[0] and b"w-f1" in lines[0]


def test_slow_pumps_still_print_small_output_whole_and_keep_the_log(tmp_path, monkeypatch, capfdbinary) -> None:
    """A pump that copies output slowly must still be drained before tw finishes the run."""
    import time

    from agent_coord.client.tw import proc

    _home(monkeypatch, tmp_path)
    real_pump = proc._pump

    def slow_pump(stream, *args, **kwargs):
        if stream is None:
            return real_pump(stream, *args, **kwargs)
        real_read = stream.read

        class SlowStream:
            def read(self, n):
                time.sleep(0.0004)
                return real_read(n)

        return real_pump(SlowStream(), *args, **kwargs)

    monkeypatch.setattr(proc, "_pump", slow_pump)
    child = "import sys\nsys.stdout.write('a' * 8000 + '\\n')\nsys.stderr.write('e' * 8000)\n"
    bare = subprocess.run([sys.executable, "-c", child], capture_output=True, check=False)
    assert _run("tw-cap-slow", [sys.executable, "-c", child], "w-slow") == 0
    seen = capfdbinary.readouterr()
    assert seen.out == bare.stdout
    assert seen.err.count(b"e") >= 8000
    logs = [p.read_bytes() for p in tmp_path.rglob("*.log")]
    assert any(d.count(b"a") == 8000 and d.count(b"e") == 8000 for d in logs)
