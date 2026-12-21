"""Platform, httpd, book and office dest detection, and preflight_server verdicts.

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


def detect_platform(
    *,
    platform: str | None = None,
    environ: dict[str, str] | None = None,
    proc_version: str | None = None,
) -> dict[str, Any]:
    """Classify OS for install targeting. WSL is Linux, not a green light for a foreign mill-wall."""
    plat = (platform if platform is not None else sys.platform) or ""
    env = environ if environ is not None else os.environ
    wsl = False
    if plat.startswith("linux"):
        if (env.get("WSL_DISTRO_NAME") or env.get("WSL_INTEROP") or "").strip():
            wsl = True
        else:
            ver = proc_version
            if ver is None:
                try:
                    ver = Path("/proc/version").read_text(encoding="utf-8", errors="replace")
                except OSError:
                    ver = ""
            low = (ver or "").lower()
            if "microsoft" in low or "wsl" in low:
                wsl = True
    if plat.startswith("win"):
        kind = "windows"
    elif plat == "darwin":
        kind = "darwin"
    elif plat.startswith("linux"):
        kind = "wsl" if wsl else "linux"
    else:
        kind = plat or "unknown"
    return {
        "os": kind,
        "platform": plat,
        "wsl": bool(wsl),
        "nt": plat.startswith("win"),
        "posix": not plat.startswith("win"),
    }


def _is_foreign_windows_path(path: str | Path, *, nt: bool | None = None) -> bool:
    """True when path belongs to Windows while we are on POSIX/WSL (or looks like Win PE)."""
    if nt is None:
        nt = os.name == "nt"
    if nt:
        return False
    raw = str(path or "")
    s = raw.replace("\\", "/")
    low = s.lower()
    if len(raw) >= 2 and raw[1] == ":" and raw[0].isalpha():
        return True
    if low.startswith("/mnt/") and len(low) >= 6 and low[5].isalpha() and (len(low) == 6 or low[6] == "/"):
        return True
    if low.endswith(".exe"):
        return True
    return False


def _native_which(cmd: str, *, nt: bool | None = None) -> str | None:
    path = shutil.which(cmd)
    if not path:
        return None
    if _host()._is_foreign_windows_path(path, nt=nt):
        return None
    return path


def detect_httpd_bins(
    *,
    which_map: dict[str, str] | None = None,
    candidates: list[str] | None = None,
    nt: bool | None = None,
) -> dict[str, str]:
    """nginx binary on this OS (0.4 TLS edge). mill-wall is FastAPI."""
    if nt is None:
        nt = os.name == "nt"
    found: dict[str, str] = {}
    keys = ("nginx", "nginx.exe")
    if which_map is not None:
        for key in keys:
            path = which_map.get(key)
            if path and not _host()._is_foreign_windows_path(path, nt=nt):
                found["nginx"] = path
                break
    else:
        for key in keys:
            path = _host()._native_which(key, nt=nt)
            if path:
                found["nginx"] = path
                break
    if candidates:
        for cand in candidates:
            if _host()._is_foreign_windows_path(cand, nt=nt):
                continue
            p = Path(cand)
            if p.is_file() and "nginx" in p.name.lower():
                found.setdefault("nginx", str(p))
    return found


def detect_book_native(
    *,
    services: list[dict[str, str]] | None = None,
    bins: dict[str, str] | None = None,
    nt: bool | None = None,
) -> dict[str, Any]:
    """MySQL/MariaDB installed on this OS (service or native binary) - not merely a open port."""
    if nt is None:
        nt = os.name == "nt"
    svc = list(services) if services is not None else _host()._book_services()
    if bins is not None:
        native_bins = {k: v for k, v in bins.items() if v and not _host()._is_foreign_windows_path(v, nt=nt)}
    else:
        native_bins = {}
        for key in ("mysqld", "mariadbd", "mysqld.exe", "mariadbd.exe", "mysql", "mariadb"):
            path = _host()._native_which(key, nt=nt)
            if path:
                native_bins[key] = path
    present = bool(svc) or bool(native_bins)
    return {"present": present, "services": svc, "bins": native_bins}


def detect_office_dest(dest: Path | None = None) -> dict[str, Any]:
    """Existing mill dest under this OS home (never a silent Windows live-office rewrite)."""
    if dest is None:
        cfg = config_path()
        d = _host().office_dir(cfg)
    else:
        d = Path(dest)
        cfg = d / "config.toml"
    www = d / "www"
    vhost = d / "nginx-wall.conf"
    return {
        "dest": str(d),
        "config": str(cfg),
        "config_exists": cfg.is_file(),
        "www_exists": www.is_dir(),
        "vhost_exists": vhost.is_file(),
        "already": cfg.is_file(),
    }


def preflight_server(
    *,
    dest: Path | None = None,
    platform_info: dict[str, Any] | None = None,
    httpd: dict[str, str] | None = None,
    book: dict[str, Any] | None = None,
    reachable: dict[str, Any] | None = None,
    office: dict[str, Any] | None = None,
    host_windows_office: bool = False,
    py_version: tuple[int, ...] | None = None,
) -> dict[str, Any]:
    """Probe before install server --apply. Verdicts include python-too-old|server-ready|missing-deps|foreign-only|already-configured."""
    gate = _host().python_too_old(py_version=py_version)
    if gate is not None:
        off = office if office is not None else _host().detect_office_dest(dest)
        plat = platform_info or _host().detect_platform()
        return {
            "verdict": gate["verdict"],
            "ok_apply": False,
            "platform": plat,
            "httpd": httpd if httpd is not None else {},
            "book": book if book is not None else {},
            "reachable": reachable if reachable is not None else {},
            "office": off,
            "hints": list(gate["hints"]),
            "plan": {
                "dest": off.get("dest"),
                "config": off.get("config"),
                "would_write": [],
                "apply_targets": "none (python too old)",
            },
            "python": gate.get("python"),
            "foreign_httpd_refused": [],
        }
    plat = platform_info or _host().detect_platform()
    http = httpd if httpd is not None else _host().detect_httpd_bins(nt=bool(plat.get("nt")))
    bk = book if book is not None else _host().detect_book_native(nt=bool(plat.get("nt")))
    reach = reachable if reachable is not None else _host()._book_reachable()
    off = office if office is not None else _host().detect_office_dest(dest)
    hints: list[str] = []
    foreign_httpd = []
    # surface foreign-only httpd that we refused
    if not http.get("nginx") and plat.get("wsl") and not host_windows_office:
        hints.append("WSL: use this-OS nginx or mill-wall --http service.")
    foreign_book = bool(reach.get("ok")) and not bool(bk.get("present"))
    missing_book = not bool(bk.get("present")) and not bool(reach.get("ok"))
    has_httpd = bool(http.get("nginx"))
    # service-mode wall is OK without nginx if book is native
    if off.get("already"):
        verdict = "already-configured"
        hints.append(
            f"Existing office config at {off.get('config')}. "
            "Prefer install client / join unless you intend a fresh this-OS office."
        )
        hints.append("Refusing --apply against an already-configured dest (no live overwrite).")
        if foreign_book:
            hints.append("Reachable DB looks foreign to this OS; do not treat it as a new WSL office.")
        # Never green-light live --apply on an existing office (side-office is a later JOB).
        ok_apply = False
    elif foreign_book and not bk.get("present"):
        verdict = "foreign-only"
        hints.append("MySQL/MariaDB port is reachable but no server is installed on this OS.")
        hints.append("Install mariadb/mysql on this OS, or use: mill install client (join existing office).")
        if plat.get("wsl"):
            hints.append("WSL: 127.0.0.1:3306 may be Windows MySQL - that is not a new Linux office.")
        ok_apply = False
    elif missing_book:
        verdict = "missing-deps"
        if plat.get("nt"):
            hints.append("Install MySQL or MariaDB as a Windows service (winget/MySQL installer), then re-run.")
        else:
            hints.append("Install MariaDB/MySQL on this OS (e.g. sudo apt install mariadb-server), then re-run.")
        hints.append("Or join an existing office: mill install client")
        ok_apply = False
    elif not bk.get("present"):
        verdict = "missing-deps"
        hints.append("No MySQL/MariaDB on this OS.")
        ok_apply = False
    else:
        # native book present
        if plat.get("wsl") and not has_httpd:
            # still server-ready via --http service (mill wall process)
            verdict = "server-ready"
            hints.append("No Linux nginx on PATH; wall can use --http service.")
        else:
            verdict = "server-ready"
        ok_apply = True
    # foreign httpd-only with no native book already handled; foreign httpd with native book is still server-ready (service)
    if not ok_apply and verdict == "server-ready":
        verdict = "missing-deps"
    plan = {
        "dest": off.get("dest"),
        "config": off.get("config"),
        "would_write": [
            "mysqld-office.cnf",
            "nginx-wall.conf",
            "nginx-wall.conf",
            "mill-wall.service",
            "wall.cmd / wall.ps1",
            "www/ (wall UI)",
        ],
        "httpd_this_os": http,
        "book_this_os": {"present": bk.get("present"), "services": bk.get("services"), "bins": bk.get("bins")},
        "book_reachable": reach,
        "apply_targets": "this-OS only",
        "host_windows_office": bool(host_windows_office),
    }
    return {
        "verdict": verdict,
        "ok_apply": bool(ok_apply),
        "platform": plat,
        "httpd": http,
        "book": bk,
        "reachable": reach,
        "office": off,
        "hints": hints,
        "plan": plan,
        "foreign_httpd_refused": list(foreign_httpd),
    }


PREFLIGHT_VERDICTS = ("server-ready", "missing-deps", "foreign-only", "already-configured", "python-too-old")


def human_install_warn_lines(
    *,
    nt: bool | None = None,
    wsl: bool | None = None,
) -> list[str]:
    """Short HUMAN install warns. Branch by OS; keep clean (no wipe diary, no wizard novel)."""
    if nt is None or wsl is None:
        plat = _host().detect_platform()
        if nt is None:
            nt = bool(plat.get("nt"))
        if wsl is None:
            wsl = bool(plat.get("wsl"))
    nt = bool(nt)
    wsl = bool(wsl)
    if nt:
        return [
            "HUMAN: This PC: https://127.0.0.1/ and https://localhost/ should open without a warning after install (mill trusts the office CA for this user).",
            "HUMAN: Share LAN/WAN URL on another device may still warn: Advanced -> Proceed. Do not import wall.crt.",
            "HUMAN: Share URL after install is LAN (or WAN) HTTPS - not localhost-first.",
        ]
    lines = [
        "HUMAN: Share LAN/WAN URL on another device may still warn: Advanced -> Proceed. Do not import wall.crt.",
        "HUMAN: Share URL after install is LAN (or WAN) HTTPS - not localhost-first.",
        "HUMAN: sudo may be required for MySQL OS services and systemd mill-wall.",
    ]
    if wsl:
        lines.insert(
            1,
            "HUMAN: WSL must not hijack Windows MySQL on 127.0.0.1:3306; use this-OS book or mill install client.",
        )
    return lines


def print_human_install_warn(*, stream=None, nt: bool | None = None, wsl: bool | None = None) -> list[str]:
    """Print human warn block to stderr (start of mill install server)."""
    lines = _host().human_install_warn_lines(nt=nt, wsl=wsl)
    out = stream if stream is not None else sys.stderr
    bar = "-" * 64
    print(bar, file=out, flush=True)
    for line in lines:
        print(line, file=out, flush=True)
    print(bar, file=out, flush=True)
    return lines


def print_loud_access_denied(detail: str, *, stream=None) -> None:
    """Loud HUMAN Access Denied on stderr immediately (fail-closed still returns FAILED)."""
    out = stream if stream is not None else sys.stderr
    msg = (detail or "").strip() or "Access Denied"
    print(f"HUMAN: Access Denied (Admin/UAC required). {msg}", file=out, flush=True)
