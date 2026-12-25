"""Run listing, ghost reconciliation, stopping, and status queries."""

from __future__ import annotations

import os
import time
from typing import Any
from agent_coord.client.tw.link import _desk

import agent_coord.client.tw.proc as _proc


def _reclaim_lost(desk: str) -> None:
    """Drop a row whose wrapper is already gone. connect records the crash."""
    runs = _proc._load(desk)
    if not runs:
        return
    kept: dict[str, dict[str, Any]] = {}
    changed = False
    for watch_id, row in runs.items():
        if not isinstance(row, dict):
            changed = True
            continue
        if row.get("state") == "finished":
            kept[watch_id] = row
            continue
        tw_pid = int(row.get("tw_pid") or 0)
        if tw_pid and not _proc._alive(tw_pid):
            if row.get("start") and row.get("exit_code") is None:
                kept[watch_id] = row
                continue
            changed = True
            continue
        kept[watch_id] = row
    if changed:
        _proc._save(desk, kept)

def list_runs(desk: str) -> list[dict[str, Any]]:
    _proc._reclaim_lost(desk)
    runs = _proc._load(desk)
    kept: dict[str, dict[str, Any]] = {}
    rows: list[dict[str, Any]] = []
    for watch_id, row in runs.items():
        if not isinstance(row, dict):
            continue
        pid = int(row.get("pid") or 0)
        finished = row.get("state") == "finished"
        if not finished and not _proc._alive(pid):
            if row.get("start") and row.get("exit_code") is None:
                kept[watch_id] = row
            continue
        kept[watch_id] = row
        item: dict[str, Any] = {
            "watch_id": watch_id,
            "pid": pid,
            "argv": list(row.get("argv") or []),
        }
        if finished:
            item["exit_code"] = row.get("exit_code")
        rows.append(item)
    if kept != runs:
        _proc._save(desk, kept)
    return rows

def running_runs(desk: str) -> list[dict[str, Any]]:
    """Runs still going. The pid here is tw's pid, the one a stop would signal."""
    stored = _proc._load(desk)
    rows: list[dict[str, Any]] = []
    for row in _proc.list_runs(desk):
        if row.get("exit_code") is not None:
            continue
        full = stored.get(row["watch_id"])
        if not isinstance(full, dict):
            continue
        rows.append(
            {
                "watch_id": row["watch_id"],
                "tw_pid": int(full.get("tw_pid") or 0),
                "command": list(full.get("argv") or row.get("argv") or []),
                "start": str(full.get("start") or ""),
                "log": str(full.get("log") or ""),
            }
        )
    return rows

def stop_run(desk: str, watch_id: str) -> int:
    wid = str(watch_id or "").strip()
    runs = _proc._load(desk)
    row = runs.get(wid)
    if not isinstance(row, dict):
        return 1
    if row.get("state") == "finished":
        return 0
    row["stop"] = True
    runs[wid] = row
    _proc._save(desk, runs)
    pid = int(row.get("pid") or 0)
    deadline = time.time() + 5.0
    while time.time() < deadline:
        if not _proc._alive(pid):
            return 0
        time.sleep(0.05)
    if _proc._alive(pid):
        _proc._end(pid)
    deadline = time.time() + 2.0
    while time.time() < deadline:
        if not _proc._alive(pid):
            return 0
        time.sleep(0.05)
    return 1

def _pending(conn: Any) -> bool:
    if os.name == "nt":
        import ctypes
        import msvcrt
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        avail = wintypes.DWORD()
        handle = msvcrt.get_osfhandle(conn.fileno())
        ok = kernel.PeekNamedPipe(handle, None, 0, None, ctypes.byref(avail), None)
        return bool(ok) and avail.value > 0
    import select

    readable, _, _ = select.select([conn], [], [], 0)
    return bool(readable)

def reconcile_ghosts(desk: str, outbox) -> list[str]:
    """A started run with no exit whose tw pid is gone or reused.

    Records a lost crash on the run and in the hop file. Returns watch ids
    that are still live. The host list stays unsent until its call is named.
    """
    runs = _proc._load(desk)
    now = _proc._ts_ms()
    live: list[str] = []
    changed = False
    for watch_id, row in list(runs.items()):
        if not isinstance(row, dict):
            continue
        if row.get("state") == "finished" or row.get("exit_code") is not None:
            continue
        if not row.get("start") or row.get("reconciled"):
            continue
        tw_pid = int(row.get("tw_pid") or 0)
        if _proc._still_tw(tw_pid):
            live.append(watch_id)
            continue
        body = {
            "watch_id": watch_id,
            "kind": "crash",
            "cause": "lost",
            "exit_code": 1,
            "ts_ms": now,
        }
        try:
            outbox.add(body)
        except OSError:
            continue
        fresh = dict(row)
        fresh["state"] = "finished"
        fresh["exit_code"] = 1
        fresh["cause"] = "lost"
        fresh["ts_ms"] = now
        fresh["reconciled"] = True
        fresh["tw_pid"] = 0
        runs.pop(watch_id, None)
        runs[watch_id] = fresh
        changed = True
    if changed:
        finished = [
            key
            for key, item in runs.items()
            if isinstance(item, dict) and item.get("state") == "finished"
        ]
        for key in finished[:-20]:
            runs.pop(key, None)
        _proc._save(desk, runs)
    return live

def _live_snapshot(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "watch_id": row["watch_id"],
        "pid": int(row["pid"]),
        "kind": "",
        "exit_code": None,
        "stdout_bytes": 0,
        "stderr_bytes": 0,
        "log": False,
        "sample": {},
    }

def _local_status(desk: str, watch_id: str | None) -> dict[str, Any] | None:
    """A live local run. Byte counts stay on the sit link."""
    rows: list[dict[str, Any]] = []
    for row in _proc.list_runs(desk):
        if watch_id and row["watch_id"] != watch_id:
            continue
        if row.get("exit_code") is not None:
            rows.append(
                {
                    "watch_id": row["watch_id"],
                    "pid": int(row["pid"]),
                    "kind": "exit",
                    "exit_code": row["exit_code"],
                    "stdout_bytes": 0,
                    "stderr_bytes": 0,
                    "log": False,
                    "sample": {},
                }
            )
            continue
        rows.append(_proc._live_snapshot(row))
    if watch_id:
        if not rows:
            return None
        out: dict[str, Any] = {
            "type": "reply",
            "ok": True,
            "msg": "status",
            "watch_id": watch_id,
        }
        out["snapshot"] = rows[0]
        return out
    if not rows:
        return None
    return {"type": "reply", "ok": True, "msg": "status", "snapshot": rows}

def _status_miss(reply: Any) -> bool:
    if not isinstance(reply, dict) or reply.get("ok") is True:
        return False
    return str(reply.get("msg") or "") in ("missing", "down")

def query_status(desk: str, watch_id: str | None = None) -> dict[str, Any]:
    who = _desk(desk)
    local = _proc._local_status(who, watch_id)
    try:
        session = _proc.open_session(who)
    except OSError:
        if local is not None:
            return local
        return {"type": "reply", "ok": False, "msg": "down"}
    try:
        msg: dict[str, Any] = {"type": "status"}
        if watch_id:
            msg["watch_id"] = watch_id
        reply = session.request(msg)
        if _proc._status_miss(reply) and local is not None:
            return local
        return reply if isinstance(reply, dict) else {"type": "reply", "ok": False, "msg": "bad"}
    except OSError:
        if local is not None:
            return local
        return {"type": "reply", "ok": False, "msg": "down"}
    finally:
        session.close()
