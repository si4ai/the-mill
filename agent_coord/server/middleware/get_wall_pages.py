"""Handler GET routes for activity, howto, office-glance, wall-asset,
wall-prefs, admin invites, glance and briefing, then the 404.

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



class _GetWallPagesMethods:
    """GET Wall page routes and the final 404."""

    def _get_wall_pages(self, path: str, token: str, api_only: bool) -> None:
        if path == "/api/activity":
            qs = _mw().parse_qs(_mw().urlparse(self.path).query)
            project = (qs.get("project") or ["the-mill"])[0] or "the-mill"
            window = (qs.get("window") or ["24h"])[0] or "24h"
            type_s = (qs.get("type") or [""])[0] or ""
            from agent_coord.server.records.floor import parse_list_page

            span = window.strip().lower()
            page_lim, page_cur = parse_list_page(qs)
            from agent_coord.server.records import wall_scope

            # Card 1193: ?desks= narrows the rows to those desks before the page cut.
            try:
                act_desks = wall_scope.WallScope(
                    desks=wall_scope.parse_desks(qs.get("desks")) if "desks" in qs else None
                )
            except wall_scope.ScopeError as e:
                self._send(400, _mw()._json({"error": f"GET /api/activity: {e}"}), "application/json; charset=utf-8")
                return True

            def _by_desk(rows: list) -> list:
                if act_desks.desks is None:
                    return rows
                return [r for r in rows if act_desks.desk_hit((r or {}).get("owner"), (r or {}).get("desk"))]

            desk_key = act_desks.key()
            cut = _mw()._activity_cut(qs, project)
            if span == "between" or span in ("min", "hourly", "hour", "daily", "day"):
                if cut is None:
                    self._send(
                        400,
                        _mw()._json({"error": "activity scope is project, role, or lan"}),
                        "application/json; charset=utf-8",
                    )
                    return True
                scope, ident = cut

            if span == "between":
                raw_lim = (qs.get("limit") or ["50"])[0]
                try:
                    per_desk = int(str(raw_lim).strip() or "50")
                except (TypeError, ValueError):
                    per_desk = 50
                shown = 50 if per_desk < 1 or per_desk > 50 else per_desk
                cache_key = f"activity|between|{scope}|{ident}|{shown}|{desk_key}"

                def produce() -> bytes:
                    with _mw()._office() as c:
                        from agent_coord.server.records import activity as rec_activity

                        rows = _by_desk(rec_activity.between_rows(c._cn, scope, ident, per_desk))
                    return _mw()._json(
                        {
                            "project": project,
                            "scope": scope,
                            "id": ident,
                            "window": "between",
                            "source": "activity",
                            "limit": shown,
                            "rows": rows,
                            "next": None,
                        }
                    )
            elif span in ("min", "hourly", "hour", "daily", "day"):
                grain = "min" if span == "min" else (
                    "hour" if span in ("hourly", "hour") else "day"
                )
                cache_key = (
                    f"activity|span|{scope}|{ident}|{span}|{page_lim}|{page_cur or ''}|{desk_key}"
                )

                def produce() -> bytes:
                    with _mw()._office() as c:
                        from agent_coord.server.records import activity as rec_activity
                        from agent_coord.server.records.floor import page_activity_rows

                        source, raw_rows = rec_activity.span_rows(
                            c._cn, scope, ident, grain
                        )
                        rows, nxt = page_activity_rows(
                            _by_desk(raw_rows), limit=page_lim, cursor=page_cur
                        )
                    return _mw()._json(
                        {
                            "project": project,
                            "scope": scope,
                            "id": ident,
                            "window": span,
                            "source": source,
                            "bucket": grain,
                            "rows": rows,
                            "next": nxt,
                        }
                    )
            else:

                proj_name = _mw()._stored(project)
                cache_key = (
                    f"activity|bucket|{proj_name}|{window}|{type_s}|{page_lim}|{page_cur or ''}|{desk_key}"
                )

                def produce() -> bytes:
                    with _mw()._office() as c:
                        from agent_coord.server.records import activity as rec_activity
                        from agent_coord.server.records.floor import (
                            _timeline,
                            page_activity_rows,
                            window_bucket,
                        )

                        since, buck = window_bucket(window)
                        raw_rows = (
                            _timeline(c._cn, proj_name, window)
                            if not type_s
                            else rec_activity.bucket(
                                c._cn, proj_name, 0, type_s, since, buck
                            )
                        )
                        rows, nxt = page_activity_rows(
                            _by_desk(raw_rows), limit=page_lim, cursor=page_cur
                        )
                    return _mw()._json(
                        {
                            "project": project,
                            "window": window,
                            "bucket": buck,
                            "rows": rows,
                            "next": nxt,
                        }
                    )

            body, _cached = _mw().cached_read(cache_key, produce)
            self._send(200, body, "application/json; charset=utf-8")
            return True
        if path == "/api/howto":
            from agent_coord.server.howto import howto

            qs = _mw().parse_qs(_mw().urlparse(self.path).query)
            audience = (qs.get("audience") or [""])[0] or ""
            self._send(200, _mw()._json(howto(audience=audience)), "application/json; charset=utf-8")
            return True
        if path == "/api/office-glance":
            qs = _mw().parse_qs(_mw().urlparse(self.path).query)
            window = (qs.get("window") or ["24h"])[0] or "24h"
            plist = []
            for raw in (qs.get("projects") or []) + (qs.get("project") or []):
                if not raw:
                    continue
                plist.extend(x.strip() for x in str(raw).split(",") if x.strip())
            if not plist:
                self._send(
                    400,
                    _mw()._json({"error": "GET /api/office-glance requires ?project="}),
                    "application/json; charset=utf-8",
                )
                return True
            project = ",".join(plist)
            with _mw()._office() as c:
                from agent_coord.server.records.floor import office_glance as rec_glance

                body = _mw()._json(rec_glance(c._cn, project, window=window))
            self._send(200, body, "application/json; charset=utf-8")
            return True
        if path == "/api/wall-asset":
            board = _mw().wall_ui_default_board()
            body = _mw()._json(
                {
                    "asset_id": _mw().wall_asset_id(board),
                    "pack": "default",
                    "path": str(board.name),
                }
            )
            self._send(200, body, "application/json; charset=utf-8")
            return True
        if path == "/api/wall-prefs":
            qs = _mw().parse_qs(_mw().urlparse(self.path).query)
            desk = (qs.get("desk") or [""])[0] or None
            body = _mw()._json(_mw().load_wall_prefs(desk=desk))
            self._send(200, body, "application/json; charset=utf-8")
            return True
        if path in ("/api/admin/invites", "/api/invites"):
            # #sec S-5: the list is Admin only, from the door session or a bearer.
            from agent_coord.server.admin.invites import list_invites

            auth = (self.headers.get("Authorization") or "").strip()
            bearer = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
            try:
                row = list_invites(office=_mw()._office, token=bearer, session=token or "")
            except _mw().CoordError as e:
                self._send(403, _mw()._json({"error": str(e)}), "application/json; charset=utf-8")
                return True
            except Exception as e:
                self._send(403, _mw()._json({"error": _mw().err_text(e)}), "application/json; charset=utf-8")
                return True
            self._send(200, _mw()._json(row), "application/json; charset=utf-8")
            return True
        if path == "/api/glance" or path.startswith("/api/glance/"):
            from agent_coord.server.glance import serve as serve_glance

            serve_glance(self, path, token, api_only=api_only)
            return True
        if path == "/api/briefing":
            from agent_coord.install.office import briefing_text

            qs = _mw().parse_qs(_mw().urlparse(self.path).query)
            kind = (qs.get("kind") or ["usecases"])[0] or "usecases"
            try:
                text = briefing_text(kind)
            except ValueError as e:
                self._send(400, str(e).encode("utf-8") + b"\n", "text/plain; charset=utf-8")
                return True
            self._send(200, text.encode("utf-8"), "text/markdown; charset=utf-8")
            return True
        _mw()._send_not_found(self, closed=False)
