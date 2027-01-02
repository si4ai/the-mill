# -*- coding: utf-8 -*-
"""Card 1636: live connect + tw + office. Reconcile must not close a run that is still going
or whose real exit is waiting in the hop file.

The reconcile list is made when the tw link opens, before the connect sits. A tw run started
in that gap (connect -- CMD starts once the link serves) was missing from the stale list, so
the office closed it as failed, cause reconcile, exit_code null. A later real exit, including
one kept while the link was cut and replayed on reconnect, was then ignored as a late hop.
"""
from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.sql

ROOT = Path(__file__).resolve().parents[2]
DESK = "twlive"
TOKEN = "tw-live-1636-token"
WATCH = re.compile(r"^(tw-[0-9a-f]{16}) pid=", re.M)


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture
def office(cn, tmp_path):
    from agent_coord.server.records import join
    from agent_coord.client.tokens import token_hash

    join.upsert(cn, "probe", DESK, "", token_hash(TOKEN))
    cn.commit()
    home = tmp_path / "home"
    (home / "session").mkdir(parents=True)
    tok = home / "session" / (DESK + ".token")
    tok.write_text(TOKEN + "\n", encoding="utf-8")
    port = _free_port()
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    env["AGENT_COORD_DATABASE"] = os.environ["AGENT_COORD_DATABASE"]
    server = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "tests.server.tw_live_office_1636:app",
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=str(ROOT), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
    )
    url = "http://127.0.0.1:%d" % port
    deadline = time.time() + 30
    while time.time() < deadline:
        if server.poll() is not None:
            pytest.fail("office exited: %s" % server.stderr.read().decode()[-800:])
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                break
        except OSError:
            time.sleep(0.1)
    client_env = env.copy()
    client_env["AGENT_COORD_MILL_HOME"] = str(home)
    client_env["AGENT_COORD_MILL_URL"] = url
    client_env.pop("MILL_LEASE", None)
    bindir = tmp_path / "bin"
    bindir.mkdir()
    tw = bindir / "tw"
    tw.write_text(
        "#!" + sys.executable + "\nimport sys\nfrom agent_coord.client.tw.cli import main\nsys.exit(main())\n",
        encoding="utf-8",
    )
    tw.chmod(0o755)
    # Started as `python <dir>/tw`, not by name: Windows cannot start a shebang script,
    # and the path still ends in /tw, which is how a live tw process is recognized.
    box = {"env": client_env, "home": home, "procs": [], "tw": [sys.executable, str(tw)]}
    try:
        yield box
    finally:
        for p in box["procs"]:
            if p.poll() is None:
                p.kill()
        server.terminate()
        try:
            server.wait(5)
        except subprocess.TimeoutExpired:
            server.kill()


def _connect(box, args, log: Path) -> subprocess.Popen:
    out = open(log, "wb")
    p = subprocess.Popen(
        [sys.executable, "-m", "agent_coord", "connect", DESK, "--", *args],
        cwd=str(ROOT), env=box["env"], stdout=out, stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL, start_new_session=True,
    )
    box["procs"].append(p)
    return p


def _mill(box, args) -> dict:
    got = subprocess.run(
        [sys.executable, "-m", "agent_coord", *args],
        cwd=str(ROOT), env=box["env"], capture_output=True, text=True, timeout=60,
    )
    for line in (got.stdout + "\n" + got.stderr).splitlines():
        line = line.strip()
        if line.startswith("{") and '"result"' in line:
            return json.loads(line)
    raise AssertionError("no result: %s %s" % (got.stdout[-500:], got.stderr[-500:]))


def _wait_text(path: Path, needle: str, seconds: float = 20) -> str:
    deadline = time.time() + seconds
    while time.time() < deadline:
        text = path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""
        if needle in text:
            return text
        time.sleep(0.05)
    raise AssertionError("no %r in %s: %s" % (needle, path.name, text[-800:]))


def _watch(path: Path) -> str:
    text = _wait_text(path, " pid=")
    found = WATCH.search(text)
    assert found, text
    return found.group(1)


def _run(box, watch_id: str) -> dict:
    reply = _mill(box, ["connected", "--run", watch_id])
    return reply["result"]["runs"][0]


def _wait_finished(box, log: Path, watch_id: str, undelivered: bool = False, seconds: float = 20) -> dict:
    # tw prints its record before its cleanup stores the final run row.
    _wait_text(log, "tw-record", seconds)
    path = box["home"] / "session" / (DESK + ".tw.runs.json")
    deadline = time.monotonic() + seconds
    row: dict = {}
    while True:
        try:
            runs = json.loads(path.read_text(encoding="utf-8"))
            row = runs.get(watch_id, {})
        except (FileNotFoundError, PermissionError, json.JSONDecodeError):
            row = {}
        if row.get("state") == "finished" and (not undelivered or "undelivered_exit" in row):
            return row
        if time.monotonic() >= deadline:
            raise AssertionError("run %s did not store its finished state: %r" % (watch_id, row))
        time.sleep(0.05)


# A connect that sits for a while, portable (Windows has no sleep command).
SIT = [sys.executable, "-c", "import time; time.sleep(60)"]

GATE_CMD = (
    "import os,sys,time\n"
    "while not os.path.exists(sys.argv[1]): time.sleep(0.05)\n"
)


def test_early_tw_run_is_not_closed_by_reconcile(office, tmp_path) -> None:
    log = tmp_path / "early.log"
    connect = _connect(office, [*office["tw"], sys.executable, "-c", "import time; time.sleep(6)"], log)
    watch_id = _watch(log)
    time.sleep(3)
    # The run is still going: it must still be live on the office.
    live = _mill(office, ["connected"])
    rows = [r for r in live["result"] if r.get("owner") == DESK]
    assert rows and rows[0]["n"] >= 1, live
    _wait_finished(office, log, watch_id)
    # The next connect can only sit after the first connect releases its seat.
    assert connect.wait(timeout=20) == 0, log.read_text(encoding="utf-8", errors="replace")
    _connect(office, SIT, tmp_path / "early-re.log")
    _wait_text(tmp_path / "early-re.log", '"ready": true', 20)
    row = _run(office, watch_id)
    assert row["ended_by"] == "finished", row
    assert row["exit_code"] == 0, row
    assert row["cause"] is None, row


def test_exit_after_connect_sigkill_is_recorded_on_reconnect(office, tmp_path) -> None:
    gate = tmp_path / "gate"
    log = tmp_path / "cut.log"
    connect = _connect(
        office,
        [*office["tw"], sys.executable, "-c", GATE_CMD, str(gate)],
        log,
    )
    watch_id = _watch(log)
    time.sleep(2)
    connect.kill()  # SIGKILL on POSIX, TerminateProcess on Windows
    connect.wait(5)
    time.sleep(0.5)
    gate.write_text("go")
    finished = _wait_finished(office, log, watch_id, undelivered=True)
    assert "undelivered_exit" in finished, finished
    _connect(office, SIT, tmp_path / "re.log")
    _wait_text(tmp_path / "re.log", '"ready": true', 20)
    deadline = time.time() + 15
    row = {}
    while time.time() < deadline:
        row = _run(office, watch_id)
        if row.get("ended_by") is not None:
            break
        time.sleep(0.3)
    assert row["ended_by"] == "finished", row
    assert row["exit_code"] == 0, row
    assert row["cause"] is None, row
