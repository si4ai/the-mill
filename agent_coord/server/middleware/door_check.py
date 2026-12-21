"""Handler door check: _door_ok decides whether a request passes the door
(directory, iam, invite, path) and which door cookies to set.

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



class _DoorCheckMethods:
    """Door check method of the stdlib Handler."""

    def _door_ok(self) -> tuple[bool, str, list[tuple[str, str]]]:
        from agent_coord.server.admin.door import (
            check,
            invite_from_request,
            match_key,
            mode,
            set_cookie_header,
            set_key_cookie_header,
        )

        token = invite_from_request(self.path, self.headers)
        self._door_extra = []
        self._invite_key_id = ""
        def seat_opens() -> bool:
            # A pre-provisioned seat opens only the CA fetch and its own
            # one-shot join; it is not a door invite for anything else.
            from agent_coord.server.admin.seats import seat_known

            path_only = _mw().urlparse(self.path).path
            cmd = (self.command or "").upper()
            if cmd == "GET" and path_only in ("/ca.crt", "/api/ca.crt"):
                return seat_known(token)
            if cmd == "POST":
                from agent_coord.client.outbound import (
                    is_mill_command_path,
                    parse_path,
                )

                if is_mill_command_path(path_only) and (parse_path(path_only) or "") == "join":
                    return seat_known(token)
            return False

        m = mode()
        if m in ("directory", "iam"):
            from urllib.parse import urlparse as _urlparse

            from agent_coord.server.admin.human import agent_call

            if agent_call(_urlparse(self.path).path):
                return True, token, []
            if not check(token):
                if seat_opens():
                    return True, "", []
                return False, token, []
            extra: list[tuple[str, str]] = []
            if token:
                extra.append(("Set-Cookie", set_cookie_header(token)))
            self._door_extra = extra
            return True, token, extra
        if m != "invite":
            return True, token, []
        if not check(token):
            if seat_opens():
                return True, "", []
            return False, token, []
        extra = []
        if token:
            extra.append(("Set-Cookie", set_cookie_header(token)))
            row = match_key(token)
            if row and row.get("key_id"):
                self._invite_key_id = str(row["key_id"])
                extra.append(("Set-Cookie", set_key_cookie_header(self._invite_key_id)))
        self._door_extra = extra
        return True, token, extra
