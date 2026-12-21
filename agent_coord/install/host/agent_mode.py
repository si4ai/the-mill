"""Mill --agent flag handling: mill_agent_mode and consume_mill_agent.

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


def mill_agent_mode(flag: bool | None = None) -> bool:
    """True when mill --agent / MILL_AGENT=1 / install --agent. Hidden UAC path."""
    if flag:
        return True
    v = (os.environ.get("MILL_AGENT") or "").strip().lower()
    return v in {"1", "true", "yes", "on"}


def consume_mill_agent(argv: list[str] | None) -> list[str]:
    """mill --agent <cmd> sets MILL_AGENT=1. Subcommand --agent NAME is unchanged."""
    raw = list(sys.argv[1:] if argv is None else argv)
    if raw and raw[0] == "--agent":
        os.environ["MILL_AGENT"] = "1"
        return raw[1:]
    return raw
