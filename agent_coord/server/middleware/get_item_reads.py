"""Handler GET routes for one mail or todo item, labels, doing, desk-report,
activity-buckets, score-runs and replay.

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



class _GetItemReadsMethods:
    """GET item and small Wall list routes."""

    def _get_item_reads(self, path: str) -> bool:
        # GET /api/v1/mail/{id} and /api/v1/todo/{id} - full body/text on open
        _m_mail = _mw().re.match(r"^/api/mail/(\d+)$", path)
        _m_todo = _mw().re.match(r"^/api/todo/(\d+)$", path)
        if _m_mail or _m_todo:
            t0 = _mw().time.perf_counter()
            kind = "mail" if _m_mail else "todo"
            iid = int((_m_mail or _m_todo).group(1))
            try:
                with _mw()._office() as c:
                    from agent_coord.server.records import floor as rec_floor_mod

                    if kind == _mw().CONST_MAIL:
                        payload = rec_floor_mod.v1_mail(c._cn, iid)
                    else:
                        payload = rec_floor_mod.v1_todo(c._cn, iid)
                missing = payload.get("error") or (
                    (kind == _mw().CONST_MAIL and payload.get("mail") is None)
                    or (kind == _mw().CONST_TODO and payload.get("todo") is None)
                )
                ms = (_mw().time.perf_counter() - t0) * 1000.0
                body = _mw()._json(payload)
                status = 404 if missing else 200
                self._send(status, body, "application/json; charset=utf-8")
                try:
                    from agent_coord.server.push import api_log, perf_log

                    api_log(
                        f"GET /api/v1/{kind}/{iid} {status} ms={ms:.0f} resp_b={len(body)}"
                    )
                    perf_log(
                        f"api.v1.{kind}_one",
                        ms,
                        status=status,
                        resp_b=len(body),
                    )
                except Exception:
                    pass
            except Exception as e:
                try:
                    from agent_coord.server.push import api_log, mill_admin_alert, perf_log

                    ms = (_mw().time.perf_counter() - t0) * 1000.0
                    api_log(f"GET /api/v1/{kind}/{iid} 500 ms={ms:.0f} err={e}")
                    perf_log(f"api.v1.{kind}_one", ms, status=500, err=str(e)[:160])
                    with _mw()._office() as c2:
                        mill_admin_alert(
                            c2._cn, f"GET /api/v1/{kind}/{iid}: {e}", command="floor"
                        )
                except Exception:
                    pass
                self._send(
                    500,
                    _mw()._json({"error": _mw().err_text(e)}),
                    "application/json; charset=utf-8",
                )
            return True

        if path == "/api/labels":
            try:
                code, payload = _mw()._labels_read(_mw().parse_qs(_mw().urlparse(self.path).query))
            except Exception as e:
                code, payload = 500, {"error": _mw().err_text(e)}
            self._send(code, _mw()._json(payload), "application/json; charset=utf-8")
            return True

        if path in ("/api/doing", "/api/doing/history"):
            code, payload = _mw()._doing_read(path, _mw().parse_qs(_mw().urlparse(self.path).query))
            self._send(code, _mw()._json(payload), "application/json; charset=utf-8")
            return True

        if path == "/api/desk-report":
            try:
                code, payload = _mw()._desk_report_read(_mw().parse_qs(_mw().urlparse(self.path).query))
            except Exception as e:
                code, payload = 500, {"error": _mw().err_text(e)}
            self._send(code, _mw()._json(payload), "application/json; charset=utf-8")
            return True

        if path in ("/api/activity-buckets", "/api/score-runs"):
            try:
                code, payload = _mw()._score_tab_read(path, _mw().parse_qs(_mw().urlparse(self.path).query))
            except Exception as e:
                code, payload = 500, {"error": _mw().err_text(e)}
            self._send(code, _mw()._json(payload), "application/json; charset=utf-8")
            return True

        # GET /api/v1/replay (path rewrite maps /api/v1/X -> /api/X). Cards 1205 and 1206.
        if path == "/api/replay":
            qs = _mw().parse_qs(_mw().urlparse(self.path).query)
            from agent_coord.server.records.replay import cache_headers, parse_replay_page, v1_replay

            limit, before, _after = parse_replay_page(qs)
            del limit
            try:
                with _mw()._office() as c:
                    payload = v1_replay(c._cn, qs)
                code = 200
            except Exception as e:
                code, payload = 500, {"error": _mw().err_text(e)}
            extra = cache_headers(payload, before=before) if code == 200 else None
            self._send(code, _mw()._json(payload), "application/json; charset=utf-8", extra)
            return True
        return False
