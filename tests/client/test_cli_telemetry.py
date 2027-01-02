"""local CLI telemetry: destinations, schema, privacy, and fail-open behavior."""
from __future__ import annotations

import importlib
import io
import json
import os
import socket
import stat
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_coord import __version__
from agent_coord.cli import telemetry

cli = importlib.import_module("agent_coord.__main__")
ROOT = Path(__file__).resolve().parents[2]
FIELDS = {
    "ts", "tool", "tool_version", "cmd", "exit_code", "duration_ms",
    "shown_bytes", "raw_bytes", "agent", "host",
}


@pytest.fixture
def env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    values = {
        "HOME": str(home),
        "USERPROFILE": str(home),
        "XDG_STATE_HOME": str(tmp_path / "state"),
        "LOCALAPPDATA": str(tmp_path / "state"),
        "AGENT_COORD_MILL_HOME": str(home / "mill"),
        "AGENT_COORD_HC_SHADOW": "off",
    }
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    for key in ("AED_TELEMETRY_PATH", "AED_AGENT", "MILL_DESK"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.chdir(ROOT)
    inherited = {
        k: os.environ[k]
        for k in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR", "COMSPEC", "PATHEXT")
        if k in os.environ
    }
    return {**inherited, **values, "PYTHONPATH": str(ROOT), "PYTHONIOENCODING": "utf-8"}


def run(env, *args, **changes):
    e = dict(env)
    for key, value in changes.items():
        if value is None:
            e.pop(key, None)
        else:
            e[key] = str(value)
    return subprocess.run(
        [sys.executable, "-m", "agent_coord", *args],
        cwd=ROOT, env=e, input=b"", capture_output=True, timeout=60,
    )


def events(path):
    data = Path(path).read_bytes()
    assert data and data.endswith(b"\n")
    assert b"\r" not in data
    rows = [json.loads(line) for line in data.decode("utf-8").splitlines()]
    for row in rows:
        assert set(row) == FIELDS
        assert isinstance(row["ts"], str) and row["ts"].endswith("Z")
        ts = datetime.fromisoformat(row["ts"][:-1] + "+00:00")
        assert ts.utcoffset().total_seconds() == 0
        assert abs((datetime.now(timezone.utc) - ts).total_seconds()) < 300
        assert row["tool"] == "mill"
        assert row["tool_version"] == __version__
        assert isinstance(row["cmd"], str)
        assert row["cmd"] == "mill" or row["cmd"].startswith("mill ")
        assert type(row["exit_code"]) is int
        assert type(row["duration_ms"]) is float and row["duration_ms"] >= 0
        assert row["duration_ms"] == round(row["duration_ms"], 2)
        assert type(row["shown_bytes"]) is int and row["shown_bytes"] >= 0
        assert type(row["raw_bytes"]) is int and row["raw_bytes"] == row["shown_bytes"]
        assert isinstance(row["agent"], str)
        assert row["host"] == socket.gethostname()
    return rows


def default(tmp_path):
    return tmp_path / "state" / "aed" / "telemetry.jsonl"


def invoke(args):
    try:
        return cli.main(args)
    except SystemExit as exc:
        return 0 if exc.code is None else exc.code


@pytest.mark.parametrize("value", [None, ""])
def test_default_path_appends_one_event_per_invocation(tmp_path, env, value):
    assert not default(tmp_path).parent.exists()
    first = run(env, "help", "todo", AED_TELEMETRY_PATH=value)
    second = run(env, "--version", AED_TELEMETRY_PATH=value)
    third = run(env, "pair", "--list", AED_TELEMETRY_PATH=value)
    assert first.returncode == second.returncode == 0, (first.stderr, second.stderr)
    assert third.returncode == 1
    rows = events(default(tmp_path))
    assert [r["cmd"] for r in rows] == ["mill help", "mill", "mill pair"]
    assert [r["exit_code"] for r in rows] == [0, 0, 1]
    assert [r["shown_bytes"] for r in rows] == [
        len(first.stdout), len(second.stdout), len(third.stdout)
    ]
    assert all(r["shown_bytes"] > 0 for r in rows)
    assert rows[0]["agent"] == ""


@pytest.mark.parametrize("platform", ["posix", "nt"])
def test_platform_default_and_fallback_paths(tmp_path, env, monkeypatch, platform):
    fake = SimpleNamespace(**{name: getattr(os, name) for name in ("environ", "pathsep", "path")})
    fake.name = platform
    monkeypatch.setattr(telemetry, "os", fake)
    key = "LOCALAPPDATA" if platform == "nt" else "XDG_STATE_HOME"
    assert telemetry.telemetry_path() == default(tmp_path)
    monkeypatch.setenv(key, "")
    fallback = Path(env["HOME"]) / ".local" / "state" / "aed" / "telemetry.jsonl"
    assert telemetry.telemetry_path() == fallback
    monkeypatch.delenv(key)
    assert telemetry.telemetry_path() == fallback


@pytest.mark.parametrize(
    "value", ["off", "0", "false", "none", "OFF", "False", "NONE", "  oFf  ", "\t0\n"]
)
def test_opt_out_writes_nothing_and_preserves_stdout(tmp_path, env, monkeypatch, value):
    monkeypatch.setenv("AED_TELEMETRY_PATH", value)
    seen = []
    out = io.StringIO()

    @telemetry.recorded
    def command(argv=None):
        seen.append(sys.stdout)
        print("output")
        return 0

    with monkeypatch.context() as m:
        m.setattr(sys, "stdout", out)
        assert command([]) == 0
        assert sys.stdout is out
    assert seen == [out]
    assert not default(tmp_path).parent.exists()


@pytest.mark.parametrize("value", ["off", "0", "FALSE", "None"])
def test_subprocess_opt_out_creates_no_directory(tmp_path, env, value):
    result = run(env, "--version", AED_TELEMETRY_PATH=value)
    assert result.returncode == 0
    assert not default(tmp_path).parent.exists()


def test_custom_path_override_creates_parent_and_appends(tmp_path, env):
    custom = tmp_path / "nested" / "custom" / "events.jsonl"
    for _ in range(2):
        assert run(env, "--version", AED_TELEMETRY_PATH=custom).returncode == 0
    assert len(events(custom)) == 2
    assert not default(tmp_path).parent.exists()


@pytest.mark.skipif(os.name == "nt", reason="file mode bits differ on this platform")
@pytest.mark.parametrize("custom", [False, True])
def test_new_telemetry_file_has_private_permissions(tmp_path, env, custom):
    path = tmp_path / "nested" / "events.jsonl" if custom else default(tmp_path)
    assert not path.exists()
    previous = os.umask(0)
    try:
        if custom:
            result = run(env, "--version", AED_TELEMETRY_PATH=path)
        else:
            result = run(env, "--version")
    finally:
        os.umask(previous)
    assert result.returncode == 0, result.stderr
    assert len(events(path)) == 1
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_override_uses_first_nonempty_entry_and_expands_home(tmp_path, env):
    second = tmp_path / "second.jsonl"
    value = os.pathsep.join(["", "~/first.jsonl", str(second)])
    assert run(env, "--version", AED_TELEMETRY_PATH=value).returncode == 0
    assert len(events(Path(env["HOME"]) / "first.jsonl")) == 1
    assert not second.exists()
    assert not default(tmp_path).parent.exists()


@pytest.mark.parametrize(
    "agent,desk,expected",
    [
        ("builder", "validator", "builder"),
        ("", "validator", "validator"),
        (None, "validator", "validator"),
        (None, None, ""),
        ("builder-\u03b1", None, "builder-\u03b1"),
    ],
)
def test_agent_selection_and_utf8(tmp_path, env, agent, desk, expected):
    assert run(env, "--version", AED_AGENT=agent, MILL_DESK=desk).returncode == 0
    assert events(default(tmp_path))[0]["agent"] == expected
    if agent and not agent.isascii():
        assert agent.encode("utf-8") in default(tmp_path).read_bytes()


@pytest.mark.parametrize(
    "args,cmd,code",
    [
        (["todo", "--help"], "mill todo", 0),
        (["--office", "send", "todo", "--help"], "mill todo", 0),
        (["--office=send", "inbox", "--help"], "mill inbox", 0),
        (["--format", "json", "mail-thread", "--help"], "mill mail-thread", 0),
        (["--agent", "todo", "--help"], "mill todo", 0),
        (["--", "todo", "--help"], "mill todo", None),
        (["private-unknown-command"], "mill", 2),
        (["todo", "--private-unknown-flag"], "mill todo", 2),
        (["connect"], "mill connect", 1),
        ([], "mill", 2),
    ],
)
def test_command_names_and_exit_codes(tmp_path, env, args, cmd, code):
    result = run(env, *args)
    rows = events(default(tmp_path))
    assert len(rows) == 1
    assert rows[0]["cmd"] == cmd
    assert rows[0]["exit_code"] == result.returncode
    if code is not None:
        assert result.returncode == code, result.stderr
    if cmd == "mill connect":
        assert rows[0]["shown_bytes"] == rows[0]["raw_bytes"] == 0


@pytest.mark.parametrize("command", ["send", "reply", "todo"])
def test_no_arguments_mail_bodies_or_secrets_are_recorded(tmp_path, env, monkeypatch, capsys, command):
    secret = "private-token-value-for-test"
    body = tmp_path / "private-mail-body.txt"
    body.write_text("private mail contents " + secret, encoding="utf-8")
    monkeypatch.setenv("MILL_TOKEN", secret)
    seen = []

    def dispatch(args, p, *rest):
        seen.append(args.cmd)
        print(secret)
        return 0

    for name in (
        "run_setup_commands", "run_pair_route", "run_connect",
        "run_wall_score", "run_desk_commands",
    ):
        if name == "run_desk_commands":
            monkeypatch.setattr(cli, name, dispatch)
        else:
            monkeypatch.setattr(cli, name, lambda *a, **k: None)

    if command == "send":
        args = ["send", "desk", secret, "--body-file", str(body)]
    elif command == "reply":
        args = ["reply", "123", "--body-file", str(body)]
    else:
        args = ["todo", secret, "--find", secret]
    code = invoke(args)
    assert code == 0, capsys.readouterr()
    assert seen == [command]
    data = default(tmp_path).read_text(encoding="utf-8")
    assert events(default(tmp_path))[0]["cmd"] == "mill " + command
    for private in (secret, str(body), body.name, "private mail contents", "--body-file", "--find"):
        assert private not in data
    assert secret in capsys.readouterr().out

    failed = run(env, command, secret, "--body", secret)
    assert failed.returncode != 0
    failed_unknown = run(env, secret)
    assert failed_unknown.returncode == 2
    assert secret not in default(tmp_path).read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "args",
    [["--help"], ["todo", "--help"], ["send", "--help"], ["connect", "--help"], ["help", "todo"]],
)
def test_help_does_not_mention_cli_telemetry(env, args):
    result = run(env, *args)
    assert result.returncode == 0
    text = (result.stdout + result.stderr).decode("utf-8")
    assert "AED_TELEMETRY_PATH" not in text
    assert "AED_AGENT" not in text
    assert "telemetry.jsonl" not in text
    assert "--telemetry" not in text


@pytest.mark.parametrize("kind", ["blocked-parent", "directory", "readonly"])
def test_write_failure_does_not_change_cli_output(tmp_path, env, kind):
    if kind == "blocked-parent":
        blocker = tmp_path / "blocker"
        blocker.write_text("x", encoding="utf-8")
        path = blocker / "events.jsonl"
    elif kind == "directory":
        path = tmp_path / "directory"
        path.mkdir()
    else:
        parent = tmp_path / "readonly"
        parent.mkdir()
        path = parent / "events.jsonl"
        path.write_text("", encoding="utf-8")
        path.chmod(0o444)
        parent.chmod(0o555)
    try:
        for args in (["--version"], ["pair", "--list"], ["unknown-command"]):
            base = run(env, *args, AED_TELEMETRY_PATH="off")
            failed = run(env, *args, AED_TELEMETRY_PATH=path)
            assert failed.returncode == base.returncode
            if args[0] == "pair" or args[0] == "unknown-command":
                # failure output can contain a new diagnostic id on each run.
                assert bool(failed.stdout) == bool(base.stdout)
            else:
                assert failed.stdout == base.stdout
                assert failed.stderr == base.stderr
            assert b"telemetry" not in failed.stderr.lower()
    finally:
        if kind == "readonly":
            path.parent.chmod(0o755)
            path.chmod(0o644)


@pytest.mark.parametrize("failure", ["telemetry_path", "_open_append", "hostname"])
def test_setup_and_write_failures_are_silent(tmp_path, env, monkeypatch, capsys, failure):
    def fail(*args, **kwargs):
        raise PermissionError("recording unavailable")

    if failure == "hostname":
        monkeypatch.setattr(telemetry.socket, "gethostname", fail)
    else:
        monkeypatch.setattr(telemetry, failure, fail)
    out = sys.stdout
    assert invoke(["--version"]) == 0
    captured = capsys.readouterr()
    assert __version__ in captured.out
    assert "recording unavailable" not in captured.err
    assert sys.stdout is out


@pytest.mark.parametrize(
    "exc,code",
    [
        (SystemExit(0), 0),
        (SystemExit(None), 0),
        (SystemExit(2), 2),
        (SystemExit("failure"), 1),
        (KeyboardInterrupt(), 130),
        (RuntimeError("failure"), 1),
    ],
)
def test_exceptions_propagate_and_stdout_is_restored(tmp_path, env, monkeypatch, exc, code):
    out = io.StringIO()

    @telemetry.recorded
    def command(argv=None):
        print("partial")
        raise exc

    with monkeypatch.context() as m:
        m.setattr(sys, "stdout", out)
        with pytest.raises(type(exc)) as caught:
            command([])
        assert caught.value is exc
        assert sys.stdout is out
    row = events(default(tmp_path))[0]
    assert row["exit_code"] == code
    assert row["shown_bytes"] == len("partial\n")


def test_text_binary_and_writelines_counts(tmp_path, env, monkeypatch):
    raw = io.BytesIO()
    out = io.TextIOWrapper(raw, encoding="utf-8", newline="\n")

    @telemetry.recorded
    def command(argv=None):
        sys.stdout.write("a\u03b1\n")
        sys.stdout.flush()
        sys.stdout.buffer.write(b"123")
        sys.stdout.buffer.writelines([b"45"])
        sys.stdout.writelines(["67", "8"])
        sys.stdout.flush()
        assert sys.stdout.encoding == "utf-8"
        return 0

    with monkeypatch.context() as m:
        m.setattr(sys, "stdout", out)
        assert command([]) == 0
        assert sys.stdout is out
    row = events(default(tmp_path))[0]
    assert row["shown_bytes"] == len(raw.getvalue())
    out.detach()


def test_windows_newline_translation(tmp_path, env, monkeypatch):
    raw = io.BytesIO()
    out = io.TextIOWrapper(raw, encoding="utf-8", newline="\r\n")

    @telemetry.recorded
    def command(argv=None):
        sys.stdout.reconfigure(newline="\r\n")
        sys.stdout.write("a\nb\n")
        sys.stdout.flush()
        return 0

    with monkeypatch.context() as m:
        m.setattr(sys, "stdout", out)
        assert command([]) == 0
        assert sys.stdout is out
    assert events(default(tmp_path))[0]["shown_bytes"] == len(raw.getvalue()) == 6
    out.detach()


@pytest.mark.parametrize("platform", ["native", "nt"])
@pytest.mark.parametrize("newline", [None, "", "\n", "\r", "\r\n"])
@pytest.mark.parametrize("kind", ["seekable", "write-only"])
def test_counts_respect_initial_stream_newline(tmp_path, monkeypatch, platform, newline, kind):
    path = tmp_path / "stdout.bin"
    raw = io.BytesIO() if kind == "seekable" else io.FileIO(path, "wb")
    out = io.TextIOWrapper(raw, encoding="utf-8", newline=newline)
    try:
        out.write("previous")
        counter = telemetry._Counter(out)
        text = "a\u03b1\n"
        rest = ["b\n", "c\r\n"]
        with monkeypatch.context() as m:
            if platform == "nt":
                m.setattr(telemetry, "os", SimpleNamespace(name="nt", linesep="\r\n"))
            counter.write(text)
            counter.writelines(rest)
            counter.buffer.write(b"binary\n")
            out.flush()

            if newline is None:
                line_ending = telemetry.os.linesep
            else:
                line_ending = newline or "\n"
            translated = (text + "".join(rest)).replace("\n", line_ending)
            expected = len(translated.encode("utf-8")) + len(b"binary\n")
            assert counter.shown == expected

        out.detach()
        if kind == "seekable":
            data = raw.getvalue()
            raw.close()
        else:
            raw.close()
            data = path.read_bytes()
        payload = data[len(b"previous"):]
        if platform == "native" or os.name == "nt" or newline is not None:
            assert counter.shown == len(payload)
    finally:
        if not raw.closed:
            out.detach()
            raw.close()


def test_stringio_without_binary_buffer(tmp_path, env, monkeypatch):
    out = io.StringIO()
    seen = []

    @telemetry.recorded
    def command(argv=None):
        seen.append(getattr(sys.stdout, "buffer", None))
        sys.stdout.write("abc")
        return 3

    with monkeypatch.context() as m:
        m.setattr(sys, "stdout", out)
        assert command([]) == 3
        assert sys.stdout is out
    assert seen == [None]
    row = events(default(tmp_path))[0]
    assert (row["shown_bytes"], row["exit_code"]) == (3, 3)


def test_nested_invocations_restore_each_stream(tmp_path, env, monkeypatch):
    out = io.StringIO()

    @telemetry.recorded
    def inner(argv=None):
        sys.stdout.write("inner")
        return 0

    @telemetry.recorded
    def outer(argv=None):
        wrapper = sys.stdout
        sys.stdout.write("a")
        inner([])
        assert sys.stdout is wrapper
        sys.stdout.write("bc")
        return 0

    with monkeypatch.context() as m:
        m.setattr(sys, "stdout", out)
        outer([])
        assert sys.stdout is out
    assert [r["shown_bytes"] for r in events(default(tmp_path))] == [5, 8]


@pytest.mark.parametrize("command", ["connect", "connect-wait", "wall"])
def test_streaming_commands_leave_stdout_unwrapped(tmp_path, env, monkeypatch, command):
    out = io.StringIO()
    seen = []

    @telemetry.recorded
    def stream(argv=None):
        telemetry.identify(cli._build_parser(), [command])
        seen.append(sys.stdout)
        print("stream")
        return 0

    with monkeypatch.context() as m:
        m.setattr(sys, "stdout", out)
        assert stream([]) == 0
        assert sys.stdout is out
    assert seen == [out]
    assert out.getvalue() == "stream\n"
    row = events(default(tmp_path))[0]
    assert row["cmd"] == "mill " + command
    assert row["shown_bytes"] == 0


def test_event_matches_aed_cli_event_schema(tmp_path, env):
    aed = pytest.importorskip("agent_efficiency_dashboard.analysis.cli_telemetry")
    invoke(["--version"])
    invoke(["unknown-command"])
    for row, code in zip(events(default(tmp_path)), [0, 2]):
        record = aed.parse_cli_event_payload(row)
        assert record.id
        assert record.ts == datetime.fromisoformat(row["ts"][:-1] + "+00:00")
        assert record.cmd == row["cmd"]
        assert record.exit_code == code
        assert record.duration_ms == row["duration_ms"]
        assert record.shown_bytes == row["shown_bytes"]
        assert record.raw_bytes == row["raw_bytes"]
        assert record.tool_version == __version__
        assert record.host == socket.gethostname()
