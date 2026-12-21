"""Slash-compatible paths and redaction of user paths in printed output.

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


def slash_compat_path(value: str | Path) -> Path:
    """Accept / and \\\\ fixtures on Windows/WSL. Real Path; use tmp_path, not Users/home."""
    raw = str(value or "")
    if not raw:
        return Path(raw)
    if os.name == "nt":
        return Path(raw.replace("/", "\\"))
    return Path(raw.replace("\\", "/"))


def redact_user_paths(obj):
    """Replace home / user-profile paths with ~ so mill JSON has no home paths."""
    homes = []
    for cand in (
        str(Path.home()),
        os.path.expanduser("~"),
        os.environ.get("USERPROFILE") or "",
        os.environ.get("HOME") or "",
    ):
        c = (cand or "").rstrip("\\/")
        if c and c not in homes:
            homes.append(c)
            try:
                homes.append(str(Path(c).resolve()))
            except Exception:
                pass
    homes = sorted({h for h in homes if len(h) > 2}, key=len, reverse=True)

    def _one(s):
        out = s
        for h in homes:
            out = out.replace(h, "~")
            out = out.replace(h.replace("\\", "/"), "~")
            out = out.replace(h.replace("/", "\\"), "~")
        return out

    if isinstance(obj, str):
        return _one(obj)
    if isinstance(obj, Path):
        return _one(str(obj))
    if isinstance(obj, list):
        return [_host().redact_user_paths(x) for x in obj]
    if isinstance(obj, tuple):
        return [_host().redact_user_paths(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _host().redact_user_paths(v) for k, v in obj.items()}
    return obj


def format_uninstall_lines(result):
    """Short English uninstall report. No home paths, no probe dump."""
    ok = bool((result or {}).get("ok"))
    mutated = bool((result or {}).get("mutated"))
    dry = bool((result or {}).get("dry_run"))
    failed = list((result or {}).get("failed") or [])
    applied = list((result or {}).get("applied") or [])
    plan = (result or {}).get("plan") or {}
    lines = []
    if dry:
        lines.append("mill uninstall: dry-run (no changes)")
    elif ok:
        lines.append("mill uninstall: ok" + (" (changed)" if mutated else ""))
    else:
        lines.append("mill uninstall: FAILED")
    kept, removed, skipped = [], [], []
    for a in plan.get("actions") or []:
        piece = str(a.get("piece") or "")
        act = str(a.get("action") or "")
        if act == "keep":
            kept.append(piece)
        elif act in ("skip",):
            skipped.append(piece)
        elif act in ("unregister", "wipe", "uninstall", "kill"):
            removed.append(piece)
    if kept:
        lines.append("  kept: " + ", ".join(kept))
    if removed:
        lines.append("  removed: " + ", ".join(removed))
    if skipped:
        lines.append("  skipped: " + ", ".join(skipped) + " (absent or not requested)")
    for f in failed:
        # never echo expanded home paths
        lines.append("  fail: " + _host().redact_user_paths(str(f)))
    if not failed and not dry:
        if (result or {}).get("dest"):
            lines.append("  dest wiped")
        if (result or {}).get("packages"):
            lines.append("  packages removed (not Python)")
    # do not include applied cmd lines (they carry paths)
    _ = applied
    return lines
