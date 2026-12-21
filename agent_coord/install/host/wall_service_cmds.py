"""Mill-wall service stop, start, query, recycle commands and state.

Split out of agent_coord/install/host.py with no behavior change.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import socket
import subprocess
import sys
import sysconfig
import tempfile
import time
from pathlib import Path
from typing import Any

from agent_coord.config import DEFAULTS, config_path, settings

_OWNER_DICT: dict | None = None


class _OwnerView:
    """Attribute access to one host module's namespace dict."""

    __slots__ = ("_ns",)

    def __init__(self, ns: dict) -> None:
        object.__setattr__(self, "_ns", ns)

    def __getattr__(self, name: str):
        try:
            return self._ns[name]
        except KeyError:
            raise AttributeError(name) from None


def _host():
    """The host module these names belong to, looked up per call.

    Every name that lived at the top of the former host.py is read through
    it, so a test or caller that patches or replaces agent_coord.install.host.<name>
    is seen here exactly as when the code lived in host.py. The namespace dict
    is used, so a copy of the package __init__ loaded from __file__ under
    another module name still resolves to its own state.
    """
    ns = _OWNER_DICT
    if ns is None:
        import sys

        ns = sys.modules["agent_coord.install.host"].__dict__
    return _OwnerView(ns)


def wall_stop_cmds() -> list[list[str]]:
    """Stop mill-wall before pip so site-packages are not locked. sudo -n on Linux."""
    if os.name == "nt":
        return [["sc", "stop", "mill-wall"]]
    return [["sudo", "-n", "systemctl", "stop", "mill-wall"]]


def wall_start_cmds() -> list[list[str]]:
    """Start mill-wall after pip. sudo -n on Linux (never hang on a password prompt)."""
    if os.name == "nt":
        return [["sc", "start", "mill-wall"]]
    return [["sudo", "-n", "systemctl", "start", "mill-wall"]]


def wall_query_cmds() -> list[list[str]]:
    """Read mill-wall state. Windows sc query; Linux systemctl is-active."""
    if os.name == "nt":
        return [["sc", "query", "mill-wall"]]
    return [["systemctl", "is-active", "mill-wall"]]


def wall_service_state(text: str, code: int = 0) -> str:
    """absent, stopped, pending, running, or unknown."""
    blob = text or ""
    low = blob.lower()
    if (
        "does not exist" in low
        or "1060" in low
        or "could not be found" in low
        or "not-found" in low
        or "not found" in low
    ):
        return "absent"
    if "stop_pending" in low or "start_pending" in low or "deactivating" in low or "activating" in low:
        return "pending"
    upper = blob.upper()
    if "STOPPED" in upper or "inactive" in low or low.strip() in {"failed", "dead"}:
        return "stopped"
    if "RUNNING" in upper or low.strip() == "active":
        return "running"
    _ = code
    return "unknown"


def _wait_wall_stopped(runner, *, wait_s: float, poll_s: float) -> tuple[bool, str]:
    """Stop mill-wall and do not return until it is STOPPED or absent.

    sc stop on Windows returns at STOP_PENDING. Pip waits for STOPPED.
    """
    query = _host().wall_query_cmds()[0]
    deadline = time.monotonic() + max(0.0, float(wait_s))
    issued = False
    last = "unknown"
    while True:
        try:
            rec = runner(list(query), check=False, capture_output=True, text=True)
        except OSError as e:
            return False, str(e)
        text = (getattr(rec, "stdout", None) or "") + "\n" + (getattr(rec, "stderr", None) or "")
        code = int(getattr(rec, "returncode", 1) or 0)
        state = _host().wall_service_state(text, code)
        if state in ("absent", "stopped"):
            return True, ""
        last = state
        if not issued:
            for step in _host().wall_stop_cmds():
                try:
                    runner(list(step), check=False, capture_output=True, text=True)
                except OSError as e:
                    return False, str(e)
            issued = True
            continue
        if time.monotonic() >= deadline:
            return False, f"mill-wall still {last}; pip not run"
        time.sleep(max(0.0, float(poll_s)))


def wall_recycle_cmds() -> list[list[str]]:
    """Stop then start mill-wall. Prefer wall_stop_cmds + wall_start_cmds around pip."""
    return _host().wall_stop_cmds() + _host().wall_start_cmds()
