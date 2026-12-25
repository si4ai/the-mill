"""Card 1636: keep a tw end hop that could not reach the link, and replay it on the next connect."""

from __future__ import annotations

import sqlite3
from typing import Any

import agent_coord.client.tw.proc as _proc

# The finished-row key holding an end hop the link did not accept.
UNDELIVERED = "undelivered_exit"

_HOP_KEYS = (
    "watch_id",
    "kind",
    "cause",
    "exit_code",
    "wake",
    "counts",
    "desk",
    "card",
    "ts_ms",
    "parent_watch_id",
    "pr",
    "bytes_in",
    "bytes_out",
    "cmd",
    "record",
)


def _hop(body: dict[str, Any]) -> dict[str, Any]:
    """The end hop without the local frame type."""
    return {key: body[key] for key in _HOP_KEYS if key in body}


def keep_undelivered_exit(desk: str, body: dict[str, Any]) -> None:
    """Queue an exit or crash hop the link did not take, and mark its run for the next connect.

    The hop file outlives the connect that wrote it, and the next link drains it before it
    reconciles. The mark on the run covers a hop file write that failed.
    """
    if body.get("kind") not in ("exit", "crash") or not body.get("watch_id"):
        return
    hop = _hop(body)
    try:
        from agent_coord.client.tw.outbox import Outbox, outbox_path

        box = Outbox(outbox_path(desk))
        try:
            box.add(hop)
        finally:
            box.close()
    except Exception:
        pass
    try:
        runs = _proc._load(desk)
        row = runs.get(str(body["watch_id"]))
        if isinstance(row, dict):
            row[UNDELIVERED] = hop
            _proc._save(desk, runs)
    except OSError:
        pass


def mark_finished(desk: str, watch_id: str, body: dict[str, Any]) -> None:
    """After the finished row is stored: keep the undelivered end hop on it for replay."""
    try:
        runs = _proc._load(desk)
        row = runs.get(watch_id)
        if isinstance(row, dict) and UNDELIVERED not in row:
            row[UNDELIVERED] = _hop(body)
            _proc._save(desk, runs)
    except OSError:
        pass


def _queued_ends(outbox) -> set[str]:
    try:
        with outbox._lock:
            rows = outbox._db.execute(
                "SELECT watch_id FROM hop WHERE kind IN ('exit', 'crash')"
            ).fetchall()
        return {str(row[0]) for row in rows}
    except (sqlite3.Error, AttributeError):
        return set()


def replay_undelivered_exits(desk: str, outbox) -> list[str]:
    """Queue marked end hops that are not already in the hop file. Returns their watch ids.

    The mark stays until settle_delivered_exits sees the hop gone from the hop file.
    """
    runs = _proc._load(desk)
    queued = _queued_ends(outbox)
    replayed: list[str] = []
    for watch_id, row in runs.items():
        if not isinstance(row, dict) or not isinstance(row.get(UNDELIVERED), dict):
            continue
        if watch_id not in queued:
            hop = dict(row[UNDELIVERED])
            hop["watch_id"] = watch_id
            try:
                outbox.add(hop)
            except Exception:
                continue
        replayed.append(watch_id)
    return replayed


def settle_delivered_exits(desk: str, outbox) -> None:
    """Clear the mark of a kept end hop that the hop file no longer holds (the office accepted it)."""
    runs = _proc._load(desk)
    queued = _queued_ends(outbox)
    changed = False
    for watch_id, row in runs.items():
        if isinstance(row, dict) and UNDELIVERED in row and watch_id not in queued:
            row.pop(UNDELIVERED, None)
            changed = True
    if changed:
        _proc._save(desk, runs)


def undelivered_exit_ids(desk: str, outbox) -> list[str]:
    """Runs whose kept end hop is still queued and not yet accepted by the office.

    The reconcile list names them as live, so the office does not close them as
    reconcile before their own exit or crash hop is sent. Only marked runs count:
    a ghost's lost crash is queued by reconcile itself and must not be listed live.
    """
    queued = _queued_ends(outbox)
    ids = [
        watch_id
        for watch_id, row in _proc._load(desk).items()
        if isinstance(row, dict) and isinstance(row.get(UNDELIVERED), dict) and watch_id in queued
    ]
    return sorted(ids)
