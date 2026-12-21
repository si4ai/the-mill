"""Mill uninstall plan and run, winget uninstall argv, uninstall_office.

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


def winget_uninstall_argv(package_id: str, *, winget_bin: str = "winget") -> list[str]:
    """Silent unattended winget uninstall argv (mirrors winget_install_argv; not Python)."""
    cmd = [
        winget_bin,
        "uninstall",
        "--id",
        package_id,
        "-e",
        *_host().WINGET_SILENT,
    ]
    if package_id == _host().WINGET_MYSQL_ID:
        cmd.extend(["--override", "/quiet /norestart"])
    return cmd


def uninstall_plan(
    *,
    probe: dict[str, Any] | None = None,
    dest: bool = False,
    packages: bool = False,
    dest_path: Path | None = None,
    nt: bool | None = None,
    wsl: bool | None = None,
    **probe_kwargs: Any,
) -> dict[str, Any]:
    """Probe-first uninstall plan. Skip absent pieces. Never uninstall Python."""
    pr = probe if probe is not None else _host().probe_deps(nt=nt, wsl=wsl, **probe_kwargs)
    plat = pr.get("platform") or {}
    nt = bool(plat.get("nt") if nt is None else nt)
    wsl = bool(plat.get("wsl") if wsl is None else wsl)
    actions: list[dict[str, Any]] = []
    cmds: list[list[str]] = []
    skip: list[str] = []
    reuse: list[str] = []

    actions.append({"piece": "python", "action": "keep", "reason": "never uninstall Python"})

    mysql = pr.get("mysql") or {}
    mill_wall = pr.get("mill_wall") or pr.get("mill_wall_task") or pr.get("wall") or {}
    leftover = list(pr.get("leftover_console") or [])
    off = pr.get("dest") or {}
    raw_dest = dest_path or off.get("dest") or ""
    dest_str = str(_host().slash_compat_path(raw_dest)) if raw_dest else ""
    def _present(row: dict[str, Any]) -> bool:
        if not row:
            return False
        if row.get("ok"):
            return True
        state = str(row.get("state") or "").upper()
        return state not in ("", "ABSENT")

    if _present(mill_wall) or mill_wall.get("ok") is True:
        reuse.append("mill-wall")
        if nt:
            cmd = ["sc", "stop", "mill-wall"]
            actions.append(
                {
                    "piece": "mill-wall",
                    "action": "unregister",
                    "cmd": cmd,
                    "reason": "mill-only: stop+delete mill-wall SERVICE and leftover schtask",
                }
            )
            cmds.append(cmd)
            cmds.append(["sc", "delete", "mill-wall"])
            cmds.append(["schtasks", "/Delete", "/TN", "mill-wall", "/F"])
        else:
            cmd = ["systemctl", "stop", "mill-wall"]
            actions.append(
                {
                    "piece": "mill-wall",
                    "action": "unregister",
                    "cmd": cmd,
                    "reason": "mill-only: systemd stop+disable mill-wall (never sc/winget)",
                }
            )
            cmds.append(cmd)
            cmds.append(["systemctl", "disable", "mill-wall"])
    else:
        skip.append("mill-wall")
        actions.append({"piece": "mill-wall", "action": "skip", "reason": "mill-wall SERVICE/unit absent"})

    skip.append("mysql")
    actions.append(
        {
            "piece": "mysql",
            "action": "skip",
            "reason": "mill dest/book stay unless --dest; OS MySQL is not mill-wall",
        }
    )

    skip.append("leftover-console")
    actions.append(
        {
            "piece": "leftover-console",
            "action": "skip",
            "reason": "never kill mysqld; it may not be mill's",
        }
    )

    dest_exists = bool(off.get("already") or (dest_str and Path(dest_str).exists()))
    if dest and dest_exists:
        reuse.append("dest")
        actions.append(
            {
                "piece": "dest",
                "action": "wipe",
                "cmd": ["rmtree", dest_str],
                "reason": "--dest flag: wipe office dest",
            }
        )
        cmds.append(["rmtree", dest_str])
    else:
        skip.append("dest")
        reason = "dest wipe only with explicit --dest" if not dest else "dest absent"
        actions.append({"piece": "dest", "action": "skip", "reason": reason})

    skip.append("packages")
    actions.append(
        {
            "piece": "packages",
            "action": "skip",
            "reason": "0.4 mill uninstall is mill-wall + dest",
        }
    )

    extra = ""
    if dest and dest_str:
        extra += f' -Dest -DestPath "{dest_str}"'
    if packages:
        extra += " -Packages"
    elevate = None
    if nt and reuse:
        elevate = ["powershell.exe", "-NoProfile", "-WindowStyle", "Hidden", "-Command", "Start-Process"]

    return {
        "probe": pr,
        "actions": actions,
        "cmds": cmds,
        "reuse": reuse,
        "skip": skip,
        "dest": bool(dest),
        "packages": bool(packages),
        "dest_path": dest_str,
        "silent": True,
        "wizard": False,
        "elevate_extra": extra.strip(),
        "elevate": elevate,
        "note": "probe-first; mill-wall + dest; never uninstall Python",
    }


def uninstall(
    *,
    apply: bool = False,
    dest: bool = False,
    packages: bool = False,
    dest_path: Path | None = None,
    probe: dict[str, Any] | None = None,
    nt: bool | None = None,
    wsl: bool | None = None,
    run_cmd=None,
    **probe_kwargs: Any,
) -> dict[str, Any]:
    """Dry-run default (JSON plan, no mutate). --apply mutates present pieces only."""
    plan = _host().uninstall_plan(
        probe=probe,
        dest=dest,
        packages=packages,
        dest_path=dest_path,
        nt=nt,
        wsl=wsl,
        **probe_kwargs,
    )
    if not apply:
        return {
            "ok": True,
            "dry_run": True,
            "mutated": False,
            "plan": plan,
            "applied": [],
            "failed": [],
            "dest": bool(dest),
            "packages": bool(packages),
        }

    runner = run_cmd
    applied: list[str] = []
    failed: list[str] = []
    helper_path: Path | None = None
    nt_eff = bool((plan.get("probe") or {}).get("platform", {}).get("nt") if nt is None else nt)
    if nt_eff:
        helper_dir = Path(dest_path) if dest_path else Path(tempfile.gettempdir()) / "mill-uninstall"
        helper_path = _host().write_windows_scm_unhelper(helper_dir)
        extra = plan.get("elevate_extra") or ""
        elevate_cmd = _host().elevate_windows_scm_helper_argv(helper_path, extra_args=extra, already_admin=_host().windows_is_admin())
        plan = dict(plan)
        plan["unhelper"] = str(helper_path)
        plan["elevate_cmd"] = elevate_cmd

    def _run(argv: list[str]) -> None:
        if argv and argv[0] == "rmtree":
            if runner is not None:
                runner(argv)
                applied.append("rmtree " + " ".join(argv[1:]))
                return
            target = Path(argv[1]) if len(argv) > 1 else None
            if target is not None and target.exists():
                shutil.rmtree(target, ignore_errors=True)
                applied.append(f"rmtree {target}")
            return
        if runner is not None:
            rec = runner(argv)
            applied.append(" ".join(str(x) for x in argv))
            code = getattr(rec, "returncode", 0) if rec is not None else 0
            if code not in (0, None):
                err = (getattr(rec, "stderr", "") or getattr(rec, "stdout", "") or "").strip()
                if _host()._scm_needs_admin(err) or code:
                    if _host()._scm_needs_admin(err):
                        _host().print_loud_access_denied(err)
                    failed.append(f"FAILED: {' '.join(str(x) for x in argv)} {err[:160]}")
            return
        rec = subprocess.run(list(argv), capture_output=True, text=True)
        applied.append(" ".join(str(x) for x in argv))
        if rec.returncode != 0:
            err = ((rec.stderr or "") + "\n" + (rec.stdout or "")).strip()
            if _host()._scm_needs_admin(err):
                _host().print_loud_access_denied(err)
            failed.append(f"FAILED: {' '.join(str(x) for x in argv)} {err[:160]}")

    helper_applied_scm = False
    if helper_path is not None:
        extra = plan.get("elevate_extra") or ""
        _run(_host().elevate_windows_scm_helper_argv(helper_path, extra_args=extra, already_admin=_host().windows_is_admin()))
        helper_applied_scm = True
    for action in plan.get("actions") or []:
        if helper_applied_scm and action.get("piece") in ("mill-wall", "mysql") and action.get("action") == "unregister":
            applied.append(f"{action.get('piece')}: unregister via helper (one SCM pass)")
            continue
        if action.get("action") in ("skip", "keep"):
            applied.append(f"{action.get('piece')}: {action.get('action')} ({action.get('reason')})")
            continue
        if action.get("piece") == "packages":
            for c in action.get("cmds") or ([action.get("cmd")] if action.get("cmd") else []):
                if c:
                    _run(list(c))
            continue
        cmd = action.get("cmd")
        if cmd:
            _run(list(cmd))
            if action.get("piece") in ("mill-wall", "mysql") and action.get("action") == "unregister":
                name = {
                    "mill-wall": "mill-wall",
                    "mysql": str(((plan.get("probe") or {}).get("mysql") or {}).get("service") or "MySQL84"),
                }[str(action.get("piece"))]
                _run(["sc", "delete", name])
                if action.get("piece") == "mill-wall":
                    _run(["schtasks", "/Delete", "/TN", "mill-wall", "/F"])

    return {
        "ok": not failed,
        "dry_run": False,
        "mutated": True,
        "plan": plan,
        "applied": applied,
        "failed": failed,
        "dest": bool(dest),
        "packages": bool(packages),
        "unhelper": str(helper_path) if helper_path else None,
    }


def uninstall_office(
    *,
    apply: bool = False,
    dest_wipe: bool = False,
    packages: bool = False,
    dest_path: Path | None = None,
    probe: dict[str, Any] | None = None,
    nt: bool | None = None,
    wsl: bool | None = None,
    run_cmd=None,
    **probe_kwargs: Any,
) -> dict[str, Any]:
    """Alias for uninstall(..., dest=dest_wipe). Dry-run default; mutate nothing unless apply."""
    return _host().uninstall(
        apply=apply,
        dest=dest_wipe,
        packages=packages,
        dest_path=dest_path,
        probe=probe,
        nt=nt,
        wsl=wsl,
        run_cmd=run_cmd,
        **probe_kwargs,
    )
