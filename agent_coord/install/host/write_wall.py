"""Write the wall role files and apply the wall and mill-wall service.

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


def _write_wall(
    dest: Path,
    *,
    http: str,
    apply: bool,
    public_bind: str,
    public_port: int,
    door: str = "path",
    lan_only: bool | None = None,
    agent: bool = False,
) -> dict[str, Any]:
    api_only = http == "nginx"
    api_bind = "127.0.0.1"
    api_port = public_port if not api_only else (18765 if public_port != 18765 else 18766)
    from agent_coord.server.netbind import assert_mill_api_bind, cert_paths, lan_only_enabled, resolve_listen_hosts

    if lan_only is None:
        lan_only = lan_only_enabled()
    lan_only = bool(lan_only)
    assert_mill_api_bind(api_bind, api_only=True)
    process_bind = public_bind if not api_only else api_bind
    process_port = public_port if not api_only else api_port
    if api_only:
        process_bind = "127.0.0.1"
    cwd = _host()._repo_cwd()
    py = _host().python_exe()
    log = dest / "wall.log"
    files: dict[str, Path] = {
        "nginx": dest / "nginx-wall.conf",
        "systemd": dest / "mill-wall.service",
        "cmd": dest / "wall.cmd",
        "ps1": dest / "wall.ps1",
    }
    www = _host().deploy_www(dest)
    files["www"] = www
    # HTTPS-only product: never leave a cleartext convenience Listen on public wildcard
    # when lan_only. Cloud/public: lan_only=False -> * / 0.0.0.0 still HTTPS+redirect.
    if http == "nginx":
        vhost_bind = public_bind if (lan_only or public_bind not in ("",)) else "0.0.0.0"
        if not lan_only and public_bind in ("127.0.0.1", "localhost"):
            vhost_bind = "0.0.0.0"
        if lan_only:
            vhost_bind = public_bind if public_bind not in ("0.0.0.0", "::", "*") else "127.0.0.1"
    else:
        vhost_bind = public_bind
    (dest / "logs").mkdir(parents=True, exist_ok=True)
    files["nginx"].write_text(
        _host().nginx_server(
            public_bind=vhost_bind,
            public_port=public_port,
            api_bind=api_bind,
            api_port=api_port,
            docroot=www,
            door=door,
            lan_only=lan_only,
            logs_dir=dest / "logs",
            ssl_dir=dest / "ssl",
        ),
        encoding="utf-8",
    )
    files["systemd"].write_text(
        _host().systemd_unit(
            python=py,
            bind=process_bind,
            port=process_port,
            cwd=cwd,
            api_only=api_only,
            mill_home=dest,
        ),
        encoding="utf-8",
    )
    files["cmd"].write_text(
        _host().wall_cmd(python=py, bind=process_bind, port=process_port, cwd=cwd, log=log, api_only=api_only),
        encoding="utf-8",
    )
    files["ps1"].write_text(
        _host().wall_ps1(python=py, bind=process_bind, port=process_port, cwd=cwd, log=log, api_only=api_only),
        encoding="utf-8",
    )
    scm_helper: Path | None = None
    if os.name == "nt":
        scm_helper = _host().write_windows_scm_helper(
            dest, python=py, bind=process_bind, port=process_port, api_only=api_only
        )
        files["scm_helper"] = scm_helper
    httpd = _host()._httpd_bins()
    warnings: list[str] = []
    if http == "nginx" and http not in httpd:
        warnings.append(f"{http} binary not on PATH; files written. Install the httpd as an OS service, then include the vhost.")
    if "AGENT_COORD_OWNER" in files["cmd"].read_text(encoding="utf-8"):
        raise RuntimeError("wall wrapper must not set AGENT_COORD_OWNER")
    share_urls = _host().share_wall_urls(
        public_bind=public_bind,
        public=(not lan_only and public_bind not in ("127.0.0.1", "localhost", "")),
    )
    public_url = share_urls[0] if share_urls else "https://127.0.0.1/"
    next_steps = [
        "Wall is an OS web service. Do not keep `mill wall` running in a coding-agent session.",
        f"Share URL (HTTPS): {_host().with_session_hash(public_url)}",
    ]
    for extra_url in share_urls[1:]:
        next_steps.append(f"Also: {extra_url}")
    next_steps.append(
        "This PC: https://127.0.0.1/ and https://localhost/ should open without a warning (mill trusts office CA). Other devices may warn: Advanced -> Proceed. Do not import wall.crt."
    )
    next_steps.append(
        "Apply mints ~/.mill/ssl/ca.crt and wall.crt with openssl. Trust ca.crt. Do not import wall.crt."
    )
    if os.name == "nt" and scm_helper is not None:
        next_steps.append(
            "HUMAN: packages != services. mill-wall is a Windows SERVICE (not schtasks). "
            "ONE Hidden elevate (auto-exit): "
            + " ".join(_host().elevate_windows_scm_helper_argv(scm_helper, already_admin=_host().windows_is_admin()))
        )
    elif os.name != "nt":
        next_steps.append(
            "Linux/WSL: enable MySQL via systemd (sudo); mill-wall.service for FastAPI mill-wall."
        )
    
        next_steps.append(f"Mill API loopback behind TLS (not public cleartext): {api_bind}:{api_port}")
        next_steps.append("HTTPS only: http:// -> 301 https://. LAN-only: install wall --lan-only; cloud: --public.")
    elif http == "nginx":
        next_steps.append(f"Include {files['nginx']} and reload nginx.")
    else:
        next_steps.append("No nginx on this box: the mill wall process is the httpd (`--http service`).")
        next_steps.append("When nginx exists: mill install wall --http nginx --apply")
    if os.name != "nt":
        next_steps.append(f"Linux: sudo cp {files['systemd']} /etc/systemd/system/ && sudo systemctl enable --now mill-wall")
    certs = cert_paths(dest)
    listens = resolve_listen_hosts(lan_only=lan_only, public_bind=vhost_bind)
    result: dict[str, Any] = {
        "ok": True,
        "role": "wall",
        "http": http,
        "url": public_url,
        "process_bind": process_bind,
        "process_port": process_port,
        "api_only": api_only,
        "https_only": True,
        "lan_only": lan_only,
        "listen_hosts": listens,
        "cert_path": certs.get("cert"),
        "key_path": certs.get("key"),
        "ssl_dir": certs.get("ssl_dir"),
        "files": [str(p) for p in files.values()],
        "httpd": httpd,
        "warnings": warnings,
        "next": next_steps,
    }
    if apply:
        applied = _host()._apply_wall(
            files,
            http=http,
            httpd=httpd,
            dest=dest,
            agent=_host().mill_agent_mode(agent),
            run_cmd=subprocess.run if os.name != "nt" else None,
        )
        result["applied"] = applied.get("steps") if isinstance(applied, dict) else applied
        result["apply_ok"] = bool(applied.get("ok")) if isinstance(applied, dict) else True
        if isinstance(applied, dict) and applied.get("failed_step"):
            result["failed_step"] = applied["failed_step"]
        if isinstance(applied, dict) and not applied.get("ok"):
            result["ok"] = False
    return result


def _apply_wall(
    files: dict[str, Path],
    *,
    http: str,
    httpd: dict[str, str],
    dest: Path,
    agent: bool = False,
    run_cmd=None,
) -> dict[str, Any]:
    """Apply wall unit/certs. Any non-zero sudo/systemctl => ok:false with failed_step.

    Returns {"ok": bool, "steps": list[str], "failed_step": str|None}.
    """
    done: list[str] = []
    failed_step: str | None = None
    openssl = shutil.which("openssl")
    if not openssl:
        done.append("FAILED: openssl not on PATH; cannot mint ~/.mill/ssl/ca.crt and wall.crt")
        failed_step = "openssl"
    else:
        try:
            crt, _key = _host()._make_wall_cert(dest / "ssl", Path(openssl))
            done.append(
                f"minted {crt.name} under {crt.parent} (trust ca.crt, never import wall.crt)"
            )
        except Exception as exc:
            done.append(f"FAILED: mill CA cert: {exc}")
            failed_step = "mill-ca-cert"
    if os.name == "nt":
        win_steps = _host()._apply_mill_wall_service(files, dest=dest, agent=_host().mill_agent_mode(agent))
        done.extend(win_steps)
        if any(str(x).startswith("FAILED:") for x in win_steps) and failed_step is None:
            failed_step = "windows-service"
    else:
        unit = files.get("systemd")
        if run_cmd is not None and unit and failed_step is None:
            steps = [
                ("sudo-cp-unit", ["sudo", "-n", "cp", str(unit), "/etc/systemd/system/mill-wall.service"]),
                ("systemctl-daemon-reload", ["sudo", "-n", "systemctl", "daemon-reload"]),
                ("systemctl-enable-now", ["sudo", "-n", "systemctl", "enable", "--now", "mill-wall"]),
            ]
            for name, argv in steps:
                try:
                    proc = run_cmd(argv, check=False, capture_output=True, text=True)
                except TypeError:
                    # Test fakes / older callables may not accept kwargs.
                    try:
                        proc = run_cmd(argv)
                    except Exception as exc:
                        failed_step = name
                        done.append(f"FAILED: {name}: {exc}")
                        break
                except Exception as exc:
                    failed_step = name
                    done.append(f"FAILED: {name}: {exc}")
                    break
                code = int(getattr(proc, "returncode", 1) or 0)
                if code != 0:
                    err = (getattr(proc, "stderr", None) or getattr(proc, "stdout", None) or "")[:200]
                    failed_step = name
                    done.append(f"FAILED: {name} exit {code}" + (f": {err.strip()}" if err else ""))
                    break
                done.append(" ".join(argv))
            if failed_step is None:
                done.append("systemctl enable --now mill-wall")
        elif failed_step is None:
            done.append(f"wrote {files['systemd']} - copy to /etc/systemd/system as root and enable")
    if http == "nginx" and "nginx" in httpd:
        done.append(f"nginx at {httpd['nginx']}: include {files['nginx']} and reload (needs admin)")
    return {"ok": failed_step is None, "steps": done, "failed_step": failed_step}


def _apply_mill_wall_service(files: dict[str, Path], *, dest: Path, agent: bool = False) -> list[str]:
    """Register mill-wall as a Windows SERVICE (sc create), not schtasks ONLOGON."""
    done: list[str] = []
    py = _host().python_exe()
    # Prefer bind/port encoded in wall.cmd when present
    bind, port, api_only = "127.0.0.1", 8765, True
    cmd_path = files.get("cmd")
    if cmd_path and Path(cmd_path).is_file():
        body = Path(cmd_path).read_text(encoding="utf-8", errors="replace")
        import re as _re

        m = _re.search(r"--bind\s+(\S+)", body)
        if m:
            bind = m.group(1)
        m = _re.search(r"--port\s+(\d+)", body)
        if m:
            port = int(m.group(1))
        api_only = "--api-only" in body
    binpath = _host().mill_wall_service_binpath(python=py, bind=bind, port=port, api_only=api_only)
    state = _host()._windows_service_state("mill-wall")
    if state == "ABSENT":
        create = subprocess.run(
            [
                "sc",
                "create",
                "mill-wall",
                "binPath=",
                binpath,
                "start=",
                "auto",
                "DisplayName=",
                "mill wall API",
            ],
            capture_output=True,
            text=True,
        )
        msg = ((create.stderr or "") + "\n" + (create.stdout or "")).strip()
        if create.returncode != 0:
            if _host()._scm_needs_admin(msg):
                _host().print_loud_access_denied(f"mill-wall sc create: {msg.replace(chr(10), ' ')[:160]}")
                done.append(
                    f"FAILED: mill-wall SERVICE create needs Admin/UAC. {msg[:160]}. "
                    "Use Hidden elevate helper (register-windows-services.ps1). "
                    "Do not use schtasks powershell as Pass."
                )
            else:
                done.append(f"sc create mill-wall failed: {msg[:200]}")
        else:
            done.append("sc create mill-wall SERVICE")
            subprocess.run(
                ["sc", "description", "mill-wall", "mill wall API (FastAPI behind nginx TLS)"],
                capture_output=True,
                text=True,
            )
            subprocess.run(
                [
                    "sc",
                    "failure",
                    "mill-wall",
                    "reset=",
                    "86400",
                    "actions=",
                    "restart/5000/restart/5000/restart/5000",
                ],
                capture_output=True,
                text=True,
            )
    else:
        config = subprocess.run(
            ["sc", "config", "mill-wall", "binPath=", binpath, "start=", "auto"],
            capture_output=True,
            text=True,
        )
        if config.returncode != 0:
            msg = ((config.stderr or "") + "\n" + (config.stdout or "")).strip()
            if _host()._scm_needs_admin(msg):
                _host().print_loud_access_denied(f"mill-wall sc config: {msg.replace(chr(10), ' ')[:160]}")
                done.append(f"FAILED: mill-wall SERVICE config needs Admin/UAC. {msg[:160]}")
            else:
                done.append(f"sc config mill-wall: {msg[:160]}")
        else:
            done.append("sc config mill-wall SERVICE")
    # Drop leftover schtasks so Ctrl+C window close cannot kill the API path
    subprocess.run(["schtasks", "/Delete", "/TN", "mill-wall", "/F"], capture_output=True, text=True)
    done.append("schtasks mill-wall removed if present (SERVICE is SoR)")
    started, note = _host()._start_windows_service("mill-wall")
    done.append(note)
    if not started:
        helper = files.get("scm_helper") or (Path(dest) / "register-windows-services.ps1")
        if _host().mill_agent_mode(agent):
            done.extend(_host().launch_hidden_scm_helper(Path(helper)))
        else:
            done.append(
                "HUMAN: ONE Hidden elevate (auto-exit): "
                + " ".join(_host().elevate_windows_scm_helper_argv(Path(helper), already_admin=_host().windows_is_admin()))
            )
    # Keep helper text synced with SERVICE registration
    if files.get("scm_helper") or True:
        _host().write_windows_scm_helper(
            dest, python=py, bind=bind, port=port, api_only=api_only
        )
        files["scm_helper"] = Path(dest) / "register-windows-services.ps1"
        done.append("register-windows-services.ps1 (MySQL+mill-wall SERVICE)")
    return done
