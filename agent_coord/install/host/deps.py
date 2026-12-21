"""Dependency probe and install plan (winget, apt, dnf, apk), Python version gate.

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


def packaged_scripts_dir() -> Path:
    """Product scripts shipped inside the wheel (Path next to install.py)."""
    return Path(__file__).resolve().parent.parent / "scripts"


WINGET_SILENT = (
    "--disable-interactivity",
    "--accept-package-agreements",
    "--accept-source-agreements",
)


# Silent WinGet package ids (CLI only; no MSI GUI / MySQL Configurator wizard).
WINGET_PYTHON_ID = "Python.Python.3.12"


WINGET_MYSQL_ID = "Oracle.MySQL"


def winget_install_argv(package_id: str, *, winget_bin: str = "winget") -> list[str]:
    """Silent unattended winget install argv (no wizard UI).

    Oracle.MySQL is an MSI: winget flags alone still pop msiexec. --override
    /quiet /norestart is required so the Configurator never opens.
    """
    cmd = [
        winget_bin,
        "install",
        "--id",
        package_id,
        "-e",
        *_host().WINGET_SILENT,
    ]
    if package_id == _host().WINGET_MYSQL_ID:
        cmd.extend(["--override", "/quiet /norestart"])
    return cmd


def apt_install_argv(*packages: str) -> list[str]:
    """Non-interactive apt install argv."""
    return ["sudo", "apt-get", "install", "-y", *packages]


def dnf_install_argv(*packages: str) -> list[str]:
    return ["sudo", "dnf", "install", "-y", *packages]


def apk_install_argv(*packages: str) -> list[str]:
    return ["sudo", "apk", "add", "--no-cache", *packages]


def probe_deps(
    *,
    nt: bool | None = None,
    wsl: bool | None = None,
    py_version: tuple[int, ...] | None = None,
    which_map: dict[str, str] | None = None,
    book_services: list[dict[str, str]] | None = None,
    httpd: dict[str, str] | None = None,
    office: dict[str, Any] | None = None,
    mill_on_path: bool | None = None,
    mysql_service_state: str | None = None,
    wall_service_state: str | None = None,
) -> dict[str, Any]:
    """Probe Python/mill/MySQL/mill-wall/dest. Healthy real OS services -> reuse."""
    plat = _host().detect_platform()
    if nt is None:
        nt = bool(plat.get("nt"))
    if wsl is None:
        wsl = bool(plat.get("wsl"))
    nt = bool(nt)
    wsl = bool(wsl)

    ver = tuple(py_version) if py_version is not None else tuple(sys.version_info[:3])
    py_ok = len(ver) >= 2 and tuple(ver[:2]) >= _host().MIN_PY
    py_row = {
        "ok": py_ok,
        "version": list(ver[:3]) if len(ver) >= 3 else list(ver),
        "min": list(_host().MIN_PY),
        "path": sys.executable if py_version is None else None,
    }

    if mill_on_path is None:
        mill_path = shutil.which("mill") or shutil.which("agent-coord")
    else:
        mill_path = "mill" if mill_on_path else None
    mill_row = {"ok": bool(mill_path), "path": mill_path}

    http = httpd if httpd is not None else _host().detect_httpd_bins(nt=nt, which_map=which_map)
    bk = _host().detect_book_native(services=book_services, nt=nt) if book_services is not None else _host().detect_book_native(nt=nt)
    off = office if office is not None else _host().detect_office_dest()

    if nt:
        mysql_state = mysql_service_state
        if mysql_state is None:
            mysql_state = _host()._windows_service_state("MySQL84")
            if mysql_state == "ABSENT" and bk.get("services"):
                mysql_state = _host()._windows_service_state(str(bk["services"][0].get("name") or "MySQL84"))
        mysql_svc_names = [str(s.get("name") or "") for s in (bk.get("services") or []) if s.get("name")]
        if mysql_state == "RUNNING":
            mysql_ok = True
        elif mysql_state in ("STOPPED", "START_PENDING") and (mysql_svc_names or bk.get("bins")):
            mysql_ok = True
        elif bk.get("present") and mysql_svc_names:
            mysql_ok = True
        else:
            mysql_ok = False
        nginx_row = {
            "ok": bool(http.get("nginx")),
            "service": "nginx",
            "state": "PRESENT" if http.get("nginx") else "ABSENT",
            "bin": http.get("nginx"),
        }
        mysql_row = {
            "ok": bool(mysql_ok),
            "service": (mysql_svc_names[0] if mysql_svc_names else "MySQL84"),
            "state": mysql_state,
            "bins": bk.get("bins") or {},
            "services": bk.get("services") or [],
        }
    else:
        nginx_row = {
            "ok": bool(http.get("nginx")),
            "service": "nginx",
            "state": "PRESENT" if http.get("nginx") else "ABSENT",
            "bin": http.get("nginx"),
        }
        services = list(bk.get("services") or [])
        active = any(str(s.get("status") or "") == "active" for s in services)
        server_bin = any(k in (bk.get("bins") or {}) for k in ("mysqld", "mysqld.exe", "mariadbd", "mariadbd.exe"))
        mysql_row = {
            "ok": bool(active or server_bin),
            "service": "mysql",
            "state": "PRESENT" if (active or server_bin or services) else "ABSENT",
            "bins": bk.get("bins") or {},
            "services": bk.get("services") or [],
            "wsl_no_hijack": bool(wsl),
        }

    wall_ok = bool(off.get("www_exists") or off.get("vhost_exists"))
    wall_svc_state = "N/A"
    if nt:
        wall_svc_state = wall_service_state
        if wall_svc_state is None:
            wall_svc_state = _host()._windows_service_state("mill-wall")
        if wall_svc_state == "RUNNING":
            wall_ok = True
    wall_row = {
        "ok": wall_ok,
        "www_exists": off.get("www_exists"),
        "vhost_exists": off.get("vhost_exists"),
        "service": "mill-wall" if nt else "mill-wall.service",
        "state": wall_svc_state if nt else ("PRESENT" if wall_ok else "ABSENT"),
    }

    missing: list[str] = []
    reuse: list[str] = []
    for key, row in (
        ("python", py_row),
        ("mill", mill_row),
        ("mysql", mysql_row),
    ):
        if row.get("ok"):
            reuse.append(key)
        else:
            missing.append(key)

    return {
        "platform": {"nt": nt, "wsl": wsl, "os": plat.get("os")},
        "python": py_row,
        "mill": mill_row,
        "nginx": nginx_row,
        "mysql": mysql_row,
        "dest": off,
        "wall": wall_row,
        "missing": missing,
        "reuse": reuse,
    }


def ensure_deps_plan(
    *,
    probe: dict[str, Any] | None = None,
    nt: bool | None = None,
    wsl: bool | None = None,
    **probe_kwargs: Any,
) -> dict[str, Any]:
    """Dry-run ensure-deps plan: silent CLI cmds for missing pieces only; reuse healthy."""
    pr = probe if probe is not None else _host().probe_deps(nt=nt, wsl=wsl, **probe_kwargs)
    nt = bool((pr.get("platform") or {}).get("nt") if nt is None else nt)
    wsl = bool((pr.get("platform") or {}).get("wsl") if wsl is None else wsl)
    actions: list[dict[str, Any]] = []
    cmds: list[list[str]] = []

    for piece in pr.get("reuse") or []:
        actions.append({"piece": piece, "action": "reuse", "reason": "present and healthy (real OS service/bin)"})

    missing = list(pr.get("missing") or [])
    if "python" in missing:
        if nt:
            cmd = _host().winget_install_argv(_host().WINGET_PYTHON_ID)
        else:
            cmd = _host().apt_install_argv("python3", "python3-pip", "python3-venv")
        actions.append({"piece": "python", "action": "install", "cmd": cmd, "reason": "missing or too old"})
        cmds.append(cmd)
    if "mill" in missing:
        # Prefer repo pip install . when running from tree; else the-mill
        repo = _host()._repo_cwd()
        if (repo / "pyproject.toml").is_file() and (repo / "agent_coord").is_dir():
            cmd = [sys.executable or "python", "-m", "pip", "install", "."]
        else:
            cmd = [sys.executable or "python", "-m", "pip", "install", "the-mill"]
        actions.append({"piece": "mill", "action": "install", "cmd": cmd, "reason": "mill/agent-coord not on PATH"})
        cmds.append(cmd)
    if "nginx" in missing:
        actions.append(
            {
                "piece": "nginx",
                "action": "skip",
                "reason": "0.4 mill-wall is FastAPI; nginx TLS is optional",
            }
        )
    if "mysql" in missing:
        if nt:
            cmd = _host().winget_install_argv(_host().WINGET_MYSQL_ID)
            actions.append({"piece": "mysql", "action": "install", "cmd": cmd, "reason": "MySQL SCM/bin missing"})
            cmds.append(cmd)
            scm = ["mysqld", "--install", "MySQL84"]
            actions.append({"piece": "mysql-scm", "action": "register", "cmd": scm, "reason": "packages != services; SCM register"})
            cmds.append(scm)
        else:
            if wsl:
                actions.append(
                    {
                        "piece": "mysql",
                        "action": "install-this-os",
                        "cmd": _host().apt_install_argv("mysql-community-server"),
                        "reason": "WSL: install this-OS MySQL 8; do not hijack Windows MySQL on 127.0.0.1:3306",
                    }
                )
            else:
                actions.append(
                    {
                        "piece": "mysql",
                        "action": "install",
                        "cmd": _host().apt_install_argv("mysql-community-server"),
                        "reason": "MySQL 8 missing on this OS",
                    }
                )
            repo = Path(__file__).resolve().parent.parent / "scripts" / "mysql84-ubuntu.sh"
            cmds.append(["sudo", "bash", str(repo)])
            cmd = _host().apt_install_argv("mysql-community-server")
            cmds.append(cmd)
            en = ["sudo", "systemctl", "enable", "--now", "mysql"]
            actions.append({"piece": "mysql-systemd", "action": "enable", "cmd": en, "reason": "systemd enable/start"})
            cmds.append(en)

    # Dest: never smash already-configured
    if (pr.get("dest") or {}).get("already"):
        actions.append(
            {
                "piece": "dest",
                "action": "keep",
                "reason": "already-configured dest; refuse silent rewrite of live office",
            }
        )
    else:
        actions.append({"piece": "dest", "action": "init", "reason": "write ~/.mill office after deps ready"})

    return {
        "probe": pr,
        "actions": actions,
        "cmds": cmds,
        "silent": True,
        "wizard": False,
        "note": "probe then ensure-missing only; reuse healthy OS services; dry-run prints plan without installing",
    }


def ensure_deps(
    *,
    apply: bool = False,
    probe: dict[str, Any] | None = None,
    nt: bool | None = None,
    wsl: bool | None = None,
    run_cmd=None,
    **probe_kwargs: Any,
) -> dict[str, Any]:
    """Ensure missing deps via silent CLI. Reuse healthy. Fail-closed on Access Denied. No wizard."""
    plan = _host().ensure_deps_plan(probe=probe, nt=nt, wsl=wsl, **probe_kwargs)
    if not apply:
        return {"ok": True, "dry_run": True, "mutated": False, "plan": plan, "applied": [], "failed": []}

    runner = run_cmd or (
        lambda argv: subprocess.run(list(argv), capture_output=True, text=True)
    )
    applied: list[str] = []
    failed: list[str] = []
    for action in plan.get("actions") or []:
        if action.get("action") in ("reuse", "keep", "init"):
            applied.append(f"{action.get('piece')}: {action.get('action')} ({action.get('reason')})")
            continue
        cmd = action.get("cmd")
        if not cmd:
            continue
        # Skip Linux apt/dnf in unit tests unless injected; on real apply run them
        try:
            result = runner(cmd)
        except OSError as exc:
            msg = f"FAILED: {action.get('piece')} could not run {cmd!r}: {exc}"
            failed.append(msg)
            continue
        rc = getattr(result, "returncode", 1)
        out = ((getattr(result, "stderr", "") or "") + "\n" + (getattr(result, "stdout", "") or "")).strip()
        if rc != 0:
            if _host()._scm_needs_admin(out):
                _host().print_loud_access_denied(f"{action.get('piece')}: {out.replace(chr(10), ' ')[:160]}")
                failed.append(
                    f"FAILED: {action.get('piece')} SCM/install denied (Admin/UAC). "
                    "Do not use mysqld --console as Pass."
                )
            else:
                failed.append(
                    f"FAILED: {action.get('piece')} exit {rc}: {out.replace(chr(10), ' ')[:200]}"
                )
        else:
            applied.append(f"{action.get('piece')}: ok {' '.join(str(c) for c in cmd[:6])}")

    ok = not failed
    return {
        "ok": ok,
        "dry_run": False,
        "mutated": bool(applied),
        "plan": plan,
        "applied": applied,
        "failed": failed,
    }


def python_too_old(*, py_version: tuple[int, ...] | None = None) -> dict[str, Any] | None:
    """Refuse payload when interpreter is below MIN_PY; None if OK. Injectable for tests."""
    ver = tuple(py_version) if py_version is not None else tuple(sys.version_info[:2])
    if len(ver) < 2:
        ver = (ver[0], 0) if ver else (0, 0)
    if ver >= _host().MIN_PY:
        return None
    major, minor = int(ver[0]), int(ver[1])
    return {
        "verdict": "python-too-old",
        "ok_apply": False,
        "hints": [
            f"Python {major}.{minor} is too old; mill needs Python {_host().MIN_PY[0]}.{_host().MIN_PY[1]}+.",
            "Hint: use uv + CPython 3.12 (e.g. uv python install 3.12; uv venv --python 3.12).",
        ],
        "python": {"major": major, "minor": minor, "min": list(_host().MIN_PY)},
    }


MIN_PY = (3, 10)
