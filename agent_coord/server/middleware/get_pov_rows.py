"""Handler GET routes for the Wall POV (/api/pov), page rows (/api/rows) and
the scope strip (/api/strip).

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



class _GetPovRowsMethods:
    """GET /api/pov, /api/rows and /api/strip."""

    def _get_pov_rows(self, path: str) -> bool:
        if path == "/api/pov":
            qs = _mw().parse_qs(_mw().urlparse(self.path).query)
            part = ((qs.get("part") or [""])[0] or "").strip().lower()
            if part == "scores":
                window = ((qs.get("window") or ["7d"])[0] or "7d").strip()
                viewer = ((qs.get("viewer") or [""])[0] or "").strip()

                def produce_scores() -> bytes:
                    with _mw()._office() as c:
                        from agent_coord.server.records.score_part1 import read_scores

                        payload = read_scores(c._cn, window, viewer or None)
                    return _mw()._json(payload)

                self._send(200, produce_scores(), "application/json; charset=utf-8")
                return True
            pov_type = {"desks": "desk", "rosters": "roster"}.get(part)
            if not pov_type:
                self._send(
                    400,
                    _mw()._json({"error": "GET /api/pov requires ?part=desks|rosters|scores"}),
                    "application/json; charset=utf-8",
                )
                return True
            from agent_coord.server.allow import workstation_ip

            pov_ip = ""
            if part == "desks":
                pov_ip = workstation_ip((self.client_address or ("", 0))[0]) or ""
            pov_key = "pov|" + part + "|" + pov_ip

            def produce() -> bytes:
                with _mw()._office() as c:

                    cur = c._cn.cursor()
                    try:
                        if part == "desks":
                            cur.execute(
                                "SELECT n.name,"
                                " (j.time_connect IS NOT NULL AND (j.time_disconnect IS NULL"
                                " OR j.time_connect >= j.time_disconnect)) AS connected,"
                                " j.lan_ip, j.updated,"
                                + _mw()._RECENT_ACTIVITY_EXPR
                                + ", UNIX_TIMESTAMP(j.time_connect), UNIX_TIMESTAMP(j.time_disconnect)"
                                " FROM name n"
                                " JOIN seat j ON j.desk_id = n.id"
                                + _mw()._RECENT_ACTIVITY_JOINS.format(desk="n.id")
                                # card 1191: every station, whatever its age; the Wall filters.
                                # Retired desks and System (id 0, a seat that never connects) stay out.
                                + " WHERE n.deleted IS NULL AND n.type = %s AND n.id <> 0"
                                " ORDER BY (j.lan_ip IS NULL), j.lan_ip, j.updated DESC, n.name",
                                (pov_type,),
                            )
                            rows = []
                            for r in cur.fetchall():
                                if not r or not r[0]:
                                    continue
                                # card 1191: last connection is the later of time_connect and
                                # time_disconnect (live: the session's connect), never seat.updated.
                                stamps = [x for x in (r[5], r[6]) if x is not None]
                                rows.append({
                                    "name": _mw()._stored(str(r[0] or "")),
                                    "connected": bool(r[1]),
                                    "lan_ip": str(r[2] or ""),
                                    "updated": str(r[3] or ""),
                                    "last_connected": _mw()._utc_iso(max(stamps)) if stamps else None,
                                    "recent_activity": _mw()._recent(r[4]),
                                })
                        else:
                            # card 1204: same rows as mill member --all
                            from agent_coord.server.records import member as rec_member

                            rows = rec_member.list_rosters(c._cn)
                    finally:
                        cur.close()
                    if part == "desks":
                        from agent_coord.server.allow import workstation_ip
                        from agent_coord.server.records.doing import live_doings

                        # card 1207 (wall-ui shape): each desk's live doings (tw runs), newest 20, and n.
                        live = live_doings(c._cn, [rec["name"] for rec in rows])
                        mine = workstation_ip((self.client_address or ("", 0))[0])
                        groups: dict[str, list] = {}
                        for rec in rows:
                            groups.setdefault(rec["lan_ip"], []).append(rec)
                        rest = [ip for ip in groups if ip and ip != mine]
                        rest.sort(key=lambda ip: groups[ip][0]["updated"], reverse=True)
                        ordered = ([mine] if mine and mine in groups else []) + rest
                        ordered += [ip for ip in groups if not ip]
                        rows = []
                        for ip in ordered:
                            for rec in groups[ip]:
                                rows.append({
                                    "name": rec["name"],
                                    "connected": rec["connected"],
                                    "lan_ip": rec["lan_ip"],
                                    "last_connected": rec["last_connected"],
                                    "recent_activity": rec.get("recent_activity"),
                                    "n": (live.get(rec["name"]) or {}).get("n", 0),
                                    "doings": (live.get(rec["name"]) or {}).get("doings", []),
                                })
                        body = _mw()._json({"part": part, "mine": mine, "rows": rows})
                    else:
                        body = _mw()._json({"part": part, "rows": rows})
                return body

            try:
                body, _cached = _mw().cached_read(pov_key, produce)
                self._send(200, body, "application/json; charset=utf-8")
            except Exception as e:
                self._send(500, _mw()._json({"error": _mw().err_text(e)}), "application/json; charset=utf-8")
            return True
        if path == "/api/rows":
            qs = _mw().parse_qs(_mw().urlparse(self.path).query)
            tab = ((qs.get("tab") or ["here"])[0] or "here").strip().lower()
            scope = ((qs.get("scope") or [""])[0] or "").strip().lower()
            desk = ((qs.get("desk") or [""])[0] or "").strip()
            project = ((qs.get("project") or [""])[0] or "").strip()
            role_name = ((qs.get("role") or [""])[0] or "").strip()
            lan = ((qs.get("lan") or [""])[0] if "lan" in qs else None)
            rows_key = "|".join(
                ("rows", tab, scope, desk, project, role_name, "" if lan is None else lan)
            )

            def produce() -> bytes:
                with _mw()._office() as c:
                    return _mw()._json(_mw()._page_rows(
                        c._cn,
                        tab,
                        scope=scope,
                        desk=desk,
                        project=project,
                        role_name=role_name,
                        lan=lan,
                    ))

            try:
                body, _cached = _mw().cached_read(rows_key, produce)
                self._send(200, body, "application/json; charset=utf-8")
            except Exception as e:
                self._send(500, _mw()._json({"error": _mw().err_text(e)}), "application/json; charset=utf-8")
            return True
        if path == "/api/strip":
            qs = _mw().parse_qs(_mw().urlparse(self.path).query)
            scope = ((qs.get("scope") or [""])[0] or "").strip().lower()
            one = ((qs.get("desk") or [""])[0] or "").strip()
            project = ((qs.get("project") or [""])[0] or "").strip()
            role_name = ((qs.get("role") or [""])[0] or "").strip()
            if project or role_name:
                try:
                    with _mw()._office() as c:
                        body = _mw()._json(_mw()._scope_strip(
                            c._cn,
                            "project" if project else "role",
                            project or role_name,
                        ))
                    self._send(200, body, "application/json; charset=utf-8")
                except Exception as e:
                    self._send(500, _mw()._json({"error": _mw().err_text(e)}), "application/json; charset=utf-8")
                return True
            lan_set = "lan" in qs
            lan = ((qs.get("lan") or [""])[0] or "")
            if scope != "mine" and not one and not lan_set:
                self._send(
                    400,
                    _mw()._json({"error": "GET /api/strip requires scope=mine or desk= or lan="}),
                    "application/json; charset=utf-8",
                )
                return True
            try:
                with _mw()._office() as c:

                    cur = c._cn.cursor()
                    try:
                        where = (
                            "n.deleted IS NULL AND n.type = 'desk' AND ("
                            " (j.time_connect IS NOT NULL AND (j.time_disconnect IS NULL"
                            "  OR j.time_connect >= j.time_disconnect))"
                            " OR (j.time_disconnect IS NOT NULL"
                            "  AND j.time_disconnect >= clk.n - INTERVAL 1 DAY"
                            "  AND (j.time_connect IS NULL OR j.time_disconnect > j.time_connect))"
                            ")"
                        )
                        params: list = []
                        if one:
                            where += " AND n.name = %s"
                            params.append(one)
                        elif lan_set:
                            if lan:
                                where += " AND j.lan_ip = %s"
                                params.append(lan)
                            else:
                                where += " AND (j.lan_ip IS NULL OR j.lan_ip = '')"
                        cur.execute(
                            "SELECT n.id, n.name,"
                            " (j.time_connect IS NOT NULL AND (j.time_disconnect IS NULL"
                            "  OR j.time_connect >= j.time_disconnect)) AS connected"
                            " FROM name n JOIN seat j ON j.desk_id = n.id"
                            " JOIN (SELECT MILL_NOW() AS n) clk"
                            " WHERE " + where,
                            tuple(params),
                        )
                        picked = [
                            (int(r[0]), _mw()._stored(str(r[1] or "")), bool(r[2]))
                            for r in cur.fetchall() if r and r[0]
                        ]
                        ids = [i for i, _name, _on in picked]
                        here_names = [name for _i, name, on in picked if on]
                        stale_names = [name for _i, name, on in picked if not on]
                        here = len(here_names)
                        unread = claimed = holds = misses = 0
                        unread_by, claimed_by, holds_by, miss_rows = [], [], [], []
                        if ids:
                            marks = ",".join(["%s"] * len(ids))
                            cur.execute(
                                "SELECT ANY_VALUE(d.name), COUNT(*) FROM mail_to t"
                                " JOIN name d ON d.id = t.desk_id"
                                " WHERE t.opened IS NULL AND t.desk_id IN (" + marks + ")"
                                " GROUP BY d.name ORDER BY d.name",
                                tuple(ids),
                            )
                            unread_by = [
                                {"desk": _mw()._stored(str(r[0] or "")), "n": int(r[1] or 0)}
                                for r in cur.fetchall()
                            ]
                            unread = sum(r["n"] for r in unread_by)
                            cur.execute(
                                "SELECT ANY_VALUE(d.name), COUNT(*) FROM todo t"
                                " JOIN name d ON d.id = t.assigned_id"
                                " WHERE t.status='claimed' AND t.assigned_id IN (" + marks + ")"
                                " GROUP BY d.name ORDER BY d.name",
                                tuple(ids),
                            )
                            claimed_by = [
                                {"desk": _mw()._stored(str(r[0] or "")), "n": int(r[1] or 0)}
                                for r in cur.fetchall()
                            ]
                            claimed = sum(r["n"] for r in claimed_by)
                            cur.execute(
                                "SELECT ANY_VALUE(d.name), COUNT(*) FROM hold h"
                                " JOIN name d ON d.id = h.desk_id"
                                " WHERE h.desk_id IN (" + marks + ")"
                                " GROUP BY d.name ORDER BY d.name",
                                tuple(ids),
                            )
                            holds_by = [
                                {"desk": _mw()._stored(str(r[0] or "")), "n": int(r[1] or 0)}
                                for r in cur.fetchall()
                            ]
                            holds = sum(r["n"] for r in holds_by)
                            cur.execute(
                                "SELECT d.name, s.kpi, CAST(lp.value AS CHAR),"
                                " JSON_UNQUOTE(JSON_EXTRACT(s.meta, '$.target')) FROM score s"
                                " JOIN name d ON d.id = s.desk_id"
                                " LEFT JOIN score_point lp ON lp.id = ("
                                " SELECT p2.id FROM score_point p2 WHERE p2.score_id = s.id"
                                " ORDER BY p2.created DESC, p2.id DESC LIMIT 1)"
                                " WHERE s.desk_id IN (" + marks + ")"
                                " ORDER BY d.name, s.kpi",
                                tuple(ids),
                            )
                            for dname, kname, val, tgt in cur.fetchall():
                                if _mw()._score_miss(val, tgt):
                                    miss_rows.append({
                                        "desk": _mw()._stored(str(dname or "")),
                                        "kpi": _mw()._stored(str(kname or "")),
                                    })
                            misses = len(miss_rows)
                    finally:
                        cur.close()
                    body = _mw()._json({
                        "here": here,
                        "unread": unread,
                        "claimed": claimed,
                        "holds": holds,
                        "misses": misses,
                        "here_names": here_names,
                        "stale_names": stale_names,
                        "unread_by": unread_by,
                        "claimed_by": claimed_by,
                        "holds_by": holds_by,
                        "miss_rows": miss_rows,
                    })
                self._send(200, body, "application/json; charset=utf-8")
            except Exception as e:
                self._send(500, _mw()._json({"error": _mw().err_text(e)}), "application/json; charset=utf-8")
            return True
        return False
