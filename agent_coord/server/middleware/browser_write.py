"""Browser write origin check (cards 749, 817): refuse a cross-origin browser
write that carries no credential header.

Split out of agent_coord/server/middleware.py with no behavior change.
"""
from __future__ import annotations

import hashlib
import html
import re
import json
import os
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from agent_coord.server.redact import err_text
from urllib.parse import parse_qs, urlparse

from agent_coord.const import (
    CONST_DESK,
    CONST_MAIL,
    CONST_TODO,
)
from agent_coord.helpers.errors import CoordError
from agent_coord.server.book import Book
from agent_coord.lib.observe import parse_roots


_OWNER_DICT: dict | None = None


class _OwnerView:
    """Attribute access to one middleware module's namespace dict."""

    __slots__ = ("_ns",)

    def __init__(self, ns: dict) -> None:
        object.__setattr__(self, "_ns", ns)

    def __getattr__(self, name: str):
        try:
            return self._ns[name]
        except KeyError:
            raise AttributeError(name) from None


def _mw():
    """The middleware module these names belong to, looked up per call.

    Every name that lived at the top of the former middleware.py is read through
    it, so a test or caller that patches or replaces
    agent_coord.server.middleware.<name> is seen here exactly as when the code
    lived in middleware.py. The namespace dict is used, so a copy of the package
    __init__ loaded from __file__ under another module name still resolves to
    its own state.
    """
    ns = _OWNER_DICT
    if ns is None:
        import sys

        ns = sys.modules["agent_coord.server.middleware"].__dict__
    return _OwnerView(ns)


_SAFE_METHODS = ("GET", "HEAD", "OPTIONS")
_CRED_HEADERS = ("Authorization", "PRIVATE-TOKEN", "X-Mill-Invite")


def _has_session_cookie(headers) -> bool:
    from agent_coord.server.glance import GLANCE_COOKIE

    for part in (headers.get("Cookie") or "").split(";"):
        name = part.strip().partition("=")[0].strip()
        if name == GLANCE_COOKIE or name.startswith("factory-door"):
            return True
    return False


def _host_port(host: str, scheme: str) -> tuple[str, int] | None:
    from urllib.parse import urlsplit

    try:
        parts = urlsplit("//" + (host or "").strip())
        name = (parts.hostname or "").lower()
        port = parts.port or (443 if scheme == "https" else 80)
    except ValueError:
        return None
    return (name, port) if name else None


def origin_matches(origin: str, headers, peer: str) -> bool:
    """True when Origin names this wall: the Host header, or X-Forwarded-Host and
    X-Forwarded-Proto when the TCP peer is a trusted proxy (allow.trusted_proxies).
    The installed edge keeps Host and sends no proto, so the port defaults from
    the Origin's own scheme."""
    from urllib.parse import urlsplit

    from agent_coord.server.allow import _in_rules, trusted_proxies

    try:
        want = urlsplit((origin or "").strip())
        o_scheme = (want.scheme or "").lower()
        o_host = (want.hostname or "").lower()
        o_port = want.port or (443 if o_scheme == "https" else 80)
    except ValueError:
        return False
    if o_scheme not in ("http", "https") or not o_host:
        return False
    host = (headers.get("Host") or "").strip()
    proto = ""
    if _in_rules(peer, trusted_proxies()):
        host = (headers.get("X-Forwarded-Host") or "").split(",")[0].strip() or host
        proto = (headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
    if proto and proto != o_scheme:
        return False
    got = _mw()._host_port(host, proto or o_scheme)
    return got == (o_host, o_port)


def _browser_write_signal(headers) -> bool:
    """True when the write looks like a browser: session cookie, Origin, or Sec-Fetch-Site.

    A bare CLI post (open-house join on a path door) sends none of these and
    stays open. A cross-site page always sends Origin or Sec-Fetch-Site.
    """
    if _mw()._has_session_cookie(headers):
        return True
    if (headers.get("Origin") or "").strip():
        return True
    if (headers.get("Sec-Fetch-Site") or "").strip():
        return True
    return False


def browser_write_refusal(command: str, headers, peer: str) -> tuple[int, str]:
    """(status, reason) when a browser write is refused, else (0, "").

    A write (any method but GET, HEAD, OPTIONS) that looks like a browser
    (door/glance session cookie, Origin, or Sec-Fetch-Site) and carries no
    credential header must be application/json (a cross-origin page cannot
    send that without a CORS preflight, which the wall never grants) and
    same-origin: Sec-Fetch-Site same-origin, an Origin that matches the
    wall, or the X-Mill-Wall header. Bearer / invite / PRIVATE-TOKEN and a
    bare CLI post with no browser signal are unchanged (cards 749, 817).
    """
    if (command or "").upper() in _mw()._SAFE_METHODS or not _mw()._browser_write_signal(headers):
        return 0, ""
    if any((headers.get(h) or "").strip() for h in _mw()._CRED_HEADERS):
        return 0, ""
    ctype = (headers.get("Content-Type") or "").split(";")[0].strip().lower()
    if ctype != "application/json":
        return 415, "a browser write must be Content-Type application/json"
    site = (headers.get("Sec-Fetch-Site") or "").strip().lower()
    if site in ("cross-site", "same-site"):
        return 403, "cross-origin write refused"
    if site == "same-origin":
        return 0, ""
    origin = (headers.get("Origin") or "").strip()
    if origin:
        return (0, "") if _mw().origin_matches(origin, headers, peer) else (403, "cross-origin write refused")
    if (headers.get("X-Mill-Wall") or "").strip():
        return 0, ""
    return 403, "a browser write needs a same-origin Origin or X-Mill-Wall"


def cookie_write_refusal(command: str, headers, peer: str) -> tuple[int, str]:
    """Alias kept for card 749 callers; same rule as browser_write_refusal (card 817)."""
    return _mw().browser_write_refusal(command, headers, peer)


def _refuse_cookie_write(handler: _mw().BaseHTTPRequestHandler) -> bool:
    """Answer a refused browser write (cards 749, 817); True when refused."""
    peer = str((getattr(handler, "client_address", None) or ("", 0))[0] or "")
    code, why = _mw().browser_write_refusal(getattr(handler, "command", "") or "", handler.headers, peer)
    if not code:
        return False
    handler._send(code, _mw()._json({"error": why}), "application/json; charset=utf-8")
    return True


