# -*- coding: utf-8 -*-
"""Local hop file for one desk. connect writes it, then sends to the host."""
from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any


def _reject(text: str) -> None:
    """WAL needs a native local disk. Not a 9p mount and not a network share."""
    folded = text.replace("\\", "/")
    if folded.startswith("//") or "/mnt/" in folded:
        raise OSError("hop file must stay on the native local filesystem")


def native_path(path: Path) -> None:
    _reject(str(path))


def _ts_ms(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def outbox_path(desk: str) -> Path:
    from agent_coord.client.tw.link import _desk, pointer_path

    pointer = pointer_path(_desk(desk))
    return pointer.with_name(pointer.name + ".hops.sqlite")


def _parse(row: sqlite3.Row) -> dict[str, Any]:
    item = dict(row)
    raw = item.get("counts")
    if isinstance(raw, str) and raw:
        try:
            item["counts"] = json.loads(raw)
        except ValueError:
            item["counts"] = None
    else:
        item["counts"] = None
    raw = item.get("record")
    item["record"] = None
    if isinstance(raw, str) and raw:
        try:
            got = json.loads(raw)
        except ValueError:
            got = None
        item["record"] = got if isinstance(got, dict) else None
    return item


class Outbox:
    def __init__(self, path: Path) -> None:
        native_path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(path), timeout=5.0, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA busy_timeout=5000")
        self._db.execute(
            """
            CREATE TABLE IF NOT EXISTS hop (
                id INTEGER PRIMARY KEY,
                watch_id TEXT NOT NULL,
                kind TEXT NOT NULL,
                cause TEXT,
                exit_code INTEGER,
                wake INTEGER,
                counts TEXT,
                desk TEXT,
                card INTEGER,
                ts_ms INTEGER,
                parent_watch_id TEXT,
                pr INTEGER,
                bytes_in INTEGER,
                bytes_out INTEGER,
                cmd TEXT,
                wake_lease TEXT,
                record TEXT
            )
            """
        )
        cols = {str(row[1]) for row in self._db.execute("PRAGMA table_info(hop)").fetchall()}
        if "parent_watch_id" not in cols:
            # A hop file from 0.8.16 or older (card 1279).
            self._db.execute("ALTER TABLE hop ADD COLUMN parent_watch_id TEXT")
        for col in ("pr", "bytes_in", "bytes_out"):
            if col not in cols:
                self._db.execute("ALTER TABLE hop ADD COLUMN %s INTEGER" % col)
        if "cmd" not in cols:
            self._db.execute("ALTER TABLE hop ADD COLUMN cmd TEXT")
        if "wake_lease" not in cols:
            # A hop file from 0.8.18 or older (card 1321).
            self._db.execute("ALTER TABLE hop ADD COLUMN wake_lease TEXT")
        if "record" not in cols:
            # A hop file from 0.8.20 or older (card 1502).
            self._db.execute("ALTER TABLE hop ADD COLUMN record TEXT")
        if "tries" not in cols:
            # Card 1575: office refusals of this row, so one bad row cannot hold the queue.
            self._db.execute("ALTER TABLE hop ADD COLUMN tries INTEGER")
        self._db.execute(
            """
            CREATE TABLE IF NOT EXISTS hop_dead (
                id INTEGER PRIMARY KEY,
                hop_id INTEGER,
                watch_id TEXT,
                kind TEXT,
                body TEXT,
                error TEXT,
                dead_ms INTEGER
            )
            """
        )
        self._db.commit()
        self.last_error = ""
        self.requeued = self._requeue_stranded()

    def _requeue_stranded(self) -> int:
        """Card 1575: put back rows an earlier build moved to hop_dead for a transport error.

        0.8.23rc1 counted a bridge close as an office refusal. A row whose recorded reason is not the
        office's own `tw.event:` refusal goes back to the queue (its old id when free), and the
        refusal counts of rows still queued restart, since they may hold the same mistaken counts.
        """
        with self._lock:
            self._db.execute("UPDATE hop SET tries = NULL WHERE tries IS NOT NULL")
            rows = self._db.execute(
                "SELECT id, hop_id, body, error FROM hop_dead WHERE error NOT LIKE ? ORDER BY hop_id, id",
                (OFFICE_REFUSAL_PREFIX + "%",),
            ).fetchall()
            back = 0
            for row in rows:
                try:
                    body = json.loads(row["body"])
                except (TypeError, ValueError):
                    continue
                if not isinstance(body, dict) or not body.get("watch_id"):
                    continue
                body.pop("verb", None)
                if "cmd_word" in body:
                    body["cmd"] = body.pop("cmd_word")
                taken = self._db.execute("SELECT 1 FROM hop WHERE id = ?", (row["hop_id"],)).fetchone()
                self._insert(body, None if taken else row["hop_id"])
                self._db.execute("DELETE FROM hop_dead WHERE id = ?", (row["id"],))
                back += 1
            self._db.commit()
        return back

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def add(self, body: dict[str, Any]) -> int:
        with self._lock:
            row = self._insert(body, None)
            self._db.commit()
            return row

    def _insert(self, body: dict[str, Any], row_id: int | None) -> int:
        """Insert one hop (row_id keeps an old id). The caller holds the lock and commits."""
        counts = body.get("counts")
        from agent_coord.client.tw.protocol import bounded_int, command_text, lease_token

        card = body.get("card")
        if isinstance(card, bool) or not isinstance(card, int):
            card = None
        pr = bounded_int(body.get("pr"), positive=True)
        bytes_in = bounded_int(body.get("bytes_in"))
        bytes_out = bounded_int(body.get("bytes_out"))
        cmd = command_text(body.get("cmd"))
        wake_lease = lease_token(body.get("wake_lease")) if body.get("kind") == "start" else None
        record = body.get("record") if body.get("kind") in ("exit", "crash") else None
        record_json = json.dumps(record, separators=(",", ":")) if isinstance(record, dict) else None
        desk = body.get("desk")
        if not isinstance(desk, str) or not desk.strip():
            desk = None
        parent = body.get("parent_watch_id")
        if not isinstance(parent, str) or not parent.strip():
            parent = None
        cur = self._db.execute(
            """
            INSERT INTO hop (
                id, watch_id, kind, cause, exit_code, wake, counts, desk, card, ts_ms,
                parent_watch_id, pr, bytes_in, bytes_out, cmd, wake_lease, record
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                row_id,
                str(body.get("watch_id") or ""),
                str(body.get("kind") or ""),
                body.get("cause"),
                body.get("exit_code"),
                0 if body.get("wake") is False else None,
                json.dumps(counts) if isinstance(counts, dict) else None,
                desk,
                card,
                _ts_ms(body.get("ts_ms")),
                parent,
                pr,
                bytes_in,
                bytes_out,
                cmd,
                wake_lease,
                record_json,
            ),
        )
        return int(cur.lastrowid or 0)

    def peek(self) -> dict[str, Any] | None:
        with self._lock:
            row = self._db.execute(
                """
                SELECT id, watch_id, kind, cause, exit_code, wake, counts, desk, card, ts_ms,
                       parent_watch_id, pr, bytes_in, bytes_out, cmd, wake_lease, record
                FROM hop ORDER BY id LIMIT 1
                """
            ).fetchone()
        if row is None:
            return None
        return _parse(row)

    def next_row(self, skip: set[str]) -> dict[str, Any] | None:
        with self._lock:
            rows = self._db.execute(
                """
                SELECT id, watch_id, kind, cause, exit_code, wake, counts, desk, card, ts_ms,
                       parent_watch_id, pr, bytes_in, bytes_out, cmd, wake_lease, record
                FROM hop ORDER BY id
                """
            ).fetchall()
        for row in rows:
            item = _parse(row)
            if item["watch_id"] in skip:
                continue
            return item
        return None

    def count(self) -> int:
        with self._lock:
            return int(self._db.execute("SELECT COUNT(*) FROM hop").fetchone()[0])

    def refused(self, row_id: int) -> int:
        """Count one office refusal of this row; returns the refusals so far."""
        with self._lock:
            self._db.execute("UPDATE hop SET tries = COALESCE(tries, 0) + 1 WHERE id = ?", (int(row_id),))
            self._db.commit()
            got = self._db.execute("SELECT tries FROM hop WHERE id = ?", (int(row_id),)).fetchone()
        return int(got[0] or 0) if got else 0

    def quarantine(self, item: dict[str, Any], error: str) -> None:
        """Move a row the office keeps refusing to hop_dead, kept for a later look (card 1575)."""
        import time

        with self._lock:
            self._db.execute(
                "INSERT INTO hop_dead (hop_id, watch_id, kind, body, error, dead_ms) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    int(item["id"]),
                    str(item.get("watch_id") or ""),
                    str(item.get("kind") or ""),
                    json.dumps(_post_body(item), separators=(",", ":"), default=str),
                    error[:400],
                    time.time_ns() // 1_000_000,
                ),
            )
            self._db.execute("DELETE FROM hop WHERE id = ?", (int(item["id"]),))
            self._db.commit()

    def drop(self, row_id: int) -> None:
        with self._lock:
            self._db.execute("DELETE FROM hop WHERE id = ?", (int(row_id),))
            self._db.commit()


def _post_body(item: dict[str, Any]) -> dict[str, Any]:
    body: dict[str, Any] = {
        "verb": "tw.event",
        "watch_id": item["watch_id"],
        "kind": item["kind"],
    }
    if item.get("desk"):
        body["desk"] = item["desk"]
    if item.get("card") is not None:
        body["card"] = item["card"]
    for key in ("pr", "bytes_in", "bytes_out"):
        if item.get(key) is not None:
            body[key] = item[key]
    if isinstance(item.get("cmd"), str) and item["cmd"]:
        # Card 1523: not "cmd": that key is the verb alias in the bridge envelope and is stripped on the way.
        body["cmd_word"] = item["cmd"]
    if isinstance(item.get("wake_lease"), str) and item["wake_lease"]:
        body["wake_lease"] = item["wake_lease"]
    if item.get("parent_watch_id"):
        body["parent_watch_id"] = item["parent_watch_id"]
    if isinstance(item.get("record"), dict):
        body["record"] = item["record"]
    if item.get("kind") == "start" and isinstance(item.get("session"), str) and item["session"]:
        body["session_name"] = item["session"]  # card 1596: not "session", a bridge envelope key
    if item.get("cause"):
        body["cause"] = item["cause"]
    if item.get("exit_code") is not None:
        body["exit_code"] = item["exit_code"]
    if item.get("wake") == 0:
        body["wake"] = False
    if isinstance(item.get("counts"), dict):
        body["counts"] = item["counts"]
    ts_ms = _ts_ms(item.get("ts_ms"))
    if ts_ms is not None:
        body["ts_ms"] = ts_ms
    return body


def _classify(item: dict[str, Any], got: Any) -> str:
    if isinstance(got, dict) and got.get("ok") is True:
        return "ok"
    code = str(got.get("code") or "") if isinstance(got, dict) else ""
    msg = str(got.get("msg") or "") if isinstance(got, dict) else ""
    if code == "cap" and str(item.get("kind") or "") == "start":
        return "skip"
    if code == "cap":
        return "cap"
    if code == "busy" or "busy" in msg.casefold() or "slow" in msg.casefold():
        return "busy"
    return "down"


# Card 1575: the office refused the same row this many times; it moves to hop_dead and the rest go on.
REFUSALS_BEFORE_QUARANTINE = 3


# Card 1575: the office's own validation refusals of a tw hop start with this. Nothing else is a refusal.
OFFICE_REFUSAL_PREFIX = "tw.event:"


def _refusal(got: Any) -> str:
    """The office's reason when its handler rejected this hop as invalid; "" for anything else.

    Only the office's own `tw.event:` refusal counts. A bridge error (`ws rpc: sitting socket closed`,
    `ws rpc: no reply in 30s`), a timeout, a transient book error, busy or cap says nothing about the
    row, so the row stays queued and is retried (a 3 s blip once moved 6 of 20 rows to hop_dead).
    """
    if not isinstance(got, dict) or got.get("ok") is True:
        return ""
    text = " ".join(str(got.get("error") or got.get("msg") or "").split())
    return text if text.startswith(OFFICE_REFUSAL_PREFIX) else ""


def _post(call, item: dict[str, Any]) -> Any:
    """One hop through call. A sender that raises the office's own refusal (mill_http_call does) answers as
    the reply dict the link's own sender returns, so it counts as a refusal and not as a transport error."""
    try:
        return call(_post_body(item))
    except Exception as exc:
        text = " ".join(str(exc).split())
        if text.startswith(OFFICE_REFUSAL_PREFIX):
            return {"ok": False, "error": text}
        raise


def _settle_refusal(box: Outbox, item: dict[str, Any], got: Any, note) -> bool:
    """True when the refused row was quarantined, so the caller may go on to the next row."""
    why = _refusal(got)
    if not why:
        return False
    box.last_error = "office refused hop %s: %s" % (item["id"], why)
    if box.refused(int(item["id"])) < REFUSALS_BEFORE_QUARANTINE:
        return False
    box.quarantine(item, why)
    if note is not None:
        note(
            "tw hop %s (%s %s) refused %d times by the office, moved to hop_dead: %s"
            % (item["id"], item.get("watch_id"), item.get("kind"), REFUSALS_BEFORE_QUARANTINE, why[:200])
        )
    return True


def send_pending(box: Outbox, call, note=None) -> str:
    """Send one row. ok deletes it. A capped start is skipped for this pass.

    busy or a transport error keeps the row; box.last_error says why. A row the office
    refuses REFUSALS_BEFORE_QUARANTINE times moves to hop_dead (card 1575). The local id is not sent.
    """
    skipped: set[str] = set()
    while True:
        item = box.next_row(skipped)
        if item is None:
            return "cap" if skipped else "empty"
        try:
            got = _post(call, item)
        except Exception as exc:
            box.last_error = " ".join(str(exc).split())[:300] or type(exc).__name__
            return "down"
        status = _classify(item, got)
        if status == "ok":
            box.drop(int(item["id"]))
            box.last_error = ""
            return "ok"
        if status == "skip":
            skipped.add(str(item.get("watch_id") or ""))
            continue
        if _settle_refusal(box, item, got, note):
            continue
        if not _refusal(got):
            box.last_error = "office answered %s" % status
        return status


def post_through(box: Outbox, call, row_id: int, note=None) -> tuple[str, Any]:
    """Post queued hops until row_id is accepted. The second value is that reply.

    A not-ok post stops and keeps every unsent row, including row_id.
    A capped start ahead of row_id is skipped for this pass, as send_pending does.
    """
    skipped: set[str] = set()
    while True:
        item = box.next_row(skipped)
        if item is None:
            return ("cap" if skipped else "empty"), None
        try:
            got = _post(call, item)
        except Exception as exc:
            box.last_error = " ".join(str(exc).split())[:300] or type(exc).__name__
            return "down", None
        status = _classify(item, got)
        if status == "ok":
            box.drop(int(item["id"]))
            if int(item["id"]) == int(row_id):
                return "ok", got
            continue
        if status == "skip":
            if int(item["id"]) == int(row_id):
                return "cap", None
            skipped.add(str(item.get("watch_id") or ""))
            continue
        if _settle_refusal(box, item, got, note):
            if int(item["id"]) == int(row_id):
                return "dead", None
            continue
        return status, None
