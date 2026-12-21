"""Mill CA and wall leaf certs, browser trust note, current-user trust, firewall.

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


def _lan_sans() -> str:
    names = ["DNS:localhost", "DNS:wall.local", "IP:127.0.0.1"]
    try:
        host = socket.gethostbyname(socket.gethostname())
        if host and not host.startswith("127."):
            names.append(f"IP:{host}")
    except OSError:
        pass
    extra = (os.environ.get("AGENT_COORD_WALL_IPS") or "").replace(";", ",")
    for raw in extra.split(","):
        ip = raw.strip()
        if ip and f"IP:{ip}" not in names and f"DNS:{ip}" not in names:
            names.append(f"IP:{ip}" if ip[:1].isdigit() else f"DNS:{ip}")
    return ",".join(names)


def _openssl_env(openssl: Path) -> dict[str, str]:
    env = os.environ.copy()
    cnf = openssl.parent.parent / "conf" / "openssl.cnf"
    if cnf.is_file():
        env["OPENSSL_CONF"] = str(cnf)
    return env


def _wall_leaf_issued_by_ca(openssl: Path, leaf: Path, ca: Path, env: dict[str, str]) -> bool:
    """True when wall.crt verifies against mill CA (not a leftover self-signed leaf)."""
    if not leaf.is_file() or not ca.is_file():
        return False
    run = subprocess.run(
        [str(openssl), "verify", "-CAfile", str(ca), str(leaf)],
        capture_output=True,
        text=True,
        env=env,
    )
    out = ((run.stdout or "") + (run.stderr or "")).strip()
    return run.returncode == 0 and "OK" in out


def browser_trust_note(trust: list[str]) -> str:
    """What the human should do with the OS certificate prompt. Never wall.crt."""
    blob = " ".join(trust)
    if "system store" in blob and "trusted mill CA" in blob:
        return (
            "The mill CA is in the system trust store. Restart the browser. "
            "Do not import wall.crt."
        )
    if "trusted mill CA" in blob:
        return (
            "Windows asked to trust the mill CA (mill-wall-ca). Accept that prompt. "
            "Restart the browser. Do not import wall.crt."
        )
    if "already in CurrentUser Root" in blob:
        return (
            "This mill CA is already trusted for this user. Restart the browser if it was open. "
            "Do not import wall.crt."
        )
    if "trust mill CA failed" in blob or "trust skipped" in blob:
        return (
            "mill join could not trust ca.crt. Accept the mill CA prompt if it appears, "
            "or import ca.crt into this user. Do not import wall.crt. Restart the browser."
        )
    return "mill join trusts ca.crt for this user (never wall.crt). Restart the browser."


def _trust_mill_ca_current_user(ca_crt: Path) -> list[str]:
    """Trust mill CA in CurrentUser Root (Windows). Idempotent. Never import wall.crt."""
    if os.name != "nt":
        return []
    if not ca_crt.is_file():
        return ["trust skipped: no ca.crt"]
    ps_thumb = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-Command",
            "(New-Object System.Security.Cryptography.X509Certificates.X509Certificate2('"
            + str(ca_crt).replace("'", "''")
            + "')).Thumbprint",
        ],
        capture_output=True,
        text=True,
    )
    thumb = (ps_thumb.stdout or "").strip().upper().replace(" ", "")
    if thumb and ps_thumb.returncode == 0:
        check = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-Command",
                "if (Get-ChildItem Cert:\\CurrentUser\\Root | Where-Object { $_.Thumbprint -eq '"
                + thumb
                + "' }) { 'YES' } else { 'NO' }",
            ],
            capture_output=True,
            text=True,
        )
        if "YES" in (check.stdout or ""):
            return ["mill CA already in CurrentUser Root (" + thumb[:8] + "...)"]
    run = subprocess.run(
        ["certutil", "-user", "-addstore", "Root", str(ca_crt)],
        capture_output=True,
        text=True,
    )
    msg = ((run.stdout or "") + "\n" + (run.stderr or "")).strip().replace("\n", " ")[:200]
    if run.returncode == 0:
        return ["trusted mill CA in CurrentUser Root (" + (msg or "ok") + ")"]
    return ["trust mill CA failed: " + (msg or ("exit " + str(run.returncode)))]


def _ensure_mill_ca(ssl_dir: Path, openssl: Path, env: dict[str, str]) -> tuple[Path, Path]:
    """Persistent mill CA (CN=mill-wall-ca, 3650d). Never overwrite existing CA files."""
    ca_crt, ca_key = ssl_dir / "ca.crt", ssl_dir / "ca.key"
    if ca_crt.is_file() and ca_key.is_file():
        return ca_crt, ca_key
    subprocess.run(
        [
            str(openssl),
            "req",
            "-x509",
            "-nodes",
            "-newkey",
            "rsa:2048",
            "-days",
            "3650",
            "-keyout",
            str(ca_key),
            "-out",
            str(ca_crt),
            "-subj",
            "/CN=mill-wall-ca",
            "-addext",
            "basicConstraints=critical,CA:TRUE",
            "-addext",
            "keyUsage=critical,keyCertSign,cRLSign",
        ],
        check=True,
        env=env,
        capture_output=True,
        text=True,
    )
    return ca_crt, ca_key


def _mint_wall_leaf(
    ssl_dir: Path,
    openssl: Path,
    env: dict[str, str],
    ca_crt: Path,
    ca_key: Path,
    crt: Path,
    key: Path,
) -> None:
    """Mint wall.crt/wall.key as a leaf signed by the mill CA (SAN = _lan_sans())."""
    csr = ssl_dir / "wall.csr"
    sans = _host()._lan_sans()
    subprocess.run(
        [
            str(openssl),
            "req",
            "-nodes",
            "-newkey",
            "rsa:2048",
            "-keyout",
            str(key),
            "-out",
            str(csr),
            "-subj",
            "/CN=wall.local",
            "-addext",
            f"subjectAltName={sans}",
        ],
        check=True,
        env=env,
        capture_output=True,
        text=True,
    )
    ext = ssl_dir / "wall_leaf.ext"
    ext.write_text(
        "basicConstraints=CA:FALSE\n"
        "keyUsage=digitalSignature,keyEncipherment\n"
        "extendedKeyUsage=serverAuth\n"
        f"subjectAltName={sans}\n",
        encoding="utf-8",
    )
    try:
        subprocess.run(
            [
                str(openssl),
                "x509",
                "-req",
                "-in",
                str(csr),
                "-CA",
                str(ca_crt),
                "-CAkey",
                str(ca_key),
                "-CAcreateserial",
                "-out",
                str(crt),
                "-days",
                "825",
                "-extfile",
                str(ext),
            ],
            check=True,
            env=env,
            capture_output=True,
            text=True,
        )
    finally:
        try:
            csr.unlink(missing_ok=True)
        except OSError:
            pass
        try:
            ext.unlink(missing_ok=True)
        except OSError:
            pass


def _make_wall_cert(ssl_dir: Path, openssl: Path) -> tuple[Path, Path]:
    """Ensure mill CA + CA-signed wall leaf. Windows: trust CA in CurrentUser Root (not wall.crt)."""
    ssl_dir.mkdir(parents=True, exist_ok=True)
    crt, key = ssl_dir / "wall.crt", ssl_dir / "wall.key"
    env = _host()._openssl_env(openssl)
    ca_crt, ca_key = _host()._ensure_mill_ca(ssl_dir, openssl, env)
    if not (crt.is_file() and key.is_file() and _host()._wall_leaf_issued_by_ca(openssl, crt, ca_crt, env)):
        _host()._mint_wall_leaf(ssl_dir, openssl, env, ca_crt, ca_key, crt, key)
    if os.name == "nt":
        _host()._trust_mill_ca_current_user(ca_crt)
    return crt, key


def _firewall_https() -> list[str]:
    # WSL/Linux: never bare `powershell` (FileNotFoundError). Windows: powershell.exe only.
    if os.name != "nt":
        return ["firewall skipped (non-Windows)"]
    out: list[str] = []
    for port, name in ((443, "mill wall 443"), (80, "mill wall 80")):
        run = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-Command",
                f"New-NetFirewallRule -DisplayName '{name}' -Direction Inbound "
                f"-Protocol TCP -LocalPort {port} -Action Allow -Profile Private "
                "-ErrorAction SilentlyContinue | Out-Null",
            ],
            capture_output=True,
            text=True,
        )
        if run.returncode == 0:
            out.append(f"firewall {port} Private")
    return out
