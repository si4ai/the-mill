"""Client transport to parent RunGate and status reporting."""

from __future__ import annotations

import json
import sys
import time
from typing import Any

import agent_coord.client.tw.run_ipc as _run_ipc


def _open_pipe(address: str) -> tuple[Any, int]:
    from agent_coord.client.tw.win_pipe import server_pid

    deadline = time.time() + 5.0
    last: OSError | None = None
    while time.time() < deadline:
        try:
            handle = open(address, "r+b", buffering=0)
        except OSError as exc:
            last = exc
            time.sleep(0.02)
            continue
        try:
            pid = server_pid(handle)
        except OSError:
            handle.close()
            raise
        return handle, pid
    if last is not None:
        raise last
    raise OSError("pipe")

def _open_unix(address: str) -> tuple[Any, int]:
    import socket

    from agent_coord.client.tw.unix_sock import peer_pid

    if not hasattr(socket, "AF_UNIX"):
        raise OSError("no unix socket on this os")
    conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        conn.connect(address)
        pid = peer_pid(conn)
        return conn.makefile("rwb", buffering=0), pid
    except OSError:
        conn.close()
        raise

def call_parent(pointer: dict[str, Any], frame: dict[str, Any]) -> dict[str, Any]:
    """One request to a run endpoint. Checks the server pid before sending."""
    from agent_coord.helpers.errors import CoordError

    kind = str(pointer.get("kind") or "")
    address = str(pointer.get("address") or "")
    if kind == "pipe":
        conn, server = _run_ipc._open_pipe(address)
    elif kind == "unix":
        conn, server = _run_ipc._open_unix(address)
    else:
        raise OSError(_run_ipc.ERR_ENDED)
    try:
        if not _run_ipc._server_ok(pointer, server, _run_ipc.process_start(server)):
            raise CoordError(_run_ipc.ERR_SERVER)
        _run_ipc._write_line(conn, frame)
        line = _run_ipc._read_line(conn, _run_ipc.REPLY_MAX)
        if not line:
            raise OSError("closed")
        msg = json.loads(line.decode("utf-8"))
        if not isinstance(msg, dict):
            raise OSError(_run_ipc.ERR_BAD)
        return msg
    finally:
        close = getattr(conn, "close", None)
        if close is not None:
            try:
                close()
            except OSError:
                pass

def try_forward(body: dict[str, Any]) -> Any | None:
    """Forward one mill command when this process sits under a live tw run.

    None when no run is on the parent chain (the caller keeps its own path).
    A run that refuses, or a run that is already gone, raises.
    """
    from agent_coord.helpers.errors import CoordError

    found = _run_ipc.lookup_parent()
    if not found:
        return None
    frame = _run_ipc.call_frame(body)
    try:
        reply = _run_ipc.call_parent(found, frame)
    except CoordError:
        raise
    except OSError as exc:
        raise CoordError(_run_ipc.ERR_ENDED) from exc
    if not isinstance(reply, dict) or reply.get("ok") is not True:
        raise CoordError(str((reply or {}).get("error") or _run_ipc.ERR_REFUSED))
    result = reply.get("result")
    if isinstance(result, dict) and "ok" in result:
        return result
    return {"ok": True, "result": result, "sync": []}

def _paired_session_status() -> dict[str, Any] | None:
    """Card 1595: desk and session name of the live inherited session, else None."""
    try:
        from agent_coord.client.seat import sock

        ep = sock.env_endpoint()
        if not ep or ep.get("ended") or not ep.get("desk"):
            return None
        return {"desk": ep.get("desk"), "watch_id": None, "session": sock.env_session_name()}
    except Exception:
        return None

def report_status() -> int:
    """Inside a verified run: one JSON line, desk and watch id, exit 0.

    Outside a run: the bridge hint and exit 1. The watch environment variable
    is not consulted.
    """
    from agent_coord.client.session_errors import bridge_hint
    from agent_coord.helpers.errors import CoordError

    found = _run_ipc.lookup_parent()
    if not found:
        # Card 1595: a paired shell (MILL_SOCK/MILL_SESSION) outside a tw run still has its session.
        paired = _run_ipc._paired_session_status()
        if paired is not None:
            print(json.dumps(paired))
            return 0
        print(bridge_hint(), file=sys.stderr)
        return 1
    try:
        reply = _run_ipc.call_parent(found, {"type": "status"})
    except CoordError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except OSError:
        print(bridge_hint(), file=sys.stderr)
        return 1
    if not isinstance(reply, dict) or reply.get("ok") is not True:
        print(str((reply or {}).get("error") or bridge_hint()), file=sys.stderr)
        return 1
    row: dict[str, Any] = {"desk": reply.get("desk"), "watch_id": reply.get("watch_id")}
    # Card 1606: under tw in a paired session, name the session too, as status does outside tw.
    paired = _run_ipc._paired_session_status()
    if paired is not None and paired.get("session"):
        row["session"] = paired["session"]
    print(json.dumps(row))
    return 0
