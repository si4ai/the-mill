"""The sitting mill connect localhost RPC bridge files (ws.rpc): path, write,
load, and the live bridge for this process or its launching shell, plus the
shell parent pid and pid liveness checks they use.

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


def _stored_desk(value: str) -> str:
    return (value or "").strip()


def rpc_bridge_path(desk: str) -> Path:
    """Endpoint file for the sitting mill connect localhost RPC bridge."""
    from agent_coord.client.offices import desk_local_file
    from agent_coord.config import mill_home

    hosted = desk_local_file(desk, "ws.rpc")
    if hosted is not None:
        return hosted
    who = _ws().slug_desk(desk)
    dest = mill_home() / "session"
    dest.mkdir(parents=True, exist_ok=True)
    return dest / f"{who}.ws.rpc"


def _shell_ppid() -> int:
    """Launching shell pid; skips Windows console-script launchers (agent-ux 1214)."""
    from agent_coord.lib.proc import shell_parent_pid

    return shell_parent_pid()


def _pid_alive(pid: int) -> bool:
    if int(pid or 0) <= 0:
        return False
    # Windows: os.kill(pid, 0) raises WinError 87; use lib.proc.
    if _ws().sys.platform == "win32":
        from agent_coord.lib.proc import proc_token
        return proc_token(int(pid)) is not None
    try:
        _ws().os.kill(int(pid), 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def write_rpc_bridge(
    desk: str,
    *,
    port: int,
    secret: str,
    pid: int | None = None,
    parent_pid: int | None = None,
    sock: str = "",
) -> Path:
    """Publish this desk's bridge (a Unix socket, or 127.0.0.1 on Windows; secret authenticates).

    Card 1448: the file is owner-only (0600); a direct child that did not inherit
    MILL_SOCK finds the bridge here.

    pid is the mill connect process. parent_pid is the process that launched
    connect. A later command may send only when its own parent pid matches.
    """
    path = _ws().rpc_bridge_path(desk)
    path.parent.mkdir(parents=True, exist_ok=True)
    row = {
        "desk": _ws()._stored_desk(desk),
        "host": "127.0.0.1",
        "port": int(port),
        "sock": str(sock or ""),
        "secret": str(secret or ""),
        "pid": int(pid if pid is not None else _ws().os.getpid()),
        "parent_pid": int(parent_pid if parent_pid is not None else _ws()._shell_ppid()),
    }
    raw = _ws().json.dumps(row, separators=(",", ":")) + "\n"
    tmp = path.with_name(path.name + ".tmp")
    fd = _ws().os.open(str(tmp), _ws().os.O_WRONLY | _ws().os.O_CREAT | _ws().os.O_TRUNC, 0o600)
    with _ws().os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(raw)
    try:
        _ws().os.chmod(tmp, 0o600)
    except OSError:
        pass
    _ws().replace_file(tmp, path)
    return path


def _load_rpc_bridge(path: Path, *, fallback_desk: str = "") -> dict[str, Any] | None:
    """Load one bridge file. None when missing, corrupt, or the connect pid is dead."""
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not text:
        return None
    try:
        row = _ws().json.loads(text)
    except _ws().json.JSONDecodeError:
        return None
    if not isinstance(row, dict):
        return None
    port = int(row.get("port") or 0)
    secret = str(row.get("secret") or "")
    pid = int(row.get("pid") or 0)
    parent_pid = int(row.get("parent_pid") or 0)
    host = str(row.get("host") or "127.0.0.1").strip() or "127.0.0.1"
    sock_path = str(row.get("sock") or "")
    if (port <= 0 and not sock_path) or not secret:
        return None
    if pid and not _ws()._pid_alive(pid):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
        return None
    file_desk = str(row.get("desk") or fallback_desk or "").strip()
    who = _ws()._stored_desk(file_desk) if file_desk else ""
    if not who:
        return None
    return {
        "host": host,
        "port": port,
        "sock": sock_path,
        "secret": secret,
        "pid": pid,
        "parent_pid": parent_pid,
        "desk": who,
    }


def read_rpc_bridge(desk: str) -> dict[str, Any] | None:
    """Load live bridge endpoint. None when missing, corrupt, or connect process gone."""
    return _ws()._load_rpc_bridge(_ws().rpc_bridge_path(desk), fallback_desk=desk)


def _rpc_bridge_files() -> list[Path]:
    """Endpoint files for the selected office, else the legacy session directory."""
    from agent_coord.client.offices import current_host_key, host_dir
    from agent_coord.config import mill_home

    roots: list[_ws().Path] = []
    try:
        host = current_host_key()
    except ValueError:
        host = ""
    if host:
        try:
            roots.append(host_dir(host))
        except ValueError:
            roots = []
    else:
        roots.append(mill_home() / "session")
    found: list[_ws().Path] = []
    for root in roots:
        if not root.is_dir():
            continue
        found.extend(sorted(p for p in root.glob("*.ws.rpc") if p.is_file()))
        found.extend(sorted(p for p in root.glob("*/ws.rpc") if p.is_file()))
    return found


def own_bridge(pid: int | None = None) -> dict[str, Any] | None:
    """The live bridge file this process itself published (its pid), or None.

    Card 1508: a connect knows its own bridge without asking who launched it. bridge_for_parent
    matches the launcher's pid, which is stale once the launching shell exits (the connect is
    reparented) and ambiguous when several connects share one launcher.
    """
    me = int(_ws().os.getpid() if pid is None else pid)
    for path in _ws()._rpc_bridge_files():
        peeked = _ws()._peek_json(path)
        if not isinstance(peeked, dict) or int(peeked.get("pid") or 0) != me:
            continue
        row = _ws()._load_rpc_bridge(path)
        if row:
            return row
    return None


def bridge_for_parent(parent_pid: int | None = None) -> dict[str, Any] | None:
    """The one live bridge launched by this parent. None if not exactly one.

    Does not read the host active file and does not fall back to it.
    Card 1448: with no parent named, the bridge this process inherited through
    MILL_SOCK and MILL_SESSION comes first, at any depth below the connect.
    """
    if parent_pid is None:
        from agent_coord.client.seat.sock import env_endpoint

        inherited = env_endpoint()
        if inherited is not None and not inherited.get("ended"):
            return inherited
    want = int(_ws()._shell_ppid() if parent_pid is None else parent_pid)
    if want <= 0:
        return None
    hits: list[dict[str, _ws().Any]] = []
    for path in _ws()._rpc_bridge_files():
        # A dead pid stays on disk. _load would delete it, and the died
        # check needs the file after this returns None (#228).
        peeked = _ws()._peek_json(path)
        if isinstance(peeked, dict):
            pid = int(peeked.get("pid") or 0)
            if pid and not _ws()._pid_alive(pid):
                continue
        row = _ws()._load_rpc_bridge(path)
        if not row:
            continue
        if int(row.get("parent_pid") or 0) != want:
            continue
        hits.append(row)
    if len(hits) != 1:
        return None
    return hits[0]


def _peek_json(path: Path) -> dict[str, Any] | None:
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not text:
        return None
    try:
        row = _ws().json.loads(text)
    except _ws().json.JSONDecodeError:
        return None
    return row if isinstance(row, dict) else None


def dead_connect_for_parent(parent_pid: int | None = None) -> bool:
    """True when a bridge or starting file for this parent has a dead pid (#228).

    Those files are removed. Call this only after bridge_for_parent returns None.
    """
    want = int(_ws()._shell_ppid() if parent_pid is None else parent_pid)
    if want <= 0:
        return False
    dead_paths: list[_ws().Path] = []
    for path in list(_ws()._rpc_bridge_files()) + list(_ws()._starting_files()):
        row = _ws()._peek_json(path)
        if not row or int(row.get("parent_pid") or 0) != want:
            continue
        pid = int(row.get("pid") or 0)
        if pid and not _ws()._pid_alive(pid):
            dead_paths.append(path)
    for path in dead_paths:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
    return bool(dead_paths)


def clear_rpc_bridge(desk: str, *, pid: int | None = None) -> None:
    """Remove bridge file. If pid set, only clear when file pid matches (no race)."""
    path = _ws().rpc_bridge_path(desk)
    if pid is not None:
        row = None
        try:
            row = _ws().json.loads(path.read_text(encoding="utf-8"))
        except (OSError, _ws().json.JSONDecodeError, TypeError):
            row = None
        if isinstance(row, dict) and int(row.get("pid") or 0) not in (0, int(pid)):
            return
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass
