"""Telling RPC replies from push frames, the bridge in-flight caps, bad frame
notices (#141), RPC timeout errors, late replies (#176), and the saved retry
ids that let the office dedupe a retried send or reply (#137, card 1506).

Split out of agent_coord/client/ws.py with no behavior change.
"""
from __future__ import annotations

import asyncio
import json
import os
import socket
import sys
import threading
import time
import uuid
from collections.abc import Collection
from pathlib import Path
from typing import Any

from agent_coord.client.fsreplace import replace_file
from agent_coord.helpers.ident import desk as slug_desk


_OWNER_DICT: dict | None = None


class _OwnerView:
    """Attribute access to one ws module's namespace dict."""

    __slots__ = ("_ns",)

    def __init__(self, ns: dict) -> None:
        object.__setattr__(self, "_ns", ns)

    def __getattr__(self, name: str):
        try:
            return self._ns[name]
        except KeyError:
            raise AttributeError(name) from None


def _ws():
    """The ws module these names belong to, looked up per call.

    Every name that lived at the top of the former ws.py is read through it,
    so a test or caller that patches or replaces agent_coord.client.ws.<name>
    is seen here exactly as when the code lived in ws.py. The namespace dict
    is used, so a copy of the package __init__ loaded from __file__ under
    another module name (not in sys.modules) still resolves to its own state.
    """
    ns = _OWNER_DICT
    if ns is None:
        import sys

        ns = sys.modules["agent_coord.client.ws"].__dict__
    return _OwnerView(ns)


def _is_rpc_reply(msg: dict[str, Any]) -> bool:
    return isinstance(msg, dict) and "ok" in msg and "id" in msg


def _is_push_frame(msg: dict[str, Any]) -> bool:
    if not isinstance(msg, dict):
        return False
    if _ws()._is_rpc_reply(msg):
        return False
    hint = str(msg.get("hint") or "")
    typ = str(msg.get("type") or "")
    return bool(hint or typ in ("heartbeat", "session"))


# Card 1448: bridge calls in flight at once, and the accept backlog. Over the cap a
# caller gets BRIDGE_BUSY at once (sized like the tw per-run endpoint, card 1223).
BRIDGE_INFLIGHT = 64


BRIDGE_LISTEN = 64


BRIDGE_BUSY = "ws rpc: bridge busy (%d calls in flight); retry" % BRIDGE_INFLIGHT


def _json_line(row: dict[str, Any]) -> str:
    return _ws().json.dumps(row, separators=(",", ":"), default=str)


def bad_frame_notice(raw: Any) -> dict[str, Any]:
    """Non-JSON wall bytes. Head is the first 120 characters (#141)."""
    if isinstance(raw, str):
        data = raw.encode("utf-8", "replace")
        head = raw[:120]
    elif isinstance(raw, (bytes, bytearray)):
        data = bytes(raw)
        head = data[:120].decode("utf-8", "replace")
    else:
        data = b""
        head = ""
    return {"backchannel": "bad_frame", "bytes": len(data), "head": head}


def fail_lone_rpc(pending: dict[str, Any], raw: Any) -> bool:
    """Log a bad frame. If exactly one RPC is waiting, fail it now (#141)."""
    print(_ws()._json_line(_ws().bad_frame_notice(raw)), flush=True)
    if len(pending) != 1:
        return False
    rid, q = next(iter(pending.items()))
    try:
        q.put_nowait({"id": rid, "ok": False, "error": "ws rpc: bad frame"})
    except Exception:
        return False
    pending.pop(rid, None)
    return True


def rpc_timeout_error(
    command: str, req_id: str, args: dict[str, Any] | None = None
) -> str:
    """A command that never answered may already have been applied (#137, #177)."""
    where = "mill inbox / mill todo"
    if str(command or "") == "reply":
        mid = ""
        if isinstance(args, dict):
            mid = str(
                args.get("mail_id") or args.get("id") or args.get("parent_id") or ""
            ).strip()
        where = f"mill mail-thread {mid}" if mid else "mill mail-thread <root>"
    return (
        f"ws rpc: no reply in 30s for {command} (id {req_id}); "
        f"it may have applied - check with {where} before retrying"
    )


def stash_rpc_reply(late: dict[str, dict[str, Any]], msg: dict[str, Any]) -> None:
    """Keep a bridge reply that arrived after its waiter gave up (#176)."""
    rid = str(msg.get("id") or "")
    if rid:
        late[rid] = msg


def pop_rpc_reply(late: dict[str, dict[str, Any]], req_id: str) -> dict[str, Any] | None:
    """Return a stashed reply for this request id, if one is waiting (#176)."""
    return late.pop(str(req_id or ""), None)


def _retry_key(command: str, args: dict[str, Any]) -> str:
    import hashlib

    blob = _ws().json.dumps({"verb": command, "args": args}, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _retry_path(key: str) -> Path:
    root = _ws().os.environ.get("TEMP") or _ws().os.environ.get("TMP")
    if not root:
        from agent_coord.client.seat.sock import runtime_dir

        root = str(runtime_dir())  # a private folder; "." left the id in whatever directory ran the command
    folder = _ws().Path(root) / "mill-rpc-retry"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / (key + ".json")


def load_retry_id(command: str, args: dict[str, Any], *, now: float | None = None) -> str:
    """Reuse the id from a recent no-reply, so the wall can dedupe (#137)."""
    path = _ws()._retry_path(_ws()._retry_key(command, args))
    try:
        row = _ws().json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return ""
    stamp = now if now is not None else _ws().time.time()
    try:
        age = stamp - float(row.get("at") or 0)
    except (TypeError, ValueError):
        age = 10_000
    if age > _ws().RETRY_WINDOW_S or age < 0:
        try:
            path.unlink()
        except OSError:
            pass
        return ""
    return str(row.get("id") or "")


def save_retry_id(command: str, args: dict[str, Any], req_id: str, *, done: bool = False) -> None:
    path = _ws()._retry_path(_ws()._retry_key(command, args))
    path.write_text(
        _ws().json.dumps({"id": req_id, "at": _ws().time.time(), "done": bool(done)}, separators=(",", ":")),
        encoding="utf-8",
    )


# Card 1506: a send or reply that succeeded keeps its id for RETRY_WINDOW_S. An identical call in
# that window (a retry loop that misread the first answer) carries the same id, and the office
# returns the stored letter instead of making another one.
IDEMPOTENT_COMMANDS = frozenset({"send", "reply"})


RETRY_WINDOW_S = 180


def retry_was_done(command: str, args: dict[str, Any]) -> bool:
    """True when the saved id for this call belongs to a send that already succeeded."""
    path = _ws()._retry_path(_ws()._retry_key(command, args))
    try:
        row = _ws().json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return False
    return bool(isinstance(row, dict) and row.get("done"))


def clear_retry_id(command: str, args: dict[str, Any]) -> None:
    path = _ws()._retry_path(_ws()._retry_key(command, args))
    try:
        path.unlink()
    except OSError:
        pass
