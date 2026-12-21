"""Connect markers beside the bridge file: the starting marker written while a
connect opens its socket, the busy note (card 834) and the fail note (card 742)
left for sibling commands, and wait_for_sitting_desk, which waits for a
starting connect's bridge.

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


# #121 GO A: sync can print before the localhost bridge file exists; one short
# wait then fail closed. 0.5s is longer than the usual port-bind poll (0.02s
# steps) and far shorter than reconnect backoff (3s).
SITTING_BRIDGE_RETRY_WAIT_S = 0.5


# No starting file yet: how long a command looks for a connect launched just before it.
SITTING_FIRST_WAIT_S = 3.0


# Handshake can take the websocket open timeout (10s) after mode:ws prints
# and before the bridge file exists (#210). Poll only while that connect is starting.
CONNECT_START_WAIT_S = 10.0


CONNECT_START_POLL_S = 0.2


def connect_starting_path(desk: str) -> Path:
    """Marker that this desk's connect is in the handshake, before the bridge exists."""
    path = _ws().rpc_bridge_path(desk)
    name = path.name
    if name == "ws.rpc":
        leaf = "ws.starting"
    elif name.endswith(".ws.rpc"):
        leaf = name[: -len(".rpc")] + ".starting"
    else:
        leaf = name + ".starting"
    return path.with_name(leaf)


def write_connect_starting(
    desk: str,
    *,
    pid: int | None = None,
    parent_pid: int | None = None,
) -> Path:
    """Publish that a connect in this process tree is still opening the socket."""
    path = _ws().connect_starting_path(desk)
    path.parent.mkdir(parents=True, exist_ok=True)
    row = {
        "desk": _ws()._stored_desk(desk),
        "pid": int(pid if pid is not None else _ws().os.getpid()),
        "parent_pid": int(parent_pid if parent_pid is not None else _ws()._shell_ppid()),
    }
    raw = _ws().json.dumps(row, separators=(",", ":")) + "\n"
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(raw, encoding="utf-8")
    _ws().replace_file(tmp, path)
    return path


def clear_connect_starting(desk: str, *, pid: int | None = None) -> bool:
    """Remove the starting marker. True only when a file was removed."""
    path = _ws().connect_starting_path(desk)
    if not path.is_file():
        return False
    if pid is not None:
        try:
            row = _ws().json.loads(path.read_text(encoding="utf-8"))
        except (OSError, _ws().json.JSONDecodeError, TypeError):
            row = None
        if isinstance(row, dict):
            file_pid = int(row.get("pid") or 0)
            if file_pid and file_pid != int(pid):
                return False
    try:
        path.unlink()
    except OSError:
        return False
    return True


def _starting_files(leaf: str = "ws.starting") -> list[Path]:
    """Starting markers (or busy notes) for the selected office, else the legacy session directory."""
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
        found.extend(sorted(p for p in root.glob(f"*.{leaf}") if p.is_file()))
        found.extend(sorted(p for p in root.glob(f"*/{leaf}") if p.is_file()))
    return found


def _load_starting(path: Path) -> dict[str, Any] | None:
    """One starting marker. None when missing, corrupt, or the connect pid is dead."""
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
    pid = int(row.get("pid") or 0)
    if not _ws()._pid_alive(pid):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
        return None
    who = _ws()._stored_desk(str(row.get("desk") or ""))
    if not who:
        return None
    return {
        "desk": who,
        "pid": pid,
        "parent_pid": int(row.get("parent_pid") or 0),
    }


def starting_for_parent(parent_pid: int | None = None) -> dict[str, Any] | None:
    """The one live starting connect launched by this parent. None unless exactly one."""
    want = int(_ws()._shell_ppid() if parent_pid is None else parent_pid)
    if want <= 0:
        return None
    hits: list[dict[str, _ws().Any]] = []
    for path in _ws()._starting_files():
        row = _ws()._load_starting(path)
        if not row:
            continue
        if int(row.get("parent_pid") or 0) != want:
            continue
        hits.append(row)
    if len(hits) != 1:
        return None
    return hits[0]


def wait_for_sitting_desk() -> str:
    """Desk of this parent's bridge.

    A connect still starting in this process tree is polled until the bridge
    file exists, the connect pid exits, or 10s pass. Nothing starting: one
    short wait and one more look (#121). Empty when there is still no bridge.
    """
    from agent_coord.client.seat.sock import env_endpoint

    inherited = env_endpoint()
    if inherited is not None:
        # Card 1448: an inherited session answers at once, live or ended; no wait.
        return "" if inherited.get("ended") else str(inherited.get("desk") or "").strip()
    parent = _ws()._shell_ppid()
    start = _ws().starting_for_parent(parent)
    pid = int((start or {}).get("pid") or 0)
    if start and _ws()._pid_alive(pid):
        deadline = _ws().time.monotonic() + _ws().CONNECT_START_WAIT_S
        while _ws().time.monotonic() < deadline:
            ep = _ws().bridge_for_parent(parent)
            if ep:
                return str(ep.get("desk") or "").strip()
            if not _ws()._pid_alive(pid):
                break
            _ws().time.sleep(_ws().CONNECT_START_POLL_S)
        ep = _ws().bridge_for_parent(parent)
        return str(ep.get("desk") or "").strip() if ep else ""
    # `mill connect DESK & mill COMMAND`: the connect may not have written its
    # starting file yet. Look for a while before giving up (0.7.x one-liner).
    wait_s = max(_ws().SITTING_FIRST_WAIT_S, _ws().SITTING_BRIDGE_RETRY_WAIT_S) if _ws().SITTING_BRIDGE_RETRY_WAIT_S else 0.0
    deadline = _ws().time.monotonic() + wait_s
    while True:
        ep = _ws().bridge_for_parent(parent)
        if ep:
            return str(ep.get("desk") or "").strip()
        start = _ws().starting_for_parent(parent)
        if start and _ws()._pid_alive(int(start.get("pid") or 0)):
            return _ws().wait_for_sitting_desk()
        if _ws().time.monotonic() >= deadline:
            return ""
        _ws().time.sleep(_ws().CONNECT_START_POLL_S)


# Card 834: a first refusal retries after these waits, so a per-call connect whose
# socket the office has not dropped yet does not read as busy.
BUSY_SETTLE_S: tuple[float, ...] = (1.0, 2.0)


# A busy note answers commands in the same shell for this long.
BUSY_NOTE_S = 120.0


def connect_busy_path(desk: str) -> Path:
    """Note that this desk's connect in some shell was refused as busy (card 834)."""
    start = _ws().connect_starting_path(desk)
    return start.with_name(start.name.removesuffix(".starting") + ".busy")


def write_connect_busy(desk: str, text: str, *, parent_pid: int | None = None) -> Path:
    path = _ws().connect_busy_path(desk)
    path.parent.mkdir(parents=True, exist_ok=True)
    row = {
        "desk": _ws()._stored_desk(desk),
        "parent_pid": int(parent_pid if parent_pid is not None else _ws()._shell_ppid()),
        "next": text,
    }
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(_ws().json.dumps(row, separators=(",", ":")) + "\n", encoding="utf-8")
    _ws().replace_file(tmp, path)
    return path


def busy_for_parent(parent_pid: int | None = None) -> str:
    """The busy text a connect of this parent left in the last BUSY_NOTE_S, else ""."""
    want = int(_ws()._shell_ppid() if parent_pid is None else parent_pid)
    if want <= 0:
        return ""
    for busy in _ws()._starting_files("ws.busy"):
        try:
            if _ws().time.time() - busy.stat().st_mtime > _ws().BUSY_NOTE_S:
                continue
            row = _ws().json.loads(busy.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(row, dict) and int(row.get("parent_pid") or 0) == want:
            return str(row.get("next") or "busy")
    return ""


def connect_fail_path(desk: str) -> Path:
    """Note that this desk's connect in this shell exited with an error (card 742)."""
    start = _ws().connect_starting_path(desk)
    return start.with_name(start.name.removesuffix(".starting") + ".fail")


def write_connect_fail(desk: str, text: str, *, parent_pid: int | None = None) -> Path:
    """Leave the connect error for sibling commands in the same shell (card 742)."""
    path = _ws().connect_fail_path(desk)
    path.parent.mkdir(parents=True, exist_ok=True)
    row = {
        "desk": _ws()._stored_desk(desk),
        "parent_pid": int(parent_pid if parent_pid is not None else _ws()._shell_ppid()),
        "next": text,
    }
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(_ws().json.dumps(row, separators=(",", ":")) + "\n", encoding="utf-8")
    _ws().replace_file(tmp, path)
    return path


def fail_for_parent(parent_pid: int | None = None) -> str:
    """The connect-fail text a connect of this parent left in the last BUSY_NOTE_S, else ""."""
    want = int(_ws()._shell_ppid() if parent_pid is None else parent_pid)
    if want <= 0:
        return ""
    for fail in _ws()._starting_files("ws.fail"):
        try:
            if _ws().time.time() - fail.stat().st_mtime > _ws().BUSY_NOTE_S:
                continue
            row = _ws().json.loads(fail.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(row, dict) and int(row.get("parent_pid") or 0) == want:
            return str(row.get("next") or "connect failed")
    return ""
