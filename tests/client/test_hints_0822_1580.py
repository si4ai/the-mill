"""Cards 1579 and 1580: wording found by the 0.8.22 remeasure on the cloud office."""
from __future__ import annotations

import json
import re
from pathlib import Path

from agent_coord.client import fail_out

ROOT = Path(__file__).resolve().parents[2]


def test_the_transport_next_step_names_mill_pair() -> None:
    """3.3: a sitting connect may be up in another shell; the hint says how to share it."""
    text = fail_out._CODES["transport"][2]
    assert "mill pair LABEL" in text and "mill pair --redeem CODE" in text
    assert len(text) <= fail_out._CAP


def test_install_sql_with_no_book_prints_one_clean_line(monkeypatch, capsys) -> None:
    """3.4: a client box has no book; no driver traceback."""
    import agent_coord.__main__ as entry
    import agent_coord.server.records.db as db

    def refuse():
        raise ConnectionRefusedError("Can't connect to MySQL server on '127.0.0.1:3306' (111)")

    monkeypatch.setattr(db, "connect", refuse)
    code = entry.main(["install", "sql", "--dry-run"])
    out = capsys.readouterr()
    assert code == 1
    assert "Traceback" not in out.out + out.err
    row = json.loads(out.out)
    assert row["ok"] is False and row["error"].startswith("install sql: no office book reachable")
    assert row["next"] == ["install sql is a host command; run it on the office host"]


def test_tw_start_line_labels_the_pid_and_log() -> None:
    """Small item: the bare pid read like a --history run number."""
    proc_files = sorted((ROOT / "agent_coord/client/tw/proc").glob("*.py"))
    assert proc_files
    src = "\n".join(p.read_text(encoding="utf-8") for p in proc_files)
    assert '"%s pid=%s log=%s" % (watch_id, os.getpid(), target)' in src


def test_connect_session_failure_line_has_the_mill_prefix() -> None:
    src = (ROOT / "agent_coord/client/seat/session.py").read_text(encoding="utf-8")
    assert re.search(r'"error": "mill: connect: the session did not come up; CMD not started"', src)
