"""Perf log tail parser for slowest-command glance diagnostics."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

import agent_coord.server.glance as _glance


_COMMAND_LINE = re.compile(r"(?:^|\s)op=(?:verb|api\.mill\.([^\s]+))(?:\s|$)")


_COMMAND_MS = re.compile(r"(?:^|\s)ms=([0-9.]+)(?:\s|$)")


_COMMAND_NAME = re.compile(r"(?:^|\s)verb=([^\s]+)")


_COMMAND_DESK = re.compile(r"(?:^|\s)(?:desk|owner)=([^\s]+)")


_COMMAND_OK = re.compile(r"(?:^|\s)ok=([01])(?:\s|$)")


_COMMAND_STATUS = re.compile(r"(?:^|\s)status=(\d{3})(?:\s|$)")


_COMMAND_ERR = re.compile(r"(?:^|\s)err=(.*)$")


_ERR_MAX = 160


_KEEP_ERR_UNDER = "slowest_verb"


_COMMAND_TS = re.compile(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})")


_PERF_TAIL = 16 * 1024 * 1024


def slowest_command_text(text: str, since: datetime) -> dict[str, Any] | None:
    """Max-ms command line at or after since. None when the hour has no command line.

    Reads both transports: op=verb (websocket, verb= and desk=) and
    op=api.mill.<command> (HTTP, owner=). Each call is logged once, on one
    transport, so no line is counted twice. ok is 1 or 0 (ws ok=, HTTP
    status 2xx). err is the line's err= text, trimmed to 160, only when the
    line has it. err= is the last field perf_log writes, so it runs to end of line.
    """
    best_ms = -1.0
    best: dict[str, Any] | None = None
    for line in (text or "").splitlines():
        op_m = _glance._COMMAND_LINE.search(line)
        if op_m is None:
            continue
        ts_m = _glance._COMMAND_TS.match(line)
        if ts_m is None:
            continue
        try:
            ts = datetime.strptime(ts_m.group(1), "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        if ts < since:
            continue
        ms_m = _glance._COMMAND_MS.search(line)
        http_command = op_m.group(1)
        name_m = None if http_command else _glance._COMMAND_NAME.search(line)
        name = http_command or (name_m.group(1) if name_m else None)
        if ms_m is None or not name:
            continue
        try:
            ms = float(ms_m.group(1))
        except ValueError:
            continue
        if ms <= best_ms:
            continue
        best_ms = ms
        desk_m = _glance._COMMAND_DESK.search(line)
        ok_m = _glance._COMMAND_OK.search(line)
        st_m = _glance._COMMAND_STATUS.search(line)
        ok = int(ok_m.group(1)) if ok_m else (int(st_m.group(1)) < 400 if st_m else None)
        best = {
            "verb": name[:64],
            "ms": round(ms, 1),
            "desk": (desk_m.group(1) if desk_m else "")[:64],
        }
        if ok is not None:
            best["ok"] = int(ok)
        err_m = _glance._COMMAND_ERR.search(line)
        err = err_m.group(1).strip() if err_m else ""
        if err:
            best["err"] = err[:_glance._ERR_MAX]
    return best


def slowest_command(now: datetime | None = None) -> dict[str, Any] | None:
    """Last hour of mill-perf.log (live plus dated copies), last 16MB only. Not a score row."""
    from agent_coord.config import mill_home
    from agent_coord.server.log_rotate import read_log_text

    try:
        raw = read_log_text(mill_home(), "mill-perf.log")
    except OSError:
        return None
    if not raw:
        return None
    raw_b = raw.encode("utf-8", "replace")
    if len(raw_b) > _glance._PERF_TAIL:
        raw = raw_b[-_glance._PERF_TAIL:].decode("utf-8", "replace").split("\n", 1)[-1]
    now = now or datetime.now(timezone.utc)
    return _glance.slowest_command_text(raw, now - timedelta(hours=1))
