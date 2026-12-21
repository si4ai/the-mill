"""Write the desk role files.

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


def _write_desk(dest: Path, *, apply: bool) -> dict[str, Any]:
    note = dest / "desk.txt"
    note.write_text(
        "Client / mill CLI (least tokens)\n"
        "1. python -m pip install the-mill   (or pip install . from this repo)\n"
        "2. Use the CLI: leftover, peek, needs, inbox, presence. Do not dump /api/floor into Grok.\n"
        "   Do not take a MySQL password onto this desk. Wall host may use local Coord.\n"
        "Any client agent can be assigned admin (manage book + wall).\n"
        "Do not start the wall or the database from this desk chat.\n"
        "If the wall is down: an admin runs install server --apply on the wall host, not `dashboard` in Grok.\n"
        "Shapes: this PC (127.0.0.1), LAN/local (office IP), WAN/company (VPN). VPN into LAN is still LAN.\n",
        encoding="utf-8",
    )
    return {
        "ok": True,
        "role": "desk",
        "files": [str(note)],
        "warnings": [],
        "next": [
            "pip install the-mill  (client CLI)",
            "mill briefing join",
            "presence - not one-shot register",
        ],
        "applied": ["desk is the CLI; nothing to register as an OS service"] if apply else [],
    }
