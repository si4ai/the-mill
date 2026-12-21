"""Handler replies: silent request logging, _send (headers, security headers,
cache control), the declared body length check _body_len, and /health.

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



class _ReplyMethods:
    """Reply methods of the stdlib Handler."""

    def log_message(self, fmt: str, *args) -> None:
        return

    def _send(
        self,
        code: int,
        body: bytes,
        ctype: str,
        extra: list[tuple[str, str]] | None = None,
    ) -> None:
        from agent_coord.server.howto import API_VERSION

        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        extra = list(getattr(self, "_door_extra", []) or []) + list(extra or [])
        if not any(str(k).lower() == "cache-control" for k, _ in extra):
            extra.append(("Cache-Control", "no-store"))
        self.send_header("X-Mill-Api", API_VERSION)
        try:
            from agent_coord.install.packver import package_version

            self.send_header("X-Mill-Version", package_version())
        except Exception:
            pass
        have = {str(k).lower() for k, _ in extra}
        extra.extend((k, v) for k, v in _mw().SECURITY_HEADERS if k.lower() not in have)
        for key, val in extra:
            self.send_header(key, val)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _body_len(self) -> int | None:
        """Declared body length, or None after a 413/400 refusal (#783, as #747).

        Checked before one body byte is read. Only ASCII digits are
        accepted (Unicode digits like U+00B2 fail closed as 400). The
        digit string is capped so int() cannot raise on a huge length.
        """
        declared = str(self.headers.get("Content-Length") or "0").strip()
        # Cap before int(): Python refuses int() of >4300-digit strings.
        if (
            not declared
            or len(declared) > 10
            or not declared.isascii()
            or not declared.isdigit()
        ):
            self._send(400, _mw()._json({"error": "bad Content-Length"}), "application/json; charset=utf-8")
            return None
        n = int(declared)
        if n > _mw().BODY_MAX_BYTES:
            too_big = "request body too large: the most is %d bytes (413)" % _mw().BODY_MAX_BYTES
            self._send(413, _mw()._json({"error": too_big}), "application/json; charset=utf-8")
            return None
        return n

    def _send_health(self) -> None:
        """200 when the book answers, 503 when it does not. No door, no secrets (#144)."""
        from agent_coord.server.records.db import book_ping
        from agent_coord.server.records.driver import cached

        if book_ping():
            from agent_coord.server.records.db import book_sql_state

            # #614: a book left on another pack's SQL is not healthy; name the fix.
            st = book_sql_state()
            if not st.get("ok"):
                msg = "book SQL is not this pack's (book %s, pack %s)" % (
                    st.get("book") or "none",
                    st.get("pack") or "unknown",
                )
                self._send(
                    503,
                    _mw().json.dumps({"ok": False, "error": msg, "fix": st.get("fix")}).encode("ascii"),
                    "application/json",
                )
                return
            path = "c" if cached().get("path") == "c" else "pure"
            self._send(200, b'{"ok":true,"db_driver":"' + path.encode() + b'"}', "application/json")
            return
        self._send(
            503,
            b'{"ok":false,"error":"book unavailable"}',
            "application/json",
        )
