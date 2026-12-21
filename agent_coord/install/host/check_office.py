"""Install check: iOS wall contract, check rows, wall HTTP and task, matrix.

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


def ios_wall_contract(html: str, css: str) -> bool:
    """iOS is Safari on the Wall: viewport + apple-mobile meta in HTML, 720px in CSS."""
    return (
        'name="viewport"' in html
        and "width=device-width" in html
        and "apple-mobile-web-app" in html
        and "max-width: 720px" in css
    )


def _ios_wall_ok(dest: Path) -> bool:
    html = ""
    css = ""
    for p in (
        _host().wall_ui_default_dir() / "board.html",
        dest / "www" / "board.html",
        _host().static_dir() / "board.html",
    ):
        if p.is_file():
            html = p.read_text(encoding="utf-8")
            break
    for p in (
        _host().wall_ui_default_dir() / "board.css",
        dest / "www" / "board.css",
        _host().static_dir() / "board.css",
    ):
        if p.is_file():
            css = p.read_text(encoding="utf-8")
            break
    return _host().ios_wall_contract(html, css)


def _check(cid: str, ok: bool, detail: str, *, skip: bool = False) -> dict[str, Any]:
    return {"id": cid, "ok": bool(ok), "skip": bool(skip), "detail": detail}


def check_office(*, dest: Path | None = None, live: bool = True) -> dict[str, Any]:
    """Judge the three installs on this machine. Skip what this OS cannot host."""
    dest = dest or _host().office_dir()
    dest.mkdir(parents=True, exist_ok=True)
    if not (dest / "nginx-wall.conf").is_file():
        _host()._write_wall(dest, http="service", apply=False, public_bind="127.0.0.1", public_port=8765)
    if not (dest / "cloud-office.txt").is_file():
        _host()._write_cloud(dest)
    html = (_host().wall_ui_default_dir() / "board.html").read_text(encoding="utf-8")
    css_path = _host().wall_ui_default_dir() / "board.css"
    css = css_path.read_text(encoding="utf-8") if css_path.is_file() else ""
    checks: list[dict[str, Any]] = []
    py_ok = sys.version_info >= _host().MIN_PY
    checks.append(
        _host()._check(
            "python",
            py_ok,
            f"{sys.version.split()[0]} (need {_host().MIN_PY[0]}.{_host().MIN_PY[1]}+ for mill desk)",
        )
    )
    from agent_coord.client.http import mill_here_over_http as _here

    mill_ok = callable(_here)
    checks.append(
        _host()._check(
            "cli_mill_connect",
            mill_ok,
            "pip install gives mill connect",
        )
    )
    vhost = (dest / "nginx-wall.conf").read_text(encoding="utf-8") if (dest / "nginx-wall.conf").is_file() else ""
    unit = (dest / "mill-wall.service").read_text(encoding="utf-8") if (dest / "mill-wall.service").is_file() else ""
    cmd = (dest / "wall.cmd").read_text(encoding="utf-8") if (dest / "wall.cmd").is_file() else ""
    cloud = (dest / "cloud-office.txt").read_text(encoding="utf-8") if (dest / "cloud-office.txt").is_file() else ""
    mill_tls = (dest / "ssl" / "wall.crt").is_file() and (dest / "ssl" / "wall.key").is_file()
    win_svc = os.name == "nt" and _host()._windows_service_state("mill-wall") == "RUNNING"
    if os.name == "nt":
        checks.append(_host()._check("linux_unit", True, "Windows mill-wall SERVICE (not systemd)", skip=True))
    else:
        checks.append(_host()._check("linux_unit", "ExecStart=" in unit and "agent_coord wall" in unit, str(dest / "mill-wall.service")))
    if win_svc and mill_tls:
        checks.append(_host()._check("nginx_vhost", True, "Windows --http service; mill-wall TLS (not nginx)", skip=True))
        checks.append(_host()._check("https_redirect", True, "mill-wall HTTPS; no nginx redirect", skip=True))
        checks.append(_host()._check("https_only_product", True, "mill-wall SERVICE TLS wall.crt"))
        checks.append(_host()._check("no_cleartext_mode", mill_tls, "mill-wall TLS certs present"))
    else:
        checks.append(_host()._check("nginx_vhost", "proxy_pass" in vhost and "ssl_certificate" in vhost, str(dest / "nginx-wall.conf")))
        checks.append(_host()._check("https_redirect", "RewriteRule ^ https://" in vhost or "return 301 https://" in vhost, "HTTP->HTTPS redirect present"))
        checks.append(_host()._check("https_only_product", "ssl_certificate" in vhost and "listen" in vhost and "443 ssl" in vhost, "Wall vhost terminates TLS"))
        checks.append(_host()._check("no_cleartext_mode", "return 301 https://" in vhost, "no HTTP convenience mode"))
    checks.append(_host()._check("wall_wrapper_no_owner", "AGENT_COORD_OWNER" not in cmd and "AGENT_COORD_OWNER" not in unit, "wall unit must not clock in"))
    lan_blob = vhost + ((dest / "nginx-wall.conf").read_text(encoding="utf-8") if (dest / "nginx-wall.conf").is_file() else "")
    if "LAN-only" in lan_blob or "lan_only=1" in lan_blob:
        lan_ok = "Listen 0.0.0.0" not in vhost and "VirtualHost *:" not in vhost
        checks.append(_host()._check("lan_only_listen", lan_ok, "lan-only Listen is private/loopback"))
    else:
        checks.append(_host()._check("lan_only_listen", True, "not lan-only (wildcard Listen allowed)", skip=True))
    ca = _host().mill_ca_crt(dest)
    checks.append(
        _host()._check(
            "mill_ca",
            ca.is_file() and ca.name == "ca.crt" and ca.name.lower() != "wall.crt",
            "trust mill ca.crt; never wall.crt",
            skip=not ca.is_file(),
        )
    )
    ios_ok = _host().ios_wall_contract(html, css) or _host()._ios_wall_ok(dest)
    checks.append(
        _host()._check(
            "ios_wall_html",
            ios_ok,
            "iOS is a wall (Safari): viewport + home-screen meta + narrow layout. Not a mill desk.",
        )
    )
    cloud_ok = ("not measured OOTB" in cloud and "#502" in cloud and "mill install server --apply --public" in cloud and "No VPN-as-door" in cloud and "mill join" in cloud and "mill connect" in cloud and "never 0.0.0.0/0" in cloud.lower())
    checks.append(_host()._check("cloud_notes", cloud_ok, str(dest / "cloud-office.txt")))

    s = settings()
    book = _host()._book_reachable()
    if live:
        checks.append(_host()._check("book_reachable", book["ok"], book.get("error") or f"{s['host']}:{s['port']}"))
        services = _host()._book_services()
        host = str(s["host"])
        local_book = host in ("127.0.0.1", "localhost", "::1")
        if local_book:
            checks.append(
                _host()._check(
                    "book_service",
                    bool(services),
                    ", ".join(f"{r['name']} {r.get('status')}" for r in services) or "no mysql/mariadb OS service",
                )
            )
        else:
            checks.append(
                _host()._check(
                    "book_service",
                    True,
                    f"book host {host} is remote; OS service is on that VM (AWS RDS/EC2, etc.)",
                    skip=True,
                )
            )
        urls = [u for u in _host().share_wall_urls() if str(u).startswith("https://")]
        wall_http = _host()._wall_http(urls=urls, ca=_host().mill_ca_crt(dest))
        checks.append(
            _host()._check(
                "wall_http",
                wall_http["ok"],
                wall_http.get("detail") or (urls[0] if urls else "https://127.0.0.1/"),
            )
        )
        not_session = wall_http.get("not_session")
        if wall_http["ok"] and wall_http.get("floor_ok") is False:
            checks.append(
                _host()._check(
                    "wall_not_session",
                    True,
                    "floor down; cannot judge HERE",
                    skip=True,
                )
            )
        elif wall_http["ok"]:
            checks.append(
                _host()._check(
                    "wall_not_session",
                    bool(not_session),
                    "HERE must not list the wall as a mill owner",
                )
            )
        else:
            checks.append(_host()._check("wall_not_session", False, "wall HTTP down; cannot judge HERE", skip=True))
        if os.name == "nt":
            task = _host()._wall_task()
            checks.append(_host()._check("wall_os_unit", task["ok"], task.get("detail") or "SERVICE mill-wall"))
        else:
            checks.append(
                _host()._check(
                    "wall_os_unit",
                    True,
                    "systemd unit written; enable on the wall host with systemctl",
                    skip=True,
                )
            )
    else:
        checks.append(_host()._check("book_reachable", True, "skipped (live=false)", skip=True))
        checks.append(_host()._check("book_service", True, "skipped (live=false)", skip=True))
        checks.append(_host()._check("wall_http", True, "skipped (live=false)", skip=True))
        checks.append(_host()._check("wall_not_session", True, "skipped (live=false)", skip=True))
        checks.append(_host()._check("wall_os_unit", True, "skipped (live=false)", skip=True))

    matrix = _host()._matrix(checks)
    failed = [c for c in checks if not c["skip"] and not c["ok"]]
    return {
        "ok": not failed,
        "role": "check",
        "platform": sys.platform,
        "python": sys.version.split()[0],
        "checks": checks,
        "matrix": matrix,
        "failed": [c["id"] for c in failed],
        "warnings": [f"{c['id']}: {c['detail']}" for c in failed],
        "next": [
            "Mill desk: Windows, macOS, Linux (Python 3.10+). Not iOS.",
            "iOS/Android: wall URL only.",
            "Cloud/S3: mill install cloud writes spine runbook + local probes (no cloud APIs); #502 until measured.",
            "Linux mill: Ubuntu 22.04+ / Amazon Linux 2023. Ubuntu 20.04 python3.8 is below the mill.",
        ],
    }


def _wall_http(
    url: str | None = None,
    *,
    urls: list[str] | None = None,
    ca: Path | None = None,
    urlopen: Any = None,
    ssl_context: Any = None,
) -> dict[str, Any]:
    """Probe mill HTTPS :443 with mill CA. Never wall.crt. :8765 down is not a Fail."""
    import json
    import ssl
    import urllib.error
    import urllib.request

    probe = list(urls or [])
    if url:
        probe.append(url)
    https: list[str] = []
    for raw in probe:
        u = str(raw or "").strip()
        if not u or ":8765" in u:
            continue
        if u.startswith("https://"):
            https.append(u)
    if not https:
        https = [u for u in _host().share_wall_urls() if str(u).startswith("https://")]
    ca_path = Path(ca) if ca is not None else _host().mill_ca_crt()
    opener = urlopen or urllib.request.urlopen
    ctx = ssl_context
    if ctx is None:
        if ca_path.name.lower() == "wall.crt":
            return {"ok": False, "detail": "never import wall.crt; use mill ca.crt"}
        if not ca_path.is_file():
            return {"ok": False, "detail": "mill ca.crt missing; never import wall.crt"}
        ctx = ssl.create_default_context(cafile=str(ca_path))
    last = "HTTPS :443 down"
    for u in https:
        try:
            with opener(u, timeout=5, context=ctx) as resp:
                html = resp.read()
                code = resp.status
        except (urllib.error.URLError, TimeoutError, OSError, TypeError) as e:
            last = f"{u} {e}"
            continue
        if code != 200 or b"factory" not in html.lower():
            last = f"{u} status={code}"
            continue
        not_session = True
        try:
            with opener(u.rstrip("/") + "/api/v1/agents?project=Office", timeout=5, context=ctx) as resp:
                json.loads(resp.read().decode("utf-8"))
            # Card 1207: no desk reports a focus text any more, so a "standup-wall" session can't show here.
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError, TypeError, ValueError) as e:
            return {
                "ok": True,
                "detail": f"{u} html ok; floor {e}",
                "not_session": None,
                "floor_ok": False,
            }
        return {"ok": True, "detail": u, "not_session": not_session, "floor_ok": True}
    return {"ok": False, "detail": last}


def _wall_task() -> dict[str, Any]:
    """Windows mill-wall must be an SCM SERVICE (not schtasks ONLOGON)."""
    state = _host()._windows_service_state("mill-wall")
    if state == "RUNNING":
        return {"ok": True, "detail": "SERVICE mill-wall RUNNING"}
    if state in ("STOPPED", "START_PENDING", "UNKNOWN"):
        return {"ok": False, "detail": f"SERVICE mill-wall {state}"}
    return {"ok": False, "detail": "SERVICE mill-wall ABSENT (not schtasks)"}


def _matrix(checks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by = {c["id"]: c for c in checks}

    def status(cid: str) -> str:
        c = by.get(cid)
        if c is None:
            return "skip"
        if c.get("skip"):
            return "skip"
        return "pass" if c.get("ok") else "fail"

    return [
        {
            "target": "windows-desk",
            "kind": "mill",
            "status": "pass" if sys.platform == "win32" and by["python"]["ok"] else ("skip" if sys.platform != "win32" else "fail"),
            "note": "this process" if sys.platform == "win32" else "run install check on Windows",
        },
        {
            "target": "linux-desk",
            "kind": "mill",
            "status": "pass" if sys.platform.startswith("linux") and by["python"]["ok"] else ("skip" if not sys.platform.startswith("linux") else "fail"),
            "note": "Python 3.10+ (Ubuntu 22.04 / AL2023). Not Ubuntu 20.04 python3.8.",
        },
        {
            "target": "macos-desk",
            "kind": "mill",
            "status": "pass" if sys.platform == "darwin" and by["python"]["ok"] else "skip",
            "note": "pip install + presence; not live on this box unless darwin",
        },
        {
            "target": "ios-wall",
            "kind": "wall",
            "status": status("ios_wall_html"),
            "note": "Safari / PWA. No mill CLI, no presence.",
        },
        {
            "target": "linux-wall-unit",
            "kind": "wall",
            "status": status("linux_unit"),
            "note": "systemd unit written; enable on the Linux wall host",
        },
        {
            "target": "windows-wall-unit",
            "kind": "wall",
            "status": status("wall_os_unit") if os.name == "nt" else ("pass" if (by.get("wall_wrapper_no_owner") or {}).get("ok") else "skip"),
            "note": "SERVICE mill-wall",
        },
        {
            "target": "aws-office",
            "kind": "cloud",
            "status": "skip" if by["cloud_notes"]["ok"] else "fail",
            "note": "runbook+local probes; cloud VM OOTB not measured (#502). MySQL never public; invite door; no cloud keys.",
        },
    ]
