"""Office dir, Python exe, repo cwd, and the mill CA cert path.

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


def mill_ca_crt(dest: Path | None = None) -> Path:
    """Office mill CA. Trust this file; never import wall.crt."""
    return (dest or _host().office_dir()) / "ssl" / "ca.crt"


def office_dir(path: Path | None = None) -> Path:
    return (path or config_path()).parent


def python_exe() -> str:
    return sys.executable


def _repo_cwd() -> Path:
    here = Path.cwd().resolve()
    def _has_scorecard(base: Path) -> bool:
        return (base / "SCORECARD.md").is_file() or (base / "docs" / "SCORECARD.md").is_file()
    if _has_scorecard(here) and (here / "pyproject.toml").is_file():
        return here
    pkg = Path(__file__).resolve().parent.parent.parent
    if _has_scorecard(pkg):
        return pkg
    return here
