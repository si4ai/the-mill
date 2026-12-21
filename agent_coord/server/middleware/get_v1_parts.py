"""Handler GET route for the /api/v1 floor parts (rooms, mailbox, trees, todos,
agents, scores, holds, watchers, events, names, map, timeline).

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



class _GetV1PartsMethods:
    """GET /api/v1 floor parts."""

    def _get_v1_parts(self, path: str) -> bool:
        # GET /api/v1/{rooms,mailbox,tree-mail,tree-todo,todos,agents,scores,holds,watchers,events,names,map,timeline}
        # (path rewrite above maps /api/v1/X -> /api/X)
        _V1_PARTS = {
            "rooms": ("rooms", "v1_rooms"),
            "mailbox": ("mailbox", "v1_mailbox"),
            "tree-mail": ("tree-mail", "v1_tree_mail"),
            "tree-todo": ("tree-todo", "v1_tree_todo"),
            "todos": ("todos", "v1_todos"),
            "agents": ("agents", "v1_agents"),
            "scores": ("scores", "v1_scores"),
            "holds": ("holds", "v1_holds"),
            "watchers": ("watchers", "v1_watchers"),
            "events": ("events", "v1_events"),
            "names": ("names", "v1_names"),
            "map": ("map", "v1_map"),
            "timeline": ("timeline", "v1_timeline"),
        }
        if path.startswith("/api/") and path[len("/api/") :] in _V1_PARTS:
            route_key = path[len("/api/") :]
            v1_name, builder_name = _V1_PARTS[route_key]
            t0 = _mw().time.perf_counter()
            qs = _mw().parse_qs(_mw().urlparse(self.path).query)
            plist: list[str] = []
            for raw in (qs.get("projects") or []) + (qs.get("project") or []):
                if not raw:
                    continue
                plist.extend(x.strip() for x in str(raw).split(",") if x.strip())
            role_name = ((qs.get("role") or [""])[0] or "").strip()
            lan = ((qs.get("lan") or [""])[0] or "").strip()
            scope_n = int(bool(plist)) + int(bool(role_name)) + int(bool(lan))
            if scope_n != 1:
                err = {
                    "error": f"GET /api/v1/{v1_name} requires one of ?project= or ?role= or ?lan="
                }
                self._send(400, _mw()._json(err), "application/json; charset=utf-8")
                try:
                    from agent_coord.server.push import api_log

                    api_log(f"GET /api/v1/{v1_name} 400 ms=0 projects=[] err=scope required")
                except Exception:
                    pass
                return True
            from agent_coord.server.records import wall_scope

            # Card 1193: the Wall left-pane scope (?desks=, ?window=), one parse for every list.
            try:
                wall = wall_scope.parse_scope(qs)
            except wall_scope.ScopeError as e:
                self._send(400, _mw()._json({"error": f"GET /api/v1/{v1_name}: {e}"}), "application/json; charset=utf-8")
                return True
            if wall.active and (role_name or lan):
                err = {"error": f"GET /api/v1/{v1_name}: desks= and window= go with ?project="}
                self._send(400, _mw()._json(err), "application/json; charset=utf-8")
                return True
            want_timings = str((qs.get("timings") or [""])[0] or "").strip().lower() in (
                "1",
                "true",
                "yes",
            )
            from agent_coord.server.records.floor import (
                parse_floor_fps,
                parse_list_page,
                parse_tree_depth,
                parse_tree_parent_id,
                parse_tree_window,
            )

            page_lim, page_cur = parse_list_page(qs)
            part_list: list[str] = []
            for raw in qs.get("parts") or []:
                if not raw:
                    continue
                part_list.extend(x.strip() for x in str(raw).split(",") if x.strip())
            desk_q = str((qs.get("desk") or [""])[0] or "").strip() or None
            scope_q = str((qs.get("scope") or [""])[0] or "").strip() or None
            win_s = str((qs.get("window") or [""])[0] or "").strip() or None
            if builder_name in ("v1_tree_mail", "v1_tree_todo"):
                try:
                    parse_tree_window(qs)
                except ValueError as e:
                    err = {"error": str(e)}
                    self._send(400, _mw()._json(err), "application/json; charset=utf-8")
                    try:
                        from agent_coord.server.push import api_log

                        api_log(
                            f"GET /api/v1/{v1_name} 400 ms=0 "
                            f"projects={plist!r} err=invalid window"
                        )
                    except Exception:
                        pass
                    return True
            client_fps = parse_floor_fps(qs)
            fp_key = ",".join(f"{k}:{client_fps[k]}" for k in sorted(client_fps))
            from agent_coord.server.table_ver import PANE_TABLES, version_stamp

            pane_ver = version_stamp(PANE_TABLES.get(v1_name, ()))
            cache_key = "|".join(
                (
                    "v1",
                    v1_name,
                    ",".join(plist),
                    role_name,
                    lan,
                    ",".join(part_list),
                    str(page_lim),
                    page_cur or "",
                    fp_key,
                    desk_q or "",
                    scope_q or "",
                    win_s or "",
                    str(parse_tree_depth(qs) or ""),
                    str(parse_tree_parent_id(qs) or ""),
                    wall.key(),
                    pane_ver,
                )
            )

            def load_payload() -> dict:
                # Card 1255: the pane cache key carries the name table version, so a trash or
                # restore re-reads and re-marks.
                payload = _load_raw()
                with _mw()._office() as c:
                    return _mw()._marked(c._cn, payload)

            def _load_raw() -> dict:
                with _mw()._office() as c:
                    if role_name or lan:
                        from agent_coord.server.records.floor import v1_by_scope

                        return v1_by_scope(
                            c._cn,
                            v1_name,
                            "lan" if lan else "role",
                            lan or role_name,
                            client_fps=client_fps or None,
                            limit=page_lim,
                            cursor=page_cur,
                            parts=part_list or None,
                        )
                    from agent_coord.server.records import floor as rec_floor_mod

                    builder = getattr(rec_floor_mod, builder_name)
                    # v1 isolates + map/timeline joins: empty-on-match when ?fp= matches
                    # + lean list ?limit=/?cursor= (default limit 50; next cursor on response)
                    if builder_name in (
                        "v1_mailbox",
                        "v1_todos",
                        "v1_agents",
                        "v1_scores",
                        "v1_holds",
                        "v1_watchers",
                        "v1_events",
                        "v1_names",
                        "v1_map",
                        "v1_timeline",
                        "v1_tree_mail",
                        "v1_tree_todo",
                    ):
                        if builder_name in ("v1_tree_mail", "v1_tree_todo"):
                            kwargs = {
                                "projects": plist,
                                "limit": page_lim,
                                "cursor": page_cur,
                                "depth": parse_tree_depth(qs),
                                "parent_id": parse_tree_parent_id(qs),
                                "window": win_s,
                                "scope": wall,
                            }
                        else:
                            kwargs = {
                                "projects": plist,
                                "client_fps": client_fps or None,
                                "limit": page_lim,
                                "cursor": page_cur,
                            }
                            if builder_name in ("v1_mailbox", "v1_todos", "v1_scores", "v1_holds"):
                                kwargs["scope"] = wall
                        if builder_name == "v1_timeline":
                            kwargs["parts"] = part_list or None
                        return builder(c._cn, **kwargs)
                    # rooms (+ any future simple isolates): optional desk/scope
                    # for limited-trust membership filter (Host trust matrix).
                    if builder_name == "v1_rooms":
                        return builder(
                            c._cn,
                            projects=plist,
                            desk=desk_q,
                            scope=scope_q,
                            wall=wall,
                        )
                    return builder(c._cn, projects=plist)

            def _v1_n(payload: dict) -> int:
                if "mailbox" in payload:
                    return len(payload.get("mailbox") or [])
                if "needs" in payload or "issues" in payload:
                    return len(payload.get("needs") or []) + len(payload.get("issues") or [])
                if "events" in payload:
                    return len(payload.get("events") or [])
                if "timeline" in payload:
                    return len(payload.get("timeline") or [])
                if "agents" in payload:
                    return len(payload.get("agents") or [])
                if "kpis" in payload:
                    return len(payload.get("kpis") or [])
                if "locks" in payload:
                    return len(payload.get("locks") or [])
                if "watchers" in payload:
                    return len(payload.get("watchers") or [])
                if "catalog" in payload:
                    return len(payload.get("catalog") or [])
                if "trees" in payload:
                    return len(payload.get("trees") or [])
                return 0

            try:
                if want_timings:
                    payload = load_payload()
                    n = _v1_n(payload)
                    ms = (_mw().time.perf_counter() - t0) * 1000.0
                    payload = dict(payload)
                    payload["timings"] = {"sql_ms": round(ms, 1), "resp_b": 0, "n": n}
                    body = _mw()._json(payload)
                    payload["timings"]["resp_b"] = len(body)
                    body = _mw()._json(payload)
                    cached = False
                else:
                    def produce() -> bytes:
                        return _mw()._json(load_payload())

                    body, cached = _mw().cached_read(cache_key, produce, ttl=None)
                    n = 0
                    ms = (_mw().time.perf_counter() - t0) * 1000.0
                self._send(200, body, "application/json; charset=utf-8")
                try:
                    from agent_coord.server.push import api_log, perf_log

                    api_log(
                        f"GET /api/v1/{v1_name} 200 ms={ms:.0f} projects={plist!r} resp_b={len(body)}"
                    )
                    perf_log(
                        f"api.v1.{v1_name.replace('-', '_')}",
                        ms,
                        status=200,
                        n=n,
                        resp_b=len(body),
                        cache=1 if cached else 0,
                    )
                except Exception:
                    pass
            except Exception as e:
                try:
                    from agent_coord.server.push import api_log, mill_admin_alert, perf_log

                    ms = (_mw().time.perf_counter() - t0) * 1000.0
                    api_log(f"GET /api/v1/{v1_name} 500 ms={ms:.0f} err={e}")
                    perf_log(f"api.v1.{v1_name.replace('-', '_')}", ms, status=500, err=str(e)[:160])
                    with _mw()._office() as c2:
                        mill_admin_alert(c2._cn, f"GET /api/v1/{v1_name}: {e}", command="floor")
                except Exception:
                    pass
                self._send(500, _mw()._json({"error": _mw().err_text(e)}), "application/json; charset=utf-8")
            return True
        return False
