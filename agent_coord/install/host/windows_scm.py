"""Windows service control: mill-wall service helper scripts, admin check, elevation.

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


def launch_hidden_scm_helper(
    helper: Path,
    *,
    run_cmd: Any = None,
    already_admin: bool | None = None,
) -> list[str]:
    """Agent apply: Hidden UAC helper Wait + auto-exit. Do not close a human Admin window."""
    admin = _host().windows_is_admin() if already_admin is None else bool(already_admin)
    argv = _host().elevate_windows_scm_helper_argv(helper, already_admin=admin)
    runner = run_cmd or subprocess.run
    rec = runner(list(argv), capture_output=True, text=True)
    code = getattr(rec, "returncode", 0) if rec is not None else 0
    if code not in (0, None):
        err = ((getattr(rec, "stderr", "") or "") + "\n" + (getattr(rec, "stdout", "") or "")).strip()
        return [f"FAILED: Hidden UAC helper {err[:160]}"]
    return ["Hidden UAC helper (auto-exit)"]


def mill_wall_service_binpath(
    *,
    python: str,
    bind: str = "127.0.0.1",
    port: int = 8765,
    api_only: bool = False,
) -> str:
    """binPath for sc create mill-wall (quotes for paths with spaces)."""
    py = str(python or "python").strip() or "python"
    extra = " --api-only" if api_only else ""
    # sc create wants the whole command line; quote python when it has spaces.
    if " " in py:
        exe = f'"{py}"'
    else:
        exe = py
    return f"{exe} -m agent_coord.server.win_wall_svc --bind {bind} --port {int(port)}{extra}"


def windows_scm_register_ps1(
    *,
    python: str = "",
    bind: str = "127.0.0.1",
    port: int = 8765,
    api_only: bool = True,
) -> str:
    """Elevated helper: WinGet leaves binaries; Admin SCM register is required.

    Registers mill-wall as a Windows SERVICE (nssm-free via
    python -m agent_coord.server.win_wall_svc). May start existing MySQL84 (mill book).
    mill-wall SERVICE only. Not schtasks. Hidden + auto-exit.
    """
    py = (python or "").strip() or "python"
    binpath = _host().mill_wall_service_binpath(python=py, bind=bind, port=port, api_only=api_only)
    bin_ps = binpath.replace("'", "''")
    py_ps = py.replace("'", "''")
    # Build as list then join so backslashes stay literal (no invalid escape warnings).
    lines = [
        "# mill: register mill-wall Windows SERVICE (Admin/UAC).",
        "# WinGet/MSI packages leave binaries only - packages are not services.",
        "# mill-wall is a Windows SERVICE (sc create), not ONLOGON schtasks powershell.",
        "# Launch Hidden + auto-exit. Do not leave a console - closing it must not be a human step.",
        "# MySQL84 start only if already the mill book.",
        '$ErrorActionPreference = "Continue"',
        'Write-Host "HUMAN: packages != services. Registering SCM (Admin required)."',
        "$mysqld = Get-Command mysqld.exe -ErrorAction SilentlyContinue",
        "if ($mysqld) {",
        '  $dataDir = Join-Path $env:ProgramData "MySQL\\MySQL Server 8.4\\Data"',
        "  if (-not (Test-Path $dataDir)) {",
        "    & $mysqld.Source --initialize-insecure",
        "  }",
        "  & $mysqld.Source --install MySQL84",
        '  Write-Host "MySQL84: set root password to mill default (config password) after first start."',
        "} else {",
        '  Write-Host "mysqld.exe not on PATH; install MySQL via winget/MSI first."',
        "}",
        "# mill-wall Windows SERVICE (nssm-free service wrapper; not schtasks)"
        f"$py = '{py_ps}'",
        "$svc = 'mill-wall'",
        f"$binPath = '{bin_ps}'",
        "$q = sc.exe query $svc 2>&1",
        "if ($LASTEXITCODE -ne 0) {",
        '  sc.exe create $svc binPath= $binPath start= auto DisplayName= "mill wall API" | Out-Null',
        '  sc.exe description $svc "mill wall API (FastAPI behind nginx TLS)" | Out-Null',
        "  sc.exe failure $svc reset= 86400 actions= restart/5000/restart/5000/restart/5000 | Out-Null",
        '  Write-Host "sc create mill-wall SERVICE"',
        "} else {",
        "  sc.exe config $svc binPath= $binPath start= auto | Out-Null",
        '  Write-Host "sc config mill-wall SERVICE"',
        "}",
        "# Prefer SERVICE over leftover ONLOGON schtasks (Ctrl+C 0xC000013A)",
        "schtasks /Delete /TN mill-wall /F 2>$null | Out-Null",
        "sc.exe start MySQL84 2>$null | Out-Null",
        "sc.exe start mill-wall 2>$null | Out-Null",
        'Write-Host "SCM: mill-wall SERVICE (MySQL84 started if present)"',
        'Write-Host "Done. Helper auto-exit."',
        "exit 0",
        "",
    ]
    return "\n".join(lines)


def write_windows_scm_helper(
    dest: Path,
    *,
    python: str | None = None,
    bind: str = "127.0.0.1",
    port: int = 8765,
    api_only: bool = True,
) -> Path:
    """Write elevated SCM register script under dest (template; elevate Hidden + Wait)."""
    path = Path(dest) / "register-windows-services.ps1"
    path.parent.mkdir(parents=True, exist_ok=True)
    py = python or _host().python_exe()
    path.write_text(
        _host().windows_scm_register_ps1(python=py, bind=bind, port=port, api_only=api_only),
        encoding="utf-8",
    )
    return path


def windows_is_admin() -> bool:
    """True if this process is already elevated Admin. False on non-Windows."""
    if os.name != "nt":
        return False
    try:
        import ctypes

        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def elevate_windows_scm_helper_argv(
    helper: Path, extra_args: str = "", *, already_admin: bool = False
) -> list[str]:
    """Launch SCM helper.

    already_admin=False (default): Hidden + RunAs + Wait + auto-exit
    (unelevated / agent UAC path). leftover helper windows Hidden.

    already_admin=True: -File in THIS window (no Hidden, no RunAs, no
    Start-Process). Human-created Admin console stays.
    """
    extra = (extra_args or "").strip()
    extra_parts: list[str] = shlex.split(extra, posix=False) if extra else []
    if already_admin:
        return [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(helper),
            *extra_parts,
        ]
    hp = str(helper)
    arglist = f'-NoProfile -ExecutionPolicy Bypass -File "{hp}"'
    if extra:
        arglist = f"{arglist} {extra}"
    cmd = (
        "Start-Process -FilePath powershell.exe -Command RunAs -WindowStyle Hidden -Wait "
        f"-ArgumentList '{arglist}'"
    )
    return [
        "powershell.exe",
        "-NoProfile",
        "-WindowStyle",
        "Hidden",
        "-Command",
        cmd,
    ]


def windows_scm_unregister_ps1() -> str:
    """Elevated helper: stop+delete mill-wall SERVICE (+ leftover schtask).

    Hidden + auto-exit (exit 0). mill-wall SERVICE + dest only.
    Do not uninstall Python. Dest wipe only with -Dest.
    """
    lines = [
        "# mill: unregister mill-wall Windows SERVICE (Admin/UAC).",
        "# Already Admin: do the work in this window (no re-elevate).",
        "# Unelevated / double-click: Hidden Start-Process then exit 0.",
        "# mill-wall SERVICE and leftover mill-wall schtask only.",
        "# Stop+delete mill-wall SERVICE and leftover mill-wall schtask.",
        "# Do NOT uninstall Python. Dest wipe only with -Dest.",
        "param(",
        "  [switch]$Dest,",
        '  [string]$DestPath = "",',
        "  [switch]$Packages",
        ")",
        '$ErrorActionPreference = "Continue"',
        'Write-Host "HUMAN: mill uninstall SCM (Admin). In-window if already Admin; else Hidden auto-exit."',
        "$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)",
        "if (-not $admin) {",
        '  $arg = "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$PSCommandPath`""',
        '  if ($Dest) { $arg += " -Dest" }',
        '  if ($DestPath) { $arg += " -DestPath `"$DestPath`"" }',
        '  if ($Packages) { $arg += " -Packages" }',
        "  Start-Process powershell -Command RunAs -WindowStyle Hidden -Wait -ArgumentList $arg",
        "  exit 0",
        "}",
        "schtasks /End /TN mill-wall /F 2>$null | Out-Null",
        "schtasks /Delete /TN mill-wall /F 2>$null | Out-Null",
        "foreach ($svc in @('mill-wall')) {",
        "  $q = sc.exe query $svc 2>&1",
        "  if ($LASTEXITCODE -eq 0) {",
        "    sc.exe stop $svc 2>$null | Out-Null",
        "    sc.exe delete $svc 2>$null | Out-Null",
        '    Write-Host "sc stop+delete $svc"',
        "  }",
        "}",
        "if ($Dest -and $DestPath) {",
        "  if (Test-Path -LiteralPath $DestPath) {",
        "    Remove-Item -LiteralPath $DestPath -Recurse -Force -ErrorAction SilentlyContinue",
        '    Write-Host "wiped dest $DestPath"',
        "  }",
        "}",
        'if ($Packages) { Write-Host "0.4: mill uninstall is mill-wall + dest" }',
        'Write-Host "Done. Helper auto-exit."',
        "exit 0",
        "",
    ]
    return "\n".join(lines)


def write_windows_scm_unhelper(dest: Path) -> Path:
    """Write elevated SCM unregister script under dest (mirrors write_windows_scm_helper)."""
    path = Path(dest) / "unregister-windows-services.ps1"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_host().windows_scm_unregister_ps1(), encoding="utf-8")
    return path


def _scm_needs_admin(text: str) -> bool:
    t = (text or "").lower()
    needles = (
        "access is denied",
        "access denied",
        "requires elevation",
        "elevation required",
        "administrator",
        "not privileged",
        "privilege",
        "permission denied",
        "error 5",
        "system error 5",
    )
    return any(n in t for n in needles)


def _windows_service_state(name: str) -> str:
    """Return RUNNING|STOPPED|ABSENT|UNKNOWN from `sc query` (injectable via subprocess)."""
    run = subprocess.run(["sc", "query", name], capture_output=True, text=True)
    out = (run.stdout or "") + (run.stderr or "")
    if run.returncode != 0 and "1060" in out:  # service does not exist
        return "ABSENT"
    upper = out.upper()
    if "RUNNING" in upper:
        return "RUNNING"
    if "STOPPED" in upper or "STOP_PENDING" in upper or "START_PENDING" in upper:
        return "STOPPED" if "START_PENDING" not in upper else "START_PENDING"
    if run.returncode != 0:
        return "ABSENT"
    return "UNKNOWN"


def _start_windows_service(name: str) -> tuple[bool, str]:
    """Start a Windows SCM service. Fail-closed on denial. No console fallback."""
    state = _host()._windows_service_state(name)
    if state == "RUNNING":
        return True, f"{name} Windows service already RUNNING"
    if state == "ABSENT":
        return False, f"FAILED: Windows service {name} not installed (Admin/UAC may be required to create it)."
    run = subprocess.run(["sc", "start", name], capture_output=True, text=True)
    msg = ((run.stderr or "") + "\n" + (run.stdout or "")).strip()
    if run.returncode == 0 or "RUNNING" in msg.upper() or "1056" in msg:  # already starting/running
        # 1056 = service already running
        if _host()._windows_service_state(name) == "RUNNING" or run.returncode == 0 or "1056" in msg:
            return True, f"{name} Windows service started (SCM)"
    if _host()._scm_needs_admin(msg) or run.returncode != 0:
        detail = msg.replace("\n", " ")[:160] if msg else f"exit {run.returncode}"
        _host().print_loud_access_denied(f"{name}: {detail}")
        return (
            False,
            f"FAILED: {name} SCM start denied or failed (Admin/UAC required). {detail}. "
            "Do not use console mysqld as Pass.",
        )
    if _host()._windows_service_state(name) != "RUNNING":
        return (
            False,
            f"FAILED: {name} service not RUNNING after SCM start (Admin/UAC required). "
            "Do not use console servers as Pass.",
        )
    return True, f"{name} Windows service started (SCM)"
