"""Finish event formatting for watched tw runs."""

from __future__ import annotations

from typing import Any

import agent_coord.client.tw.proc as _proc


def _finish_event(
    code: int, *, stopped: bool, crashed: bool
) -> tuple[int, str, str | None]:
    """exit code, kind, and cause for a run that has ended.

    a stop stays an exit. the signal from that stop is not a crash.
    an outside signal is a crash, and the code is 128 plus the signal
    so tw does not exit with only the low 8 bits.
    """
    signaled = code < 0 and not stopped
    if signaled:
        code = 128 + ((-code) & 127)
    if crashed or signaled:
        return code, "crash", "killed"
    return code, "exit", "stopped" if stopped else None

def _event_body(
    watch_id: str,
    kind: str,
    pid: int,
    *,
    cause: str | None = None,
    exit_code: int | None = None,
) -> dict[str, Any]:
    msg: dict[str, Any] = {
        "type": "event",
        "watch_id": watch_id,
        "kind": kind,
        "pid": pid,
    }
    if cause:
        msg["cause"] = cause
    if exit_code is not None:
        msg["exit_code"] = exit_code
    msg["ts_ms"] = _proc._ts_ms()
    return msg
