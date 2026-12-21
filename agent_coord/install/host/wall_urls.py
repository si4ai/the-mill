"""Shared wall URLs, session hash on a URL, and the host from a wall URL.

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


def share_wall_urls(
    *,
    public_bind: str = "127.0.0.1",
    public: bool = False,
    private_ips: list[str] | None = None,
) -> list[str]:
    """Reachable Wall share URLs for HUMAN next_steps. Lead with LAN (or WAN); never localhost-first."""
    from agent_coord.server.netbind import is_private_ip, is_wildcard_bind, private_ipv4s

    bind = (public_bind or "").strip() or "127.0.0.1"
    lan = [
        ip
        for ip in (list(private_ips) if private_ips is not None else private_ipv4s())
        if ip and not str(ip).startswith("127.")
    ]
    urls: list[str] = []
    loop = bind in ("127.0.0.1", "localhost", "::1") or bind.startswith("127.")
    wild = is_wildcard_bind(bind)

    # Concrete non-loopback host (LAN IP, WAN IP, or hostname) leads when given or --public.
    if not loop and not wild:
        urls.append(f"https://{bind}/")
    elif public and not loop and not wild:
        urls.append(f"https://{bind}/")
    if not urls and lan:
        urls.append(f"https://{lan[0]}/")
    for ip in lan:
        u = f"https://{ip}/"
        if u not in urls:
            urls.append(u)
    local = "https://127.0.0.1/"
    if local not in urls:
        urls.append(local)
    # Never lead with localhost when another URL exists.
    if len(urls) > 1 and urls[0] == local:
        urls = [u for u in urls if u != local] + [local]
    return urls


def with_session_hash(url: str) -> str:
    """Human share URL fragment #session. Probe URLs stay unhashed."""
    u = (url or "").strip()
    if not u or "#session" in u:
        return u
    if "#" in u:
        return u
    return u.rstrip("/") + "/#session"


def host_from_wall_url(raw: str) -> str:
    """https://office-lan/#session or a bare host -> hostname. Any LAN address."""
    from urllib.parse import urlparse

    s = (raw or "").strip()
    if not s:
        return ""
    if "://" not in s:
        s = "https://" + s
    return (urlparse(s).hostname or "").strip()
