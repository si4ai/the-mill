"""The connect ready line and roster (#210, #337), the printed connect sync
view, and the sync line gate that holds ready and sync lines back until the
project check passes (#237).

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


_READY_DESKS: set[str] = set()


# connect sets the roster it sits on; printed on the ready line.
READY_ROSTER: dict[str, str] = {}


READY_NOTE = (
    "connected; keep this connect running. Commands under it (mill connect DESK -- CMD) "
    "find it through MILL_SOCK; another shell joins with mill pair LABEL, then mill pair --redeem CODE"
)


def with_connect_roster(command: str, args: dict[str, Any]) -> dict[str, Any]:
    """send/reply without --roster carry the roster this connect named (#337).

    The server checks the desk is on it; an explicit --roster is left alone.
    """
    named = str(_ws().READY_ROSTER.get("roster") or "").strip()
    if command not in ("send", "reply") or not named or str(args.get("roster") or "").strip():
        return args
    return dict(args, connect_roster=named)


def note_bridge_ready(desk: str) -> None:
    """One JSON line when this process first publishes the bridge (#210)."""
    who = _ws().slug_desk(desk)
    if not who or who in _ws()._READY_DESKS:
        return
    _ws()._READY_DESKS.add(who)
    row: dict[str, _ws().Any] = {"ready": True, "desk": who}
    if _ws().READY_ROSTER.get("roster"):
        row["roster"] = _ws().READY_ROSTER["roster"]
    row["note"] = _ws().READY_NOTE
    line = _ws().json.dumps(row, default=str)
    if not _ws().gate_line(line):
        print(line, flush=True)
    tip = _ws().foreground_tip(who)
    if tip:
        print(tip, file=_ws().sys.stderr, flush=True)


def foreground_tip(desk: str) -> str:
    """Interactive foreground connect: say how every mill command runs (0.7.x)."""
    try:
        interactive = bool(_ws().sys.stdin.isatty() and _ws().sys.stderr.isatty())
    except (AttributeError, ValueError):
        interactive = False
    if not interactive:
        return ""
    from agent_coord.client.session_errors import ONE_LINER

    return (
        "mill connect: ready; it blocks this shell. Every mill command runs as: "
        + ONE_LINER.replace("DESK", desk)
    )


def sync_view(msg: dict[str, Any]) -> dict[str, Any]:
    """Printed connect sync. holds is this desk's locks.

    A missing or non-list holds becomes []. The key is always printed, including [].
    """
    from agent_coord.install.packver import package_version

    holds = msg.get("holds")
    if not isinstance(holds, list):
        holds = []
    out = {
        "kind": "sync",
        "sync": msg.get("sync") or [],
        "mill": msg.get("mill") or package_version(),
        "holds": holds,
    }
    # #618: armed or off, from the wall; an older wall sends none.
    if isinstance(msg.get("wake"), str) and msg.get("wake"):
        out["wake"] = msg["wake"]
    # Card 866: the office version check. A match is quiet. A warning is the message text.
    hello = msg.get("hello")
    if isinstance(hello, dict):
        hello = hello.get("message") or hello.get("status") or ""
    if isinstance(hello, str):
        hello = hello.strip()
        if hello and hello != "ok":
            out["hello"] = hello
    # 923: once per process, when this pack is older than the office mill field.
    from agent_coord.client.older import attach_older_once

    return attach_older_once(out)


# connect holds the ready and sync lines until the project check passes (#237).
_SYNC_LOCK = threading.Lock()


_SYNC_GATE: dict[str, Any] = {"held": None}


def hold_sync_lines() -> None:
    """Keep sync lines back until release_sync_lines or drop_sync_lines."""
    with _ws()._SYNC_LOCK:
        _ws()._SYNC_GATE["held"] = []


def gate_line(text: str) -> bool:
    """True when the line was held back. False means print it now."""
    with _ws()._SYNC_LOCK:
        held = _ws()._SYNC_GATE["held"]
        if held is None:
            return False
        held.append(text)
        return True


def release_sync_lines() -> None:
    """Print held sync lines and stop holding."""
    with _ws()._SYNC_LOCK:
        held = _ws()._SYNC_GATE["held"] or []
        _ws()._SYNC_GATE["held"] = None
        for text in held:
            print(text, flush=True)


def drop_sync_lines() -> None:
    """Forget held sync lines. A refused connect never prints one."""
    with _ws()._SYNC_LOCK:
        _ws()._SYNC_GATE["held"] = None
