"""Httpd bins, book service discovery (Windows and POSIX), book reachability.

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


def _httpd_bins() -> dict[str, str]:
    return _host().detect_httpd_bins()


def _book_services() -> list[dict[str, str]]:
    if os.name != "nt":
        return _host()._posix_book_services()
    cmd = (
        "Get-Service | Where-Object { $_.Name -match 'mysql|maria' } | "
        "Select-Object @{n='Name';e={$_.Name}}, "
        "@{n='Status';e={$_.Status.ToString()}}, "
        "@{n='StartType';e={$_.StartType.ToString()}} | ConvertTo-Json -Compress"
    )
    run = subprocess.run(
        ["powershell", "-NoProfile", "-Command", cmd],
        capture_output=True,
        text=True,
    )
    if run.returncode != 0 or not (run.stdout or "").strip():
        return []
    raw = run.stdout.strip()
    import json

    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return []
    if isinstance(data, dict):
        data = [data]
    out: list[dict[str, str]] = []
    for row in data or []:
        out.append(
            {
                "name": str(row.get("Name") or ""),
                "status": str(row.get("Status") or ""),
                "start_type": str(row.get("StartType") or ""),
            }
        )
    return [r for r in out if r["name"]]


def _posix_book_services() -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    if not shutil.which("systemctl"):
        return out
    for unit in ("mysql", "mysqld", "mariadb"):
        try:
            run = subprocess.run(
                ["systemctl", "show", unit, "-p", "LoadState", "-p", "ActiveState"],
                capture_output=True,
                text=True,
            )
        except FileNotFoundError:
            return out
        fields = {}
        for line in (run.stdout or "").splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                fields[k.strip()] = v.strip()
        if fields.get("LoadState") != "loaded":
            continue
        out.append(
            {
                "name": unit,
                "status": fields.get("ActiveState") or "unknown",
                "start_type": "systemd",
            }
        )
    return out


def _book_reachable() -> dict[str, Any]:
    try:
        import mysql.connector

        from agent_coord.config import mysql_kwargs

        kw = mysql_kwargs()
        kw.pop("database", None)
        kw["autocommit"] = True
        kw["connection_timeout"] = 5
        cn = mysql.connector.connect(**kw)
        cn.close()
        return {"ok": True}
    except Exception as e:
        return {"ok": False, "error": str(e)}
