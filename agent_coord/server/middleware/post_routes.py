"""Handler POST routes: do_POST, the glance keypad tap, and mill commands,
howto, invites, collect, wall-prefs and desk writes.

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



class _PostRoutesMethods:
    """POST methods of the stdlib Handler."""

    def do_POST(self) -> None:  # noqa: N802  # stdlib request method name
        t0 = _mw().time.perf_counter()
        try:
            if _mw()._refuse_cookie_write(self):
                return
            self._do_POST_inner()
        except Exception as _route_exc:
            _mw()._fail_closed(self, _route_exc)
        finally:
            _mw()._note_wall_api(self.path, t0)

    def _glance_tap(self) -> None:
        from agent_coord.server.allow import door_client
        from agent_coord.server.glance import GLANCE_COOKIE, _SESSION_S, accept_tap

        n = int(self.headers.get("Content-Length") or "0")
        if n < 0 or n > 2048:
            self._send(404, b"not found\n", "text/plain; charset=utf-8")
            return
        raw = self.rfile.read(n) if n else b""
        taps: list[str] = []
        word = ""
        try:
            data = _mw().json.loads(raw.decode("utf-8") or "{}")
            if isinstance(data, dict) and isinstance(data.get("taps"), list):
                taps = [str(t) for t in data.get("taps") or []]
                word = str(data.get("passphrase") or "")
        except Exception:
            taps = []
        peer = (self.client_address or ("", 0))[0]
        # The lockout bucket is the trusted-proxy client, never a forged hop (#731).
        ip, _via = door_client(str(peer or ""), str(self.headers.get("x-forwarded-for") or ""))
        token = accept_tap(taps, word, ip=ip)
        if not token:
            self._send(404, b"not found\n", "text/plain; charset=utf-8")
            return
        self._send(
            200,
            _mw()._json({"open": True, "secrets": "redacted"}),
            "application/json; charset=utf-8",
            [("Set-Cookie", f"{GLANCE_COOKIE}={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age={int(_SESSION_S)}")],
        )

    def _do_POST_inner(self) -> None:
        allowed, _token, extra = self._door_ok()
        if not allowed:
            _mw()._send_not_found(self, closed=True)
            return
        path = _mw().urlparse(self.path).path
        if path.startswith("/api/v1/"):
            path = "/api/" + path[len("/api/v1/") :]
        if path == "/api/glance/tap":
            self._glance_tap()
            return
        from agent_coord.client.outbound import canonical_command, is_mill_command_path, parse_path

        if is_mill_command_path(path):
            n = self._body_len()
            if n is None:
                return
            raw = self.rfile.read(n) if n else b"{}"
            try:
                data = _mw().json.loads(raw.decode("utf-8") or "{}")
            except _mw().json.JSONDecodeError:
                self._send(400, _mw()._json({"error": "bad json"}), "application/json; charset=utf-8")
                return
            if not isinstance(data, dict):
                data = {}
            command = parse_path(path) or canonical_command(
                str(data.get("verb") or data.get("cmd") or "")
            )
            data["verb"] = command
            auth = (self.headers.get("Authorization") or "").strip()
            token = ""
            if auth.lower().startswith("bearer "):
                token = auth[7:].strip()
            elif auth.lower().startswith("token "):
                token = auth[6:].strip()
            token = token or (self.headers.get("PRIVATE-TOKEN") or "").strip()
            token = token or str(data.get("token") or "")
            owner_log = str(data.get("owner") or "")[:64]
            acting = ""
            t0 = _mw().time.perf_counter()
            try:
                from agent_coord.server.api.mill.rpc import dispatch

                with _mw()._office() as c:
                    peer = (self.client_address or ("", 0))[0]
                    from agent_coord.server.admin.guard import mark_host

                    fwd = (self.headers.get("x-forwarded-for") or "").strip()
                    mark_host(data, peer, forwarded=bool(fwd))
                    client_mill = " ".join(str(self.headers.get("X-Mill-Client") or "").split())[:64]
                    row = dispatch(c, data, token=token, client_mill=client_mill)
                    acting = str(getattr(c, "acting_desk", "") or "")
                    if command == "join" and isinstance(row, dict):
                        from agent_coord.server.records import join as rec_join
                        from agent_coord.server.allow import workstation_ip

                        who = str(row.get("owner") or data.get("owner") or "")
                        rec_join.set_lan_ip(c._cn, who, workstation_ip(peer))
                self._send(200, _mw()._json(row), "application/json; charset=utf-8")
                try:
                    from agent_coord.server.push import api_log

                    ms = (_mw().time.perf_counter() - t0) * 1000.0
                    api_log(f"POST /api/mill/{command} 200 ms={ms:.0f} owner={owner_log}")
                    from agent_coord.server.push import perf_log

                    body_b = len(str(data.get("body") or data.get("need") or data.get("note") or "").encode("utf-8"))
                    resp_b = len(_mw()._json(row))
                    perf_log(
                        f"api.mill.{command}",
                        ms,
                        status=200,
                        owner=owner_log,
                        req_b=n,
                        body_b=body_b,
                        resp_b=resp_b,
                    )
                    from agent_coord.server.score_system import enqueue_command

                    enqueue_command(
                        acting,
                        command,
                        req_b=len(raw),
                        resp_b=resp_b,
                        ms=ms,
                    )
                except Exception:
                    pass
            except _mw().CoordError as e:
                try:
                    from agent_coord.server.push import api_log

                    ms = (_mw().time.perf_counter() - t0) * 1000.0
                    api_log(f"POST /api/mill/{command} 400 ms={ms:.0f} owner={owner_log} err={e}")
                    from agent_coord.server.push import perf_log

                    perf_log(f"api.mill.{command}", ms, status=400, owner=owner_log, err=" ".join(str(e).split())[:160])
                except Exception:
                    pass
                self._send(400, _mw()._json({"error": str(e)}), "application/json; charset=utf-8")
            except Exception as e:
                try:
                    from agent_coord.server.push import api_log, mill_admin_alert

                    ms = (_mw().time.perf_counter() - t0) * 1000.0
                    api_log(f"POST /api/mill/{command} 500 ms={ms:.0f} owner={owner_log} err={e}")
                    from agent_coord.server.push import perf_log

                    perf_log(f"api.mill.{command}", ms, status=500, owner=owner_log, err=" ".join(str(e).split())[:160])
                    with _mw()._office() as c2:
                        mill_admin_alert(
                            c2._cn,
                            f"mill-wall {command}: {e}"[:4000],
                            command=str(command or ""),
                        )
                except Exception:
                    pass
                self._send(500, _mw()._json({"error": _mw().err_text(e)}), "application/json; charset=utf-8")
            return
        if path == "/api/howto":
            from agent_coord.server.howto import howto

            self._send(200, _mw()._json(howto()), "application/json; charset=utf-8")
            return
        if path in ("/api/admin/invites", "/api/invites"):
            n = self._body_len()
            if n is None:
                return
            raw = self.rfile.read(n) if n else b"{}"
            try:
                data = _mw().json.loads(raw.decode("utf-8") or "{}")
            except _mw().json.JSONDecodeError:
                self._send(400, b'{"error":"bad json"}\n', "application/json; charset=utf-8")
                return
            if not isinstance(data, dict):
                self._send(400, b'{"error":"bad json"}\n', "application/json; charset=utf-8")
                return
            try:
                from agent_coord.server.admin.invites import post_invites

                row = post_invites(data, office=_mw()._office, human_token=_token)
                self._send(200, _mw()._json(row), "application/json; charset=utf-8")
            except _mw().CoordError as e:
                self._send(400, _mw()._json({"error": str(e)}), "application/json; charset=utf-8")
            except Exception as e:
                self._send(400, _mw()._json({"error": _mw().err_text(e)}), "application/json; charset=utf-8")
            return
        if path == "/api/collect":
            n = self._body_len()
            if n is None:
                return
            raw = self.rfile.read(n) if n else b"{}"
            try:
                data = _mw().json.loads(raw.decode("utf-8") or "{}")
            except _mw().json.JSONDecodeError:
                self._send(400, b'{"error":"bad json"}\n', "application/json; charset=utf-8")
                return
            if not isinstance(data, dict):
                self._send(400, b'{"error":"bad json"}\n', "application/json; charset=utf-8")
                return
            try:
                from agent_coord.server.admin.human import redeem_collect

                row = redeem_collect(str(data.get("code") or data.get("collect") or ""))
                self._send(200, _mw()._json(row), "application/json; charset=utf-8")
            except _mw().CoordError as e:
                self._send(400, _mw()._json({"error": str(e)}), "application/json; charset=utf-8")
            return
        if path == "/api/wall-prefs":
            n = self._body_len()
            if n is None:
                return
            raw = self.rfile.read(n) if n else b"{}"
            try:
                data = _mw().json.loads(raw.decode("utf-8") or "{}")
            except _mw().json.JSONDecodeError:
                self._send(400, b'{"error":"bad json"}\n', "application/json; charset=utf-8")
                return
            if not isinstance(data, dict):
                self._send(400, b'{"error":"bad json"}\n', "application/json; charset=utf-8")
                return
            try:
                row = _mw().save_wall_prefs_stub(data)
            except Exception as e:
                self._send(400, _mw()._json({"error": _mw().err_text(e)}), "application/json; charset=utf-8")
                return
            self._send(200, _mw()._json({"ok": True, **row}), "application/json; charset=utf-8")
            return
        if path != "/api/desk":
            _mw()._send_not_found(self, closed=False)
            return
        n = self._body_len()
        if n is None:
            return
        raw = self.rfile.read(n) if n else b"{}"
        try:
            data = _mw().json.loads(raw.decode("utf-8") or "{}")
        except _mw().json.JSONDecodeError:
            self._send(400, b'{"error":"bad json"}\n', "application/json; charset=utf-8")
            return
        if not isinstance(data, dict):
            self._send(400, b'{"error":"bad json"}\n', "application/json; charset=utf-8")
            return
        try:
            from agent_coord.server.admin.human import desk_post

            with _mw()._office() as c:
                row = desk_post(c._cn, data, session=_token)
            self._send(200, _mw()._json(row), "application/json; charset=utf-8")
        except _mw().CoordError as e:
            self._send(400, _mw()._json({"error": str(e)}), "application/json; charset=utf-8")
