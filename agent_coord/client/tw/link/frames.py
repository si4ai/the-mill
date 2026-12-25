"""Transport framing, scalar sanitizers, and connected peer records."""

from __future__ import annotations

import os
import shlex
import subprocess
import threading
from typing import Any
from agent_coord.client.route_chain import route_path
from agent_coord.client.tw import protocol
from agent_coord.client.tw.transport import kind

import agent_coord.client.tw.link as _link


def _close_conn(conn: Any) -> None:
    close = getattr(conn, "close", None)
    if close is None:
        return
    try:
        close()
    except OSError:
        pass


def _server_pid(kind_name: str, conn: Any) -> int:
    try:
        stamped = getattr(conn, "_mill_server_pid", None)
        if isinstance(stamped, int) and not isinstance(stamped, bool) and stamped > 0:
            return stamped
        if kind_name == "pipe":
            from agent_coord.client.tw.win_pipe import server_pid

            return int(server_pid(conn) or 0)
        if kind_name == "unix":
            from agent_coord.client.tw.unix_sock import server_pid

            return int(server_pid(conn) or 0)
    except (OSError, TypeError, ValueError):
        return 0
    return 0


def _open_transport(desk: str):
    who = _link._desk(desk)
    if kind() == "pipe":
        from agent_coord.client.tw.win_pipe import Pipe

        return Pipe(who)
    from agent_coord.client.tw.unix_sock import Unix

    return Unix(who, route_path(desk).parent)


def _argv_text(argv: Any) -> str:
    if isinstance(argv, str):
        text = argv.strip()
        if not text:
            raise ValueError("argv required")
        return text
    if not isinstance(argv, list) or not argv:
        raise ValueError("argv required")
    parts: list[str] = []
    for item in argv:
        if not isinstance(item, str) or item == "":
            raise ValueError("argv required")
        parts.append(item)
    if os.name == "nt":
        return subprocess.list2cmdline(parts)
    return shlex.join(parts)


def _byte_count(msg: dict[str, Any], name: str, previous: int) -> int:
    raw = msg.get(name + "_bytes")
    if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 0:
        return raw
    text = msg.get(name)
    if isinstance(text, str):
        return len(text.encode("utf-8"))
    if isinstance(text, (bytes, bytearray)):
        return len(text)
    return previous


def _numeric(value: Any) -> dict[str, int]:
    if not isinstance(value, dict):
        return {}
    out: dict[str, int] = {}
    for key, item in value.items():
        if isinstance(item, bool) or not isinstance(item, int):
            continue
        out[str(key)[:32]] = item
    return out


def _watch_id(msg: dict[str, Any]) -> str:
    raw = msg.get("watch_id")
    if isinstance(raw, bool) or raw is None:
        return ""
    if isinstance(raw, int):
        return str(raw)
    if isinstance(raw, str):
        return raw.strip()
    return ""


def _read_some(conn: Any) -> bytes:
    chunk = conn.read(1)
    return chunk or b""


def _read_line(conn: Any) -> bytes | None:
    buf = bytearray()
    while True:
        chunk = _link._read_some(conn)
        if not chunk:
            return None if not buf else bytes(buf)
        if chunk == b"\n":
            return bytes(buf)
        buf += chunk
        if len(buf) > protocol.LINE_MAX:
            raise ValueError("line too long")


def _discard_rest(conn: Any) -> None:
    """Read through the newline so a short reply is not stuck behind the rest of the line."""
    while True:
        chunk = _link._read_some(conn)
        if not chunk or chunk == b"\n":
            return


class _Peer:
    def __init__(self, conn: Any) -> None:
        self.conn = conn
        self.write_lock = threading.Lock()
        self.outbound: list[dict[str, Any]] = []
        self.watch_ids: set[str] = set()
        self.live = True
        self.done = threading.Event()
