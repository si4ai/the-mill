"""Static and wall_ui source dirs, deploy_www, and switch_wall_src.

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


def static_dir() -> Path:
    return Path(__file__).resolve().parent.parent.parent / "web" / "static"


def mill_git_root() -> Path | None:
    """MILL_GIT_ROOT, else walk from cwd / this file for a mill checkout."""
    env = (os.environ.get("MILL_GIT_ROOT") or "").strip()
    if env:
        p = Path(env).expanduser()
        if (p / "agent_coord" / "web" / "wall_ui" / "default").is_dir():
            return p.resolve()
        return None
    here = Path(__file__).resolve()
    for start in (Path.cwd(), *here.parents):
        if (start / ".git").exists() and (start / "agent_coord" / "web" / "wall_ui" / "default").is_dir():
            return start
    return None


def mill_wall_src() -> str:
    """pip (site-packages) or git (MILL_GIT_ROOT / checkout). Env MILL_WALL_SRC."""
    v = (os.environ.get("MILL_WALL_SRC") or "").strip().lower()
    if v in ("git", "pip"):
        return v
    dest = _host().office_dir()
    marker = dest / "wall-src"
    if marker.is_file():
        got = marker.read_text(encoding="utf-8").strip().lower()
        if got in ("git", "pip"):
            return got
    return "pip"


def wall_ui_from_src(src: str | None = None) -> Path:
    mode = (src or _host().mill_wall_src()).strip().lower()
    if mode == "git":
        root = _host().mill_git_root()
        if root is not None:
            p = root / "agent_coord" / "web" / "wall_ui" / "default"
            if p.is_dir():
                return p
    p = Path(__file__).resolve().parent.parent.parent / "web" / "wall_ui" / "default"
    return p if p.is_dir() else _host().static_dir()


def wall_ui_default_dir() -> Path:
    """OOTB Wall. Honors MILL_WALL_SRC=git|pip and MILL_GIT_ROOT."""
    return _host().wall_ui_from_src()


def wall_ui_lib_dir() -> Path:
    """Shared Wall JS/CSS lib (popup/data/tabs/table/graph/theme)."""
    p = Path(__file__).resolve().parent.parent.parent / "web" / "wall_ui" / "lib"
    return p if p.is_dir() else _host().wall_ui_default_dir()


def wall_ui_components_dir() -> Path:
    """Shared Wall UI components (gutter, etc.)."""
    p = Path(__file__).resolve().parent.parent.parent / "web" / "wall_ui" / "components"
    return p if p.is_dir() else _host().wall_ui_default_dir()


def deploy_www(dest: Path) -> Path:
    """Copy wall files mill-wall should serve. New markdown/html is picked up on the next GET."""
    import shutil

    www = dest / "www"
    www.mkdir(parents=True, exist_ok=True)
    for src in _host().static_dir().iterdir():
        if src.is_file():
            shutil.copy2(src, www / src.name)
    for src in _host().wall_ui_default_dir().iterdir():
        if src.is_file() and src.suffix.lower() in {".html", ".js", ".css", ".md", ".json"}:
            name = "board.html" if src.name == "board.html" else src.name
            shutil.copy2(src, www / name)
    comps = _host().wall_ui_components_dir()
    libdir = _host().wall_ui_lib_dir()
    if libdir.is_dir():
        dest_lib = www / "lib"
        dest_lib.mkdir(parents=True, exist_ok=True)
        for src in libdir.iterdir():
            if src.is_file() and src.suffix.lower() in {".js", ".css", ".md", ".json"}:
                shutil.copy2(src, dest_lib / src.name)
    if comps.is_dir():
        for src in comps.iterdir():
            if src.is_file() and src.suffix.lower() in {".js", ".css", ".md", ".json"}:
                # basename serve (mill-wall + dogfood _safe_static)
                shutil.copy2(src, www / src.name)
    # cut 5: default pack domain folders (mail/score/floor) - nested www paths
    for domain in ("mail", "score", "floor"):
        src_dir = _host().wall_ui_default_dir() / domain
        if not src_dir.is_dir():
            continue
        dest_dir = www / domain
        dest_dir.mkdir(parents=True, exist_ok=True)
        for src in src_dir.iterdir():
            if src.is_file() and src.suffix.lower() in {".js", ".css", ".md", ".json"}:
                shutil.copy2(src, dest_dir / src.name)
    try:
        from agent_coord.install.office import mill_markdown

        shutil.copy2(mill_markdown("docs", "protocol", "usecases.md"), www / "usecases.md")
    except FileNotFoundError:
        pass
    return www


def switch_wall_src(
    src: str,
    *,
    dest: Path | None = None,
    git_root: str | Path | None = None,
    apply: bool = False,
) -> dict:
    """Point mill www at pip mill or git wall_ui. Env: MILL_WALL_SRC, MILL_GIT_ROOT."""
    mode = (src or _host().mill_wall_src()).strip().lower()
    if mode not in ("pip", "git"):
        raise ValueError("wall-src must be pip or git")
    if git_root:
        os.environ["MILL_GIT_ROOT"] = str(Path(git_root).expanduser().resolve())
    os.environ["MILL_WALL_SRC"] = mode
    dest = dest or _host().office_dir()
    www = dest / "www"
    ui = _host().wall_ui_from_src(mode)
    out: dict = {
        "src": mode,
        "ui": str(ui),
        "www": str(www),
        "git_root": str(_host().mill_git_root() or ""),
        "applied": False,
        "mill_wall": None,
    }
    if mode == "git" and _host().mill_git_root() is None:
        out["ok"] = False
        out["error"] = "MILL_GIT_ROOT unset and no mill checkout found"
        return out
    if not apply:
        out["ok"] = True
        out["next"] = [f"mill wall-src {mode} --apply  # copy to {www} + recycle mill-wall"]
        return out
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "wall-src").write_text(mode + "\n", encoding="utf-8")
    _host().deploy_www(dest)
    out["applied"] = True
    out["ok"] = True
    rec = None
    if os.name == "nt":
        rec = subprocess.run(["sc.exe", "stop", "mill-wall"], capture_output=True, text=True)
        rec = subprocess.run(["sc.exe", "start", "mill-wall"], capture_output=True, text=True)
        out["mill_wall"] = rec.returncode
    out["next"] = [
        f"mill www stays {www} (files copied from {ui})",
        "hard-refresh Wall",
    ]
    return out
