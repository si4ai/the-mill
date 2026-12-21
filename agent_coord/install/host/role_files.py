"""Config text for nginx, systemd unit, wall cmd/ps1, and the mysqld snippet.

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


def nginx_server(
    *,
    public_bind: str,
    public_port: int,
    api_bind: str,
    api_port: int,
    docroot: Path,
    door: str = "path",
    lan_only: bool = False,
    logs_dir: Path | None = None,
    ssl_dir: Path | None = None,
) -> str:
    """TLS edge: FastAPI mill-wall serves Wall + /api. Nginx combined access/error logs."""
    from agent_coord.server.netbind import resolve_listen_hosts

    hosts = resolve_listen_hosts(lan_only=lan_only, public_bind=public_bind)
    mill = f"http://{api_bind}:{api_port}"
    ssl = (ssl_dir or (docroot.parent / "ssl")).resolve().as_posix()
    logs = (logs_dir or (docroot.parent / "logs")).resolve().as_posix()
    loc = f"""    location / {{
        proxy_pass {mill};
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header Cookie $http_cookie;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $http_connection;
        proxy_read_timeout 86400s;
    }}"""
    blocks: list[str] = [
        "# mill wall 0.4 - nginx TLS edge; FastAPI mill-wall behind it. "
        f"door={door or 'path'} lan_only={'1' if lan_only else '0'}"
    ]
    for h in hosts:
        if h == "*":
            listen80 = "80"
            listen443 = "443 ssl"
        else:
            listen80 = f"{h}:80"
            listen443 = f"{h}:443 ssl"
        blocks.append(
            f"""server {{
    listen {listen80};
    server_name wall.local;
    return 301 https://$host$request_uri;
}}
server {{
    listen {listen443};
    server_name wall.local;
    server_tokens off;
    ssl_certificate {ssl}/wall.crt;
    ssl_certificate_key {ssl}/wall.key;
    ssl_protocols TLSv1.2 TLSv1.3;
    access_log {logs}/nginx-access.log combined;
    error_log {logs}/nginx-error.log;
{loc}
}}"""
        )
    return "\n".join(blocks) + "\n"


def mill_user_site_pythonpath() -> str | None:
    """User site-packages when the mill pack lives under a --user install; else None."""
    import site

    try:
        user_site = site.getusersitepackages()
    except Exception:
        return None
    if not user_site:
        return None
    try:
        import agent_coord as _ac

        root = Path(_ac.__file__).resolve().parent.parent
        us = Path(user_site).resolve()
        if root == us or us in root.parents or str(root).startswith(str(us) + os.sep):
            return str(us)
    except Exception:
        return None
    return None


def systemd_unit(
    *,
    python: str,
    bind: str,
    port: int,
    cwd: Path,
    api_only: bool,
    user: str | None = None,
    mill_home: Path | str | None = None,
    pythonpath: str | None = None,
) -> str:
    """Linux mill-wall unit. User= invoking user (not a dedicated account). Explicit MILL_HOME/env."""
    import getpass

    extra = " --api-only" if api_only else ""
    cap = ""
    if int(port) < 1024:
        cap = "AmbientCapabilities=CAP_NET_BIND_SERVICE\nCapabilityBoundingSet=CAP_NET_BIND_SERVICE\n"
    who = (user or "").strip() or getpass.getuser()
    home = str(mill_home or _host().office_dir())
    env_lines = [
        "Environment=PYTHONUNBUFFERED=1",
        f"Environment=AGENT_COORD_MILL_HOME={home}",
    ]
    pp = pythonpath if pythonpath is not None else _host().mill_user_site_pythonpath()
    if pp:
        env_lines.append(f"Environment=PYTHONPATH={pp}")
    env_block = "\n".join(env_lines)
    return f"""[Unit]
Description=mill wall (FastAPI mill API; nginx is the public httpd)
After=network.target mysql.service mysqld.service

[Service]
Type=simple
User={who}
WorkingDirectory={cwd}
{cap}ExecStart={python} -m agent_coord wall --bind {bind} --port {port}{extra}
Restart=on-failure
RestartSec=5
{env_block}

[Install]
WantedBy=multi-user.target
"""


def wall_cmd(*, python: str, bind: str, port: int, cwd: Path, log: Path, api_only: bool) -> str:
    extra = " --api-only" if api_only else ""
    return (
        "@echo off\r\n"
        "set PYTHONUNBUFFERED=1\r\n"
        f'cd /d "{cwd}"\r\n'
        f'"{python}" -m agent_coord wall --bind {bind} --port {port}{extra}'
        f' >> "{log}" 2>&1\r\n'
    )


def wall_ps1(*, python: str, bind: str, port: int, cwd: Path, log: Path, api_only: bool) -> str:
    extra = " --api-only" if api_only else ""
    # UTF-8 log via cmd >> (PowerShell *>> is UTF-16). Loop = crash stay-up without schtasks RestartCount.
    # Health-check: if port listening AND Office agents return 200, skip spawn (sleep 5s); log one calm skip line.
    q = chr(39)
    brace0 = "{" + "0}"
    brace1 = "{" + "1}"
    brace2 = "{" + "2}"
    body: list[str] = []
    body.append("$ErrorActionPreference = " + q + "Continue" + q)
    body.append("Set-Location -LiteralPath " + q + str(cwd) + q)
    body.append("$env:PYTHONUNBUFFERED = " + q + "1" + q)
    body.append("$py = " + q + python + q)
    body.append("$log = " + q + str(log) + q)
    body.append("$port = " + str(port))
    body.append("# Watchdog: mill API crash must not stay down until a human.")
    body.append("# Legacy watchdog artifact; product mill-wall on Windows is the SCM SERVICE (win_wall_svc).")
    body.append("try { [Console]::TreatControlCAsInput = $true } catch {}")
    body.append(
        "Register-ObjectEvent -InputObject ([System.Console]) "
        "-EventName CancelKeyPress -Action { $_.EventArgs.Cancel = $true } "
        "-ErrorAction SilentlyContinue | Out-Null"
    )
    body.append("# If port is listening AND /api/v1/agents?project=Office returns 200, do NOT spawn another wall.")
    body.append("$loggedHealthy = $false")
    body.append("while ($true) {")
    body.append("  $listening = $false")
    body.append("  try {")
    body.append("    $conns = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue")
    body.append("    if ($conns) { $listening = $true }")
    body.append("  } catch {}")
    body.append("  $healthy = $false")
    body.append("  if ($listening) {")
    body.append("    try {")
    body.append(
        "      $code = & curl.exe -s -o NUL -w "
        + q
        + "%{http_code}"
        + q
        + " --max-time 3 "
        + q
        + "http://127.0.0.1:$port/api/v1/agents?project=Office"
        + q
    )
    body.append("      if ($code -eq " + q + "200" + q + ") { $healthy = $true }")
    body.append("    } catch {}")
    body.append("  }")
    body.append("  if ($healthy) {")
    body.append("    if (-not $loggedHealthy) {")
    body.append("      $ts = Get-Date -Format " + q + "yyyy-MM-dd HH:mm:ss" + q)
    body.append(
        "      Add-Content -LiteralPath $log -Value ("
        + q
        + "["
        + brace0
        + "] mill API healthy on "
        + brace1
        + "; skip spawn"
        + q
        + " -f $ts, $port) -Encoding utf8"
    )
    body.append("      $loggedHealthy = $true")
    body.append("    }")
    body.append("    Start-Sleep -Seconds 5")
    body.append("    continue")
    body.append("  }")
    body.append("  $loggedHealthy = $false")
    body.append(
        "  $line = "
        + q
        + '"'
        + brace0
        + '"'
        + " -m agent_coord wall --bind "
        + bind
        + " --port "
        + brace1
        + extra
        + " >> "
        + '"'
        + brace2
        + '"'
        + " 2>&1"
        + q
        + " -f $py, $port, $log"
    )
    body.append("  try {")
    body.append("    cmd.exe /c $line")
    body.append("  } catch {")
    body.append("    # Ctrl+C / cancel must not kill the watchdog outer loop")
    body.append("  }")
    body.append("  $code = $LASTEXITCODE")
    body.append("  if ($code -eq -1073741510 -or $code -eq 3221225786) {")
    body.append("    # STATUS_CONTROL_C_EXIT (0xC000013A) - stay up")
    body.append("    $code = " + q + "CtrlC" + q)
    body.append("  }")
    body.append("  $ts = Get-Date -Format " + q + "yyyy-MM-dd HH:mm:ss" + q)
    body.append(
        "  Add-Content -LiteralPath $log -Value ("
        + q
        + "["
        + brace0
        + "] mill API exited code="
        + brace1
        + "; restart in 2s"
        + q
        + " -f $ts, $code) -Encoding utf8"
    )
    body.append("  Start-Sleep -Seconds 2")
    body.append("}")
    body.append("")
    return chr(10).join(body)


def mysqld_snippet(*, bind: str = "127.0.0.1") -> str:
    local = bind if bind not in ("0.0.0.0", "::") else "127.0.0.1"
    return f"""# Office book. Enable in the server's my.cnf / mysqld.cnf (or MySQL installer options).
# Do not run mysqld from a coding-agent chat. The OS service hosts the book.
# Secure default: loopback (or private LAN bind), no public 0.0.0.0/0.
[mysqld]
bind-address = {local}
skip-symbolic-links
local-infile = 0
slow_query_log = 1
long_query_time = 0.1
log_output = FILE
# Remote workers: VPN or SSH tunnel. Do not bind 0.0.0.0 on the public internet.
"""
