"""Error and not-found replies: the HTML error page, when a request wants it,
Nest board paths, the 404 reply, error ids, and the fail-closed 500.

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


_ERROR_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="dark">
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
<title>{title}</title>
<style>
  html, body {{ margin: 0; min-height: 100%; background:
    radial-gradient(900px 420px at 8% -12%, rgba(228,181,106,.10), transparent 55%),
    #080a0d; color: #e8eef5;
    font-family: "Segoe UI Variable Text", "Segoe UI", system-ui, sans-serif; }}
  body {{ display: flex; align-items: center; justify-content: center; padding: 1.5rem; }}
  main {{ max-width: 32rem; }}
  p.mark {{ display: flex; align-items: center; gap: .55rem; margin: 0 0 1rem;
    letter-spacing: .2em; color: #e4b56a; font-size: 14px; font-weight: 700; }}
  .mill-mark {{ width: 14px; height: 14px; border: 2px solid #e4b56a; border-radius: 50%;
    box-shadow: 0 0 10px rgba(228,181,106,.35); position: relative; }}
  .mill-mark::before {{ content: ""; position: absolute; inset: 2px;
    border: 2px solid #e4b56a; border-radius: 50%; border-right-color: transparent; }}
  h1 {{ font-size: 1.7rem; font-weight: 600; letter-spacing: 0; margin: 0 0 .6rem; }}
  p.detail {{ color: #8d99a8; margin: 0; line-height: 1.5; }}
</style>
</head>
<body>
<main>
  <p class="mark"><span class="mill-mark" aria-hidden="true"></span>THE MILL</p>
  <h1>{heading}</h1>
  <p class="detail">{detail}</p>
</main>
</body>
</html>
"""


def _html_error(heading: str, detail: str) -> bytes:
    page = _mw()._ERROR_PAGE.format(
        title=_mw().html.escape(heading),
        heading=_mw().html.escape(heading),
        detail=_mw().html.escape(detail),
    )
    return page.encode("utf-8")


def _wants_error_page(handler: _mw().BaseHTTPRequestHandler) -> bool:
    """A document navigation. API and asset requests keep a short body."""
    try:
        accept = (handler.headers.get("Accept") or "").lower()
    except Exception:
        return False
    path = _mw().urlparse(getattr(handler, "path", "") or "").path
    if path.startswith(("/api", "/mill", "/ws")):
        return False
    return "text/html" in accept



def _is_nest_board_path(path: str) -> bool:
    """True when Hub should serve Nest board HTML (SPA deep-link fallthrough).

    Exact: /, /board, /index.html, /welcome.
    Prefix families: /project, /station, /role (optional slug).
    Boundary-safe: /project matches; /projectfoo does not.
    Never SPA-fallthrough static-looking assets (stale relative mail/mail.js
    under /project/... must not return board HTML -> Unexpected token '<').
    Root /mail/*.js is served by static lookup, not this helper.
    """
    if path in ("/", "/board", "/index.html", "/welcome"):
        return True
    # Asset suffixes never get Nest board HTML (fall through to static/404).
    suf = _mw().Path(path).suffix.lower()
    if suf in {
        ".js",
        ".css",
        ".map",
        ".svg",
        ".png",
        ".ico",
        ".woff",
        ".woff2",
        ".json",
        ".txt",
        ".md",
    }:
        return False
    for prefix in ("/project", "/station", "/role"):
        if path == prefix or path.startswith(prefix + "/"):
            return True
    return False


def _send_not_found(handler: _mw().BaseHTTPRequestHandler, *, closed: bool) -> None:
    if _mw()._wants_error_page(handler):
        if closed:
            heading = "This address is not open"
            detail = "Open the invite link you were given."
        else:
            heading = "That page is not here"
            detail = "The wall has no page at this address."
        handler._send(404, _mw()._html_error(heading, detail), "text/html; charset=utf-8")
        return
    handler._send(404, b"not found\n", "text/plain; charset=utf-8")


def error_id(exc: BaseException, where: str) -> str:
    """Log the exception under a fresh opaque id and return the id for the client."""
    eid = _mw().secrets.token_hex(6)
    try:
        from agent_coord.server.push import api_log

        api_log(f"500 error_id={eid} {where} {type(exc).__name__}: {exc}")
    except Exception:
        pass
    return eid



def _fail_closed(handler: _mw().BaseHTTPRequestHandler, exc: BaseException) -> None:
    """One bad route must fail that request closed - never kill the 18765 listener.

    The client gets a fixed message and an error id; the text stays in the server log.
    """
    try:
        where = f"{getattr(handler, 'command', '') or ''} {_mw().urlparse(getattr(handler, 'path', '') or '').path}"
        body = _mw()._json({"error": "mill API error", "error_id": _mw().error_id(exc, where.strip())})
        if not getattr(handler, "headers_sent", False) and not handler.wfile.closed:
            handler.send_response(500)
            handler.send_header("Content-Type", "application/json; charset=utf-8")
            handler.send_header("Content-Length", str(len(body)))
            handler.send_header("Cache-Control", "no-store")
            for key, val in _mw().SECURITY_HEADERS:
                handler.send_header(key, val)
            handler.end_headers()
            handler.wfile.write(body)
    except Exception:
        pass


