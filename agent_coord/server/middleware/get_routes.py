"""Handler GET dispatch: do_GET wraps the route walk in the browser-write
refusal and fail-closed 500, and _get_board_static serves /health,
/mill/signout, the door refusal, the Nest board, static files, the version
routes and the mill CA. Later GET routes are in the get_* route modules.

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



class _GetRoutesMethods:
    """GET entry and early GET routes of the stdlib Handler."""

    def do_GET(self) -> None:  # noqa: N802  # stdlib request method name
        t0 = _mw().time.perf_counter()
        try:
            if _mw()._refuse_cookie_write(self):
                return
            self._do_GET_inner()
        except Exception as _route_exc:
            _mw()._fail_closed(self, _route_exc)
        finally:
            _mw()._note_wall_api(self.path, t0)


    def _get_board_static(self, api_only: bool):
        from agent_coord.server.admin.door import (
            board_signout,
            clear_session_headers,
            mode,
            signout_href,
            strip_invite_query,
        )

        path_only = _mw().urlparse(self.path).path
        # /health only. /api/health would be scored as a wall route and open the book.
        if path_only == "/health":
            self._send_health()
            return True

        if path_only == "/mill/signout":
            loc = signout_href() or "/"
            extra_out: list[tuple[str, str]] = [("Location", loc)]
            if mode() in ("directory", "iam"):
                extra_out.extend(clear_session_headers())
            self._send(302, b"", "text/plain; charset=utf-8", extra_out)
            return True

        allowed, token, extra = self._door_ok()
        if not allowed:
            icon = _mw().urlparse(self.path).path
            if icon == "/mill/oidc/callback":
                from urllib.parse import parse_qs as _parse_qs

                from agent_coord.server.admin.door import (
                    clear_oidc_cookie_header,
                    complete_login,
                    set_cookie_header,
                )

                query = _parse_qs(_mw().urlparse(self.path).query)
                code = ((query.get("code") or [""])[0] or "").strip()
                state = ((query.get("state") or [""])[0] or "").strip()
                got = complete_login(code, state, self.headers.get("Cookie") or "")
                if got:
                    from agent_coord.server.admin.human import seat

                    bearer = seat(got)
                    if bearer:
                        self._send(
                            302,
                            b"",
                            "text/plain; charset=utf-8",
                            [
                                ("Location", "/"),
                                ("Set-Cookie", set_cookie_header(bearer)),
                                ("Set-Cookie", clear_oidc_cookie_header()),
                            ],
                        )
                        return True
            if _mw()._is_nest_board_path(icon) and _mw()._wants_error_page(self):
                from agent_coord.server.admin.door import login_redirect

                loc, login_cookie = login_redirect()
                if loc:
                    self._send(
                        302,
                        b"",
                        "text/plain; charset=utf-8",
                        [("Location", loc), ("Set-Cookie", login_cookie)],
                    )
                    return True
            if icon in ("/favicon.svg", "/favicon.ico"):
                found = _mw()._safe_static("favicon.svg")
                if found is not None:
                    self._send(200, found.read_bytes(), "image/svg+xml")
                    return True
            _mw()._send_not_found(self, closed=True)
            return True
        parsed = _mw().urlparse(self.path)
        path = parsed.path
        if path.startswith("/api/v1/"):
            path = "/api/" + path[len("/api/v1/") :]
        qs = _mw().parse_qs(parsed.query)
        if token and qs.get("invite") and _mw()._is_nest_board_path(path):
            loc = strip_invite_query(self.path)
            extra = extra + [("Location", loc or "/")]
            self._send(302, b"", "text/plain; charset=utf-8", extra)
            return True
        if _mw()._is_nest_board_path(path):
            if api_only and mode() != "invite":
                if _mw()._wants_error_page(self):
                    self._send(
                        404,
                        _mw()._html_error(
                            "API only",
                            "This port serves the mill API. The board is on the wall.",
                        ),
                        "text/html; charset=utf-8",
                    )
                else:
                    self._send(
                        404,
                        b"api only; mill-wall --api-only (nginx serves the board)\n",
                        "text/plain; charset=utf-8",
                    )
                return True
            board = _mw().wall_ui_default_board()
            html_txt = board_signout(board.read_text(encoding="utf-8"))
            aid = _mw().wall_asset_id(board)
            if 'name="wall-asset-id"' in html_txt:
                html_txt = _mw().re.sub(
                    r'(<meta\s+name="wall-asset-id"\s+content=")[^"]*(")',
                    lambda m, _aid=aid: m.group(1) + _aid + m.group(2),
                    html_txt,
                    count=1,
                )
            else:
                html_txt = html_txt.replace(
                    "<head>",
                    '<head>\n  <meta name="wall-asset-id" content="%s">' % aid,
                    1,
                )
            shown = 'class="wall-signout" data-signout="on"' in html_txt
            etag = '"%s%s"' % (aid or "0", "-so" if shown else "")
            inm = (self.headers.get("If-None-Match") or "").strip()
            if inm and inm == etag:
                self._send(
                    304,
                    b"",
                    "text/html; charset=utf-8",
                    extra=[
                        ("Cache-Control", _mw().BOARD_CACHE),
                        ("Vary", "Cookie"),
                        ("ETag", etag),
                    ],
                )
                return True
            self._send(
                200,
                html_txt.encode("utf-8"),
                "text/html; charset=utf-8",
                extra=[
                    ("Cache-Control", _mw().BOARD_CACHE),
                    ("Vary", "Cookie"),
                    ("ETag", etag),
                ],
            )
            return True
        if not api_only and not path.startswith("/api/"):
            rel = path.lstrip("/")
            if rel:
                found = _mw()._safe_static(rel)
                body = _mw()._read_static(found) if found is not None else None
                if found is not None and body is not None:
                    ctype = _mw()._STATIC_TYPES.get(found.suffix.lower(), "application/octet-stream")
                    etag = _mw()._static_etag(body)
                    extra = [
                        ("Cache-Control", _mw()._static_cache_control(self.path, ctype)),
                        ("ETag", etag),
                    ]
                    inm = (self.headers.get("If-None-Match") or "").strip()
                    if inm and etag in [t.strip() for t in inm.split(",")]:
                        self._send(304, b"", ctype, extra=extra)
                        return True
                    self._send(200, body, ctype, extra=extra)
                    return True
        if path in (
            "/mill/v1/version",
            "/api/mill/version",
            "/api/version",
            "/version.json",
        ):
            from agent_coord.install.packver import package_version_info

            self._send(
                200,
                _mw()._json(package_version_info()),
                "application/json; charset=utf-8",
            )
            return True
        if path in ("/ca.crt", "/api/ca.crt"):
            from agent_coord.install import mill_ca_crt

            ca = mill_ca_crt()
            if ca.is_file():
                self._send(200, ca.read_bytes(), "application/x-pem-file")
            else:
                self._send(404, b"no mill ca\n", "text/plain; charset=utf-8")
            return True
        return path, token
