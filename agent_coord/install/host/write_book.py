"""Write the book role files and start its service.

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


def _write_book(dest: Path, *, apply: bool, bind: str, engine: str = "mysql") -> dict[str, Any]:
    cnf = dest / "mysqld-office.cnf"
    cnf.write_text(_host().mysqld_snippet(bind=bind if bind not in ("0.0.0.0", "::") else "127.0.0.1"), encoding="utf-8")
    found = _host()._book_services()
    reachable = _host()._book_reachable()
    warnings: list[str] = []
    next_steps = [
        f"Book is an RDBMS OS service (engine={engine}). Do not start it in a chat.",
        f"Merge {cnf} into the server config if bind-address is still public.",
        "Then: mill init --yes",
    ]
    if not found:
        warnings.append("no mysql/mariadb OS service name found; install the database as a service, then re-run")
        next_steps.insert(0, "Install MySQL (or MariaDB/Postgres) as an OS service and make it Automatic")
    if not reachable["ok"]:
        warnings.append(f"cannot reach the book: {reachable.get('error')}")
    # OOTB Pass = OS service present (and on Windows --apply: SCM Running). Port-only / console is not enough.
    ok_book = bool(found)
    result: dict[str, Any] = {
        "ok": ok_book,
        "role": "book",
        "engine": engine,
        "files": [str(cnf)],
        "services": found,
        "reachable": reachable,
        "warnings": warnings,
        "next": next_steps,
    }
    if apply and os.name == "nt":
        applied: list[str] = []
        if not found:
            result["applied"] = []
            result["ok"] = False
            warnings.append(
                "FAILED: --apply did not find a MySQL/MariaDB Windows service. "
                "Install it as a service (Admin/UAC). Do not use mysqld --console as Pass."
            )
        else:
            any_ok = False
            for row in found:
                name = str(row.get("name") or "").strip()
                if not name:
                    continue
                status = str(row.get("status") or "").lower()
                if status == "running":
                    applied.append(f"{name} Windows service already RUNNING start={row.get('start_type')}")
                    any_ok = True
                    continue
                started, note = _host()._start_windows_service(name)
                applied.append(note)
                if started:
                    any_ok = True
                else:
                    warnings.append(note)
            result["applied"] = applied
            result["ok"] = bool(any_ok)
            if not any_ok:
                warnings.append(
                    "FAILED: no MySQL/MariaDB Windows service RUNNING after SCM start "
                    "(Admin/UAC required). Do not use mysqld --console as Pass."
                )
    elif apply and not found:
        result["applied"] = []
        result["ok"] = False
        warnings.append("--apply did not start a database; install the RDBMS as a service first")
    return result
