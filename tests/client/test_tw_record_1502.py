# -*- coding: utf-8 -*-
"""Card 1502: a tw run returns one record on stderr when its command ends, and sends the same record to the office.

Card 1303 still holds: the record carries the command word only, never an argument, a path or a value.
"""
from __future__ import annotations

import subprocess
import sys

from agent_coord.client.tw.link import serve
from agent_coord.client.tw.proc import run_argv
from agent_coord.client.tw.protocol import command_word
from agent_coord.helpers import tw_record

CHILD = (
    "import sys\n"
    "sys.stdout.buffer.write(b'out-1\\n\\xff\\x00bin\\r\\nout-2')\n"
    "sys.stdout.flush()\n"
    "sys.stderr.buffer.write(b'err-1\\r\\n\\xfe')\n"
    "sys.stderr.flush()\n"
    "sys.exit(3)\n"
)


def _home(monkeypatch, tmp_path):
    # Run under tw or not: the record must not see this test run's own watch id or session.
    for name in ("MILL_TW_WATCH", "MILL_SOCK", "MILL_SESSION"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("agent_coord.config.mill_home", lambda: tmp_path)
    monkeypatch.setattr("agent_coord.client.offices.desk_local_file", lambda *a, **k: None)


def _record_lines(stderr: bytes) -> list[bytes]:
    return [x for x in stderr.split(b"\n") if x.startswith(tw_record.PREFIX.encode())]


def _capture(monkeypatch):
    hops: list[dict] = []
    monkeypatch.setattr(
        "agent_coord.client.http.mill_http_call",
        lambda body: hops.append(dict(body)) or {"ok": True, "result": {"ok": True}},
    )
    return hops


def test_wrapped_output_is_byte_identical_and_the_record_is_the_last_stderr_line(tmp_path, monkeypatch, capfdbinary) -> None:
    _home(monkeypatch, tmp_path)
    hops = _capture(monkeypatch)
    bare = subprocess.run([sys.executable, "-c", CHILD], capture_output=True, check=False)
    assert bare.returncode == 3
    link = serve("tw-rec")
    try:
        code = run_argv("tw-rec", [sys.executable, "-c", CHILD], card=1502, pr=77, watch_id="w-rec")
        link.drain()
    finally:
        link.close()
    seen = capfdbinary.readouterr()
    assert code == 3  # the exit code passes through
    assert seen.out == bare.stdout  # stdout is byte-identical with and without tw
    (line,) = _record_lines(seen.err)
    head = seen.err.split(b"\n", 1)[0]
    assert head.startswith(b"w-rec ")  # tw's own start line, as before
    assert seen.err.endswith(line + b"\n")  # the record is the last line
    middle = seen.err[len(head) + 1 : len(seen.err) - len(line) - 1]
    # The wrapped stderr is untouched; it stopped mid-line, so the record gets one newline of its own.
    assert middle == bare.stderr + b"\n" and not bare.stderr.endswith(b"\n")
    rec = tw_record.parse(line.decode("ascii"))
    assert rec == tw_record.clean(rec)
    assert rec["v"] == 1 and rec["watch_id"] == "w-rec" and rec["command"] == command_word([sys.executable])
    assert rec["exit_code"] == 3 and rec["ended_by"] == "failed" and rec["cause"] is None
    assert rec["card"] == 1502 and rec["pr"] == 77 and rec["desk"] == "tw-rec"
    assert rec["parent_watch_id"] is None and rec["version"] and rec["session"] is None
    assert rec["start"] <= rec["end"] and isinstance(rec["duration_ms"], int) and rec["duration_ms"] >= 0
    assert rec["bytes_out"] == len(bare.stdout) + len(bare.stderr)
    (exit_hop,) = [h for h in hops if h.get("verb") == "tw.event" and h.get("kind") == "exit"]
    assert exit_hop["record"] == rec  # the office gets the same record


def test_no_argument_path_or_value_leaves_the_machine(tmp_path, monkeypatch, capfdbinary) -> None:
    _home(monkeypatch, tmp_path)
    hops = _capture(monkeypatch)
    link = serve("tw-recpriv")
    secret = "hunter2-" + "x" * 12
    try:
        run_argv("tw-recpriv", [sys.executable, "-c", "pass", "--token", secret, "/home/<user>/private"], watch_id="w-priv")
        link.drain()
    finally:
        link.close()
    seen = capfdbinary.readouterr()
    (line,) = _record_lines(seen.err)
    blob = line.decode("ascii") + repr(hops)
    assert secret not in blob and "private" not in blob and str(tmp_path) not in blob
    rec = tw_record.parse(line.decode("ascii"))
    assert not {"argv", "cwd", "log"} & set(rec)


def test_a_zero_exit_is_finished_and_still_prints_one_record(tmp_path, monkeypatch, capfdbinary) -> None:
    _home(monkeypatch, tmp_path)
    _capture(monkeypatch)
    link = serve("tw-rec0")
    try:
        code = run_argv("tw-rec0", [sys.executable, "-c", "print('hi')"], watch_id="w-ok")
    finally:
        link.close()
    seen = capfdbinary.readouterr()
    # print() ends its line with the platform newline (CRLF on Windows); tw passes the child's bytes through unchanged.
    bare = subprocess.run([sys.executable, "-c", "print('hi')"], capture_output=True, check=False)
    assert code == 0 and bare.stdout.startswith(b"hi") and seen.out == bare.stdout
    (line,) = _record_lines(seen.err)
    rec = tw_record.parse(line.decode("ascii"))
    assert rec["exit_code"] == 0 and rec["ended_by"] == "finished" and rec["card"] is None


def test_the_record_is_still_printed_when_the_office_is_unreachable(tmp_path, monkeypatch, capfdbinary) -> None:
    _home(monkeypatch, tmp_path)

    def down(body):
        raise OSError("down")

    monkeypatch.setattr("agent_coord.client.http.mill_http_call", down)
    link = serve("tw-recdown")
    try:
        code = run_argv("tw-recdown", [sys.executable, "-c", "pass"], watch_id="w-down")
    finally:
        link.close()
    assert code == 0
    assert len(_record_lines(capfdbinary.readouterr().err)) == 1


def test_a_nested_run_names_its_parent(tmp_path, monkeypatch, capfdbinary) -> None:
    _home(monkeypatch, tmp_path)
    _capture(monkeypatch)
    monkeypatch.setenv("MILL_TW_WATCH", "w-parent")
    link = serve("tw-recnest")
    try:
        run_argv("tw-recnest", [sys.executable, "-c", "pass"], watch_id="w-kid")
    finally:
        link.close()
    rec = tw_record.parse(_record_lines(capfdbinary.readouterr().err)[0].decode("ascii"))
    assert rec["parent_watch_id"] == "w-parent"


def test_build_line_parse_and_clean() -> None:
    rec = tw_record.build(
        watch_id="w1", command="git push", start_ms=1_800_000_000_000, end_ms=1_800_000_001_250, exit_code=0,
        cause=None, card=7, pr=None, bytes_in=3, bytes_out=9, desk="builder", session="s-ab12cd",
        parent_watch_id=None, version="0.8.21",
    )
    assert rec["start"].endswith(".000Z") and rec["end"].endswith(".250Z") and rec["duration_ms"] == 1250
    assert rec["command"] == "git push" and rec["ended_by"] == "finished"
    text = tw_record.line(rec)
    assert "\n" not in text and text.isascii() and text.startswith("tw-record {") and tw_record.parse(text) == rec
    assert tw_record.clean(rec) == rec
    assert tw_record.build(**{**_kw(rec), "command": "Bad Word!"})["command"] == "other"
    killed = tw_record.build(**{**_kw(rec), "cause": "killed"})
    assert killed["ended_by"] == "failed"
    for bad in (None, [], {}, {**rec, "v": 2}, {**rec, "duration_ms": -1}, {**rec, "exit_code": True},
                {**rec, "ended_by": "stale"}, {**rec, "start": "yesterday"}, {**rec, "session": "a b"},
                {**rec, "watch_id": "w 1"}, {**rec, "command": "Rm -Rf"}, {**rec, "version": "x y"}):
        assert tw_record.clean(bad) is None
    assert "argv" not in tw_record.clean({**rec, "argv": ["x"], "cwd": "/tmp"})


def _kw(rec):
    return {
        "watch_id": rec["watch_id"], "command": rec["command"], "start_ms": 1_800_000_000_000,
        "end_ms": 1_800_000_001_250, "exit_code": rec["exit_code"], "cause": rec["cause"], "card": rec["card"],
        "pr": rec["pr"], "bytes_in": rec["bytes_in"], "bytes_out": rec["bytes_out"], "desk": rec["desk"],
        "session": rec["session"], "parent_watch_id": rec["parent_watch_id"], "version": rec["version"],
    }


def test_the_record_names_the_paired_session_the_run_rides(tmp_path, monkeypatch, capfdbinary) -> None:
    from agent_coord.client.seat import sock

    _home(monkeypatch, tmp_path)
    monkeypatch.setenv(sock.ENV_SOCK, str(tmp_path / "x.sock"))
    monkeypatch.setenv(sock.ENV_SESSION, "not-printed-secret")
    monkeypatch.setattr(sock, "supported", lambda: True)
    monkeypatch.setattr(sock, "call", lambda ep, msg, timeout=0: {"ok": True, "desk": "tw-recsess", "as": "s-ab12cd"})
    monkeypatch.setattr(sock, "_ENV_CACHE", {})
    monkeypatch.setattr(sock, "_ENV_AS", {})
    _capture(monkeypatch)
    link = serve("tw-recsess")
    try:
        run_argv("tw-recsess", [sys.executable, "-c", "pass"], watch_id="w-sess")
    finally:
        link.close()
    seen = capfdbinary.readouterr().err
    rec = tw_record.parse(_record_lines(seen)[0].decode("ascii"))
    assert rec["session"] == "s-ab12cd"
    assert b"not-printed-secret" not in seen


def test_the_record_names_the_exit_code_and_still_takes_the_older_exit_name() -> None:
    """Card 1579: the record says exit_code, as --history does. A 0.8.22 record with "exit" still cleans."""
    rec = tw_record.build(**{**_kw_1579(), "exit_code": 4})
    assert rec["exit_code"] == 4 and "exit" not in rec
    assert '"exit_code":4' in tw_record.line(rec)
    older = {k: v for k, v in rec.items() if k != "exit_code"}
    older["exit"] = 4
    assert tw_record.clean(older) == rec


def _kw_1579():
    return {
        "watch_id": "tw-0123456789abcdef", "command": "rg", "start_ms": 1_800_000_000_000,
        "end_ms": 1_800_000_000_050, "exit_code": 0, "cause": None, "card": None, "pr": None,
        "bytes_in": None, "bytes_out": None, "desk": "desk", "session": None, "parent_watch_id": None,
        "version": "0.8.23",
    }


def test_a_record_with_both_names_takes_exit_code() -> None:
    """Card 1579: when both are present the office keeps exit_code, in either key order."""
    rec = tw_record.build(**{**_kw_1579(), "exit_code": 4})
    both = {**rec, "exit": 9}
    assert tw_record.clean(both)["exit_code"] == 4
    reordered = {"exit": 9, **{k: v for k, v in rec.items()}}
    assert tw_record.clean(reordered)["exit_code"] == 4
    assert "exit" not in tw_record.clean(both)
