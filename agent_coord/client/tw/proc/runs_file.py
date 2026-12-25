"""Local tw run-table persistence and log paths."""

from __future__ import annotations

import datetime
import json
import time
from pathlib import Path
from typing import Any
from agent_coord.client.tw.link import _desk, pointer_path

import agent_coord.client.tw.proc as _proc


def runs_path(desk: str):
    pointer = pointer_path(_desk(desk))
    return pointer.with_name(pointer.name + ".runs.json")

def _ts_ms() -> int:
    return time.time_ns() // 1_000_000

def _iso(ms: int) -> str:
    return datetime.datetime.fromtimestamp(
        ms / 1000.0, datetime.timezone.utc
    ).strftime("%Y-%m-%dT%H:%M:%SZ")

def log_file(desk: str, watch_id: str) -> Path:
    pointer = pointer_path(_desk(desk))
    return pointer.with_name(pointer.name + "." + watch_id + ".log")

def _load(desk: str) -> dict[str, dict[str, Any]]:
    path = _proc.runs_path(desk)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return raw

def _save(desk: str, runs: dict[str, dict[str, Any]]) -> None:
    path = _proc.runs_path(desk)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(runs), encoding="utf-8")
    tmp.replace(path)

def _flagged(desk: str, watch_id: str) -> bool:
    row = _proc._load(desk).get(watch_id)
    return isinstance(row, dict) and bool(row.get("stop"))

def _drop(desk: str, watch_id: str) -> None:
    runs = _proc._load(desk)
    if watch_id in runs:
        runs.pop(watch_id, None)
        _proc._save(desk, runs)

def _store_finished(desk: str, watch_id: str, row: dict[str, Any]) -> None:
    """Keep a finished run so a later list can show its exit."""
    runs = _proc._load(desk)
    runs.pop(watch_id, None)
    runs[watch_id] = row
    finished = [
        key
        for key, item in runs.items()
        if isinstance(item, dict) and item.get("state") == "finished"
    ]
    for key in finished[:-20]:
        runs.pop(key, None)
    _proc._save(desk, runs)
