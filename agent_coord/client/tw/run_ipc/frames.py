"""IPC frame encoding, line I/O, server handshake, and socket address."""

from __future__ import annotations

import json
import os
import secrets
from pathlib import Path
from typing import Any
from agent_coord.client.outbound import canonical_command

import agent_coord.client.tw.run_ipc as _run_ipc
from .limits import LINE_MAX


def _clean(raw: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in raw.items() if key not in _run_ipc._DROP}

def _args(frame: dict[str, Any]) -> dict[str, Any]:
    raw = frame.get("args")
    if not isinstance(raw, dict):
        return {}
    return _run_ipc._clean(raw)

def call_frame(body: dict[str, Any]) -> dict[str, Any]:
    """The one call frame for a CLI body. The CLI body is flat: verb plus fields."""
    verb = canonical_command(str(body.get("verb") or body.get("cmd") or ""))
    return {"type": "call", "verb": verb, "args": _run_ipc._clean(body)}

def _read_line(conn: Any, limit: int = LINE_MAX) -> bytes | None:
    buf = bytearray()
    while len(buf) <= limit:
        want = min(65536, limit + 1 - len(buf))
        if want <= 0:
            break
        chunk = conn.read(want)
        if not chunk:
            return None if not buf else bytes(buf)
        cut = chunk.find(b"\n")
        if cut >= 0:
            buf += chunk[:cut]
            if len(buf) > limit:
                raise ValueError(_run_ipc.ERR_LONG)
            return bytes(buf)
        buf += chunk
    raise ValueError(_run_ipc.ERR_LONG)

def _write_line(conn: Any, obj: dict[str, Any], limit: int = LINE_MAX) -> None:
    data = json.dumps(obj, separators=(",", ":"), default=str).encode("utf-8") + b"\n"
    if len(data) > limit:
        raise OSError(_run_ipc.ERR_LONG)
    view = data
    while view:
        wrote = conn.write(view)
        if wrote is None:
            break
        if wrote <= 0:
            raise OSError("short write")
        view = view[wrote:]
    flush = getattr(conn, "flush", None)
    if flush is not None:
        flush()

def _server_ok(pointer: dict[str, Any], server_pid: int, server_start: int | None) -> bool:
    try:
        return (
            server_start is not None
            and int(server_pid) == int(pointer["pid"])
            and int(server_start) == int(pointer["start"])
        )
    except (TypeError, ValueError, KeyError):
        return False

def _socket_address(directory: Path, pid: int) -> str:
    """The run socket: beside its pointer, or in the short runtime folder when that path is too long.

    A deep mill home (a test tmp dir under xdist, a long HOME) put the socket past the unix path
    limit and the run ended with "AF_UNIX path too long" (card 1505). The pointer records the
    address, so a reader finds the socket wherever it is.
    """
    beside = str(directory / ("sock-" + secrets.token_hex(8)))
    if len(os.fsencode(beside)) <= _run_ipc.UNIX_PATH_MAX:
        return beside
    from agent_coord.client.seat.sock import runtime_dir

    short = str(runtime_dir() / ("tw-%d-%s" % (pid, secrets.token_hex(4))))
    if len(os.fsencode(short)) > _run_ipc.UNIX_PATH_MAX:
        raise OSError(
            "run socket path is %d bytes, over the %d the OS allows; use a shorter XDG_RUNTIME_DIR"
            % (len(os.fsencode(short)), _run_ipc.UNIX_PATH_MAX)
        )
    return short
