"""Desk webhook URL, key and host checks: https only, wake_hosts allowlist, no IP
literal, no dot segments, and every resolved address public.

Split out of agent_coord/server/wake.py with no behavior change.
"""
from __future__ import annotations

import json
import os
import threading
import urllib.request
from typing import Any


_OWNER_DICT: dict | None = None


class _OwnerView:
    """Attribute access to one wake module's namespace dict."""

    __slots__ = ("_ns",)

    def __init__(self, ns: dict) -> None:
        object.__setattr__(self, "_ns", ns)

    def __getattr__(self, name: str):
        try:
            return self._ns[name]
        except KeyError:
            raise AttributeError(name) from None


def _wake():
    """The wake module these names belong to, looked up per call.

    Every name that lived at the top of the former wake.py is read through it,
    so a test or caller that patches or replaces agent_coord.server.wake.<name>
    is seen here exactly as when the code lived in wake.py. The namespace dict
    is used, so a copy of the package __init__ loaded from __file__ under
    another module name (not in sys.modules) still resolves to its own state.
    """
    ns = _OWNER_DICT
    if ns is None:
        import sys

        ns = sys.modules["agent_coord.server.wake"].__dict__
    return _OwnerView(ns)


WAKE_HOSTS_DEFAULT = "api2.cursor.sh/automations/webhook/"
NOTE_MAX = 500
WAKE_TIMEOUT_S = 8.0
KEY_MAX = 512
URL_MAX = 512


class WakeRefused(ValueError):
    """A wake input refused before anything is stored. The text never holds the key."""


def wake_hosts() -> list[tuple[str, str]]:
    """(host, path prefix) pairs from the wall's wake_hosts setting (comma list)."""
    try:
        from agent_coord.config import settings

        raw = str(settings().get("wake_hosts") or "")
    except Exception:
        raw = os.environ.get("AGENT_COORD_WAKE_HOSTS") or ""
    raw = raw.strip() or _wake().WAKE_HOSTS_DEFAULT
    out: list[tuple[str, str]] = []
    for part in raw.split(","):
        item = part.strip().lower()
        if not item:
            continue
        if "://" in item:
            item = item.split("://", 1)[1]
        host, _, path = item.partition("/")
        if host:
            out.append((host, "/" + path))
    return out


def _allow_text(allow: list[tuple[str, str]]) -> str:
    return ", ".join(h + p for h, p in allow) or "none"


def allow_step(host: str, allow: list[tuple[str, str]]) -> str:
    """The exact host-Admin step that adds HOST/<prefix>/ to wake_hosts (#619).

    Names where this wall reads the setting: the env var when it is set (it wins
    over the file, and the service reads it at start), else the config file
    (read on every join, no restart). Never a real path, never the URL path.
    """
    listed = ",".join(h + p for h, p in allow)
    value = (listed + "," if listed else "") + f"{host}/<webhook path prefix>/"
    if (os.environ.get("AGENT_COORD_WAKE_HOSTS") or "").strip():
        return (
            f"the host Admin sets AGENT_COORD_WAKE_HOSTS={value} in the mill-wall service "
            "environment on the wall host and must restart mill-wall, then this mill join runs again"
        )
    where = (
        "the file named by AGENT_COORD_CONFIG"
        if (os.environ.get("AGENT_COORD_CONFIG") or "").strip()
        else "~/.mill/config.toml of the account mill-wall runs as"
    )
    return (
        f'the host Admin puts the line wake_hosts = "{value}" in {where} on the wall host '
        "(read on the next join, no restart), then this mill join runs again"
    )


def _ip_literal(host: str) -> bool:
    import ipaddress

    h = host.strip("[]")
    try:
        ipaddress.ip_address(h)
        return True
    except ValueError:
        pass
    # Integer, hex and dotted-octal spellings that resolvers still accept as an address.
    import re

    labels = h.split(".")
    return all(re.fullmatch(r"(?i)0x[0-9a-f]+|[0-9]+", lab or "x") for lab in labels)


def _climbs(path: str) -> bool:
    """True when a URL path could leave its prefix: a . or .. segment, a backslash,
    or an encoded slash or backslash, at any depth of percent-encoding."""
    import re
    from urllib.parse import unquote

    p = path
    for _ in range(5):
        if re.search(r"(?i)%(?:2f|5c)", p) or "\\" in p:
            return True
        if any(seg in (".", "..") for seg in p.split("/")):
            return True
        q = unquote(p)
        if q == p:
            return False
        p = q
    return True  # still encoded after five layers: refuse rather than guess


def looks_like_key(text: str) -> bool:
    t = str(text or "").strip()
    return bool(t) and "/" not in t and (
        t.lower().startswith(("bearer ", "authorization", "crsr_")) or (" " not in t and "." not in t and len(t) >= 16)
    )


def check_url(raw: str, *, allow_only: bool = True) -> tuple[str, str]:
    """(url, host) for a wake URL this wall may POST to, or WakeRefused naming the fix.

    https only, no user or password, default port, host and path prefix on the
    wake_hosts allowlist, never an IP literal. The message never repeats the path.
    """
    from urllib.parse import urlsplit

    url = str(raw or "").strip().strip("'\"").strip()
    if not url:
        raise _wake().WakeRefused("join: URL required: --webhook-url URL or --webhook-url-file PATH (the routine's webhook URL)")
    if _wake().looks_like_key(url):
        raise _wake().WakeRefused(
            "join: that looks like the key, not the URL; the URL starts with https://. "
            "Put the key in --webhook-key-file, --webhook-key-env or --webhook-key-stdin"
        )
    if len(url) > _wake().URL_MAX or any(ord(ch) <= 32 or ord(ch) > 126 for ch in url):
        raise _wake().WakeRefused(f"join: URL must be one line of plain ASCII up to {_wake().URL_MAX} characters")
    parts = urlsplit(url)
    scheme = (parts.scheme or "").lower()
    if scheme != "https":
        raise _wake().WakeRefused(
            f"join: https only (got {scheme or 'no scheme'}); copy the https:// webhook URL from the routine"
        )
    if parts.username or parts.password or "@" in parts.netloc:
        raise _wake().WakeRefused("join: a URL with a user or password is refused; the key goes in --webhook-key-file")
    host = (parts.hostname or "").lower().rstrip(".")
    try:
        port = parts.port
    except ValueError:
        port = -1
    if not host or _wake()._ip_literal(host):
        raise _wake().WakeRefused("join: the URL must name a host, not an IP address")
    if port not in (None, 443):
        raise _wake().WakeRefused("join: the URL must use the default https port")
    if parts.fragment:
        raise _wake().WakeRefused("join: drop the #fragment from the URL")
    if _wake()._climbs(parts.path or "/"):
        # Before the prefix check: /allowed/prefix/../../elsewhere must not pass as the prefix.
        raise _wake().WakeRefused(
            "join: the URL path has a dot segment (. or ..), or an encoded slash, backslash or dot "
            "that hides one; copy the webhook URL from the routine again"
        )
    if not allow_only:
        # The desk side checks the shape; only the wall knows its allowlist.
        return url, host
    allow = _wake().wake_hosts()
    path = parts.path or "/"
    if not any(host == h and path.startswith(p) for h, p in allow):
        step = _wake().allow_step(host, allow)
        mine = [p for h, p in allow if h == host]
        if mine:
            raise _wake().WakeRefused(
                f"join: that path on {host} is not a webhook path this wall allows "
                f"(allowed on {host}: {', '.join(mine)}); copy the webhook URL from the routine again. "
                f"If it is a new webhook path, {step}"
            )
        raise _wake().WakeRefused(
            f"join: host {host} is not on this wall's wake allowlist (allowed: {_wake()._allow_text(allow)}). "
            f"To allow it, {step}"
        )
    return url, host


def normalize_key(raw: str) -> str:
    """The bare key from what a person copies: the key, Bearer KEY, or a whole header line.

    WakeRefused for an empty value, a URL, or text that is not one plain token.
    """
    import re

    text = str(raw or "").strip().strip("'\"").strip()
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if len(lines) > 1:
        raise _wake().WakeRefused("join: the key is one line; put only the key (or its Authorization line) in the file")
    text = lines[0] if lines else ""
    text = re.sub(r"(?i)^(?:authorization|x-automation-key)\s*:\s*", "", text).strip()
    text = re.sub(r"(?i)^bearer(?:\s+|$)", "", text).strip().strip("'\"").strip()
    if not text:
        raise _wake().WakeRefused("join: key required: --webhook-key-file PATH, --webhook-key-env NAME or --webhook-key-stdin (the routine's key)")
    if text.lower().startswith(("http://", "https://")):
        raise _wake().WakeRefused("join: that is a URL, not the key; the URL goes in --webhook-url or --webhook-url-file")
    if len(text) > _wake().KEY_MAX or len(text) < 8 or not re.fullmatch(r"[!-~]+", text):
        raise _wake().WakeRefused("join: the key must be one plain token (8 to 512 visible ASCII characters, no spaces)")
    return text


def _addrs(host: str) -> list[str]:
    import socket

    return sorted({str(info[4][0]) for info in socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)})


def public_host(host: str) -> bool:
    """True when the host resolves and every address is public (no private, loopback, link-local)."""
    import ipaddress

    try:
        got = _wake()._addrs(host)
    except Exception:
        return False
    if not got:
        return False
    for a in got:
        try:
            ip = ipaddress.ip_address(a.split("%", 1)[0])
        except ValueError:
            return False
        if not ip.is_global:
            return False
    return True
