"""Wall floor rows: score misses, the project or role scope strip, recent
activity times, the /api/rows page rows per tab, and todo titles.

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


def _score_miss(last, target) -> bool:
    """Same rule as the Wall score chip: off target, not a blank or a pass."""
    text = str(last or "").strip().lower()
    if not text or any(w in text for w in ("not run", "leftover", "shipped", "stay", "none")):
        return False
    if any(w in text for w in ("fail", "starve", "miss")):
        return True

    def numish(s):
        raw = str(s or "").replace("*", "").strip()
        token = ""
        for ch in raw:
            if ch.isdigit() or ch in ".-":
                token += ch
            elif token:
                break
        try:
            return float(token) if token else None
        except ValueError:
            return None

    ln, tn = numish(last), numish(target)
    if ln is None or tn is None:
        return False
    if tn == 0:
        return ln != 0
    return ln < tn


def _scope_strip(cn, kind: str, label: str) -> dict:
    """Counts for one project or one role. No mail bodies, no full floor."""

    kind_sql = _mw().SCOPE_PROJECT if kind == _mw().SCOPE_PROJECT else _mw().SCOPE_ROLE
    empty = {
        "here": 0, "away": 0, "holds": 0, "unassigned": 0, "unread": 0, "misses": 0,
        "here_names": [], "away_names": [], "holds_rows": [], "unread_by": [], "miss_rows": [],
    }
    cur = cn.cursor()
    try:
        cur.execute(
            "SELECT id FROM name WHERE deleted IS NULL AND type=%s AND name=%s",
            (kind_sql, label),
        )
        found = cur.fetchone()
        if not found:
            return empty
        aid = int(found[0])
        cur.execute(
            "SELECT d.name,"
            " (j.time_connect IS NOT NULL AND (j.time_disconnect IS NULL"
            "  OR j.time_connect >= j.time_disconnect)) AS connected"
            " FROM member m"
            " JOIN name d ON d.id = m.desk_id AND d.deleted IS NULL"
            " LEFT JOIN seat j ON j.desk_id = d.id"
            " WHERE m.name_id=%s ORDER BY d.name",
            (aid,),
        )
        here_names, away_names = [], []
        for name, on in cur.fetchall():
            label_name = _mw()._stored(str(name or ""))
            if on:
                here_names.append(label_name)
            else:
                away_names.append(label_name)
        cur.execute(
            "SELECT r.name, d.name FROM hold h"
            " JOIN name r ON r.id = h.resource_id"
            " JOIN name d ON d.id = h.desk_id"
            " JOIN (SELECT MILL_NOW() AS n) clk"
            " WHERE h.desk_id IS NOT NULL"
            " AND h.updated < clk.n - INTERVAL 1 DAY"
            " ORDER BY h.updated LIMIT 12",
        )
        holds_rows = [
            {"resource": _mw()._stored(str(r[0] or "")), "desk": _mw()._stored(str(r[1] or ""))}
            for r in cur.fetchall()
        ]
        cur.execute(
            "SELECT COUNT(*) FROM hold JOIN (SELECT MILL_NOW() AS n) clk WHERE desk_id IS NOT NULL"
            " AND updated < clk.n - INTERVAL 1 DAY",
        )
        holds = int((cur.fetchone() or [0])[0] or 0)
        cur.execute(
            "SELECT COUNT(*) FROM todo WHERE roster_id=%s"
            " AND status='open' AND assigned_id IS NULL",
            (aid,),
        )
        unassigned = int((cur.fetchone() or [0])[0] or 0)
        cur.execute(
            "SELECT ANY_VALUE(d.name), COUNT(*) FROM mail_to t"
            " JOIN name d ON d.id = t.desk_id"
            " JOIN mail m ON m.type = 'mail' AND m.id = t.id"
            " JOIN activity a ON a.type = 'mail' AND a.id = m.id"
            " WHERE t.opened IS NULL"
            " AND (m.roster_id=%s OR a.roster_id=%s)"
            " GROUP BY d.name ORDER BY d.name",
            (aid, aid),
        )
        unread_by = [
            {"desk": _mw()._stored(str(r[0] or "")), "n": int(r[1] or 0)}
            for r in cur.fetchall()
        ]
        cur.execute(
            "SELECT d.name, s.kpi, CAST(lp.value AS CHAR),"
            " JSON_UNQUOTE(JSON_EXTRACT(s.meta, '$.target')) FROM score s"
            " JOIN member m ON m.desk_id = s.desk_id AND m.name_id=%s"
            " JOIN name d ON d.id = s.desk_id"
            " LEFT JOIN score_point lp ON lp.id = ("
            " SELECT p2.id FROM score_point p2 WHERE p2.score_id = s.id"
            " ORDER BY p2.created DESC, p2.id DESC LIMIT 1)",
            (aid,),
        )
        miss_rows = []
        for dname, kname, val, tgt in cur.fetchall():
            if _mw()._score_miss(val, tgt):
                miss_rows.append({
                    "desk": _mw()._stored(str(dname or "")),
                    "kpi": _mw()._stored(str(kname or "")),
                })
        return {
            "here": len(here_names),
            "away": len(away_names),
            "holds": holds,
            "unassigned": unassigned,
            "unread": sum(r["n"] for r in unread_by),
            "misses": len(miss_rows),
            "here_names": here_names,
            "away_names": away_names,
            "holds_rows": holds_rows,
            "unread_by": unread_by,
            "miss_rows": miss_rows,
        }
    finally:
        cur.close()


def _utc_iso(epoch: _mw().Any) -> str | None:
    """Card 1191: a book epoch (UNIX_TIMESTAMP) as ISO 8601 UTC, seconds, e.g. 2026-11-13T01:05:07Z."""
    from datetime import datetime, timezone

    if epoch is None:
        return None
    try:
        return datetime.fromtimestamp(int(float(epoch)), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _recent(raw):
    if raw in (None, ""):
        return None
    if not isinstance(raw, dict):
        try:
            raw = _mw().json.loads(raw)
        except (TypeError, ValueError):
            return None
    if isinstance(raw, dict) and "at" in raw:
        # card 1191: when the activity row last changed, ISO UTC (the SQL hands an epoch).
        raw["at"] = _mw()._utc_iso(raw["at"])
    return raw


_RECENT_ACTIVITY_EXPR = (
    " IF(ra.id IS NULL, NULL, JSON_OBJECT("
    " 'type', ra.type, 'id', ra.id,"
    " 'roster_id', ra.roster_id,"
    " 'roster', aff.name, 'roster_type', aff.type,"
    " 'at', UNIX_TIMESTAMP(ra.updated),"
    " 'thing', CASE ra.type"
    "   WHEN 'mail' THEN LEFT(ml.body, 80)"
    "   WHEN 'todo' THEN LEFT(td.body, 80)"
    "   WHEN 'hold' THEN hr.name"
    "   WHEN 'score' THEN sc.kpi"
    "   WHEN 'doing' THEN jd.name"
    "   ELSE NULL END))"
)

_RECENT_ACTIVITY_JOINS = (
    " LEFT JOIN LATERAL ("
    "   SELECT type, id, roster_id, updated FROM activity USE INDEX (idx_desk_updated)"
    "   WHERE desk_id = {desk}"
    "   ORDER BY updated DESC LIMIT 1"
    " ) ra ON TRUE"
    " LEFT JOIN name aff ON aff.id = ra.roster_id"
    " LEFT JOIN mail ml ON ra.type = 'mail' AND ml.id = ra.id"
    " LEFT JOIN todo td ON ra.type = 'todo' AND td.id = ra.id"
    " LEFT JOIN hold ho ON ra.type = 'hold' AND ho.id = ra.id"
    " LEFT JOIN name hr ON hr.id = ho.resource_id"
    " LEFT JOIN score sc ON ra.type = 'score' AND sc.id = ra.id"
    " LEFT JOIN doing js ON ra.type = 'doing' AND js.id = ra.id"
    " LEFT JOIN name jd ON jd.id = js.desk_id"
)


def _page_rows(cn, tab: str, *, scope: str = "", desk: str = "", project: str = "", role_name: str = "", lan: str | None = None) -> dict:
    """Rows for one strip count and one point of view. Capped. No full bodies."""

    cur = cn.cursor()
    try:
        affil = None
        ids: list[int] = []
        if project or role_name:
            kind_sql = _mw().SCOPE_PROJECT if project else _mw().SCOPE_ROLE
            cur.execute(
                "SELECT id FROM name WHERE deleted IS NULL AND type=%s AND name=%s",
                (kind_sql, project or role_name),
            )
            found = cur.fetchone()
            if not found:
                return {"tab": tab, "rows": []}
            affil = int(found[0])
        else:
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
            if desk:
                where += " AND n.name=%s"
                params.append(desk)
            elif lan is not None:
                if lan:
                    where += " AND j.lan_ip=%s"
                    params.append(lan)
                else:
                    where += " AND (j.lan_ip IS NULL OR j.lan_ip='')"
            elif scope != "mine":
                return {"tab": tab, "rows": []}
            cur.execute(
                "SELECT n.id FROM name n JOIN seat j ON j.desk_id=n.id"
                " JOIN (SELECT MILL_NOW() AS n) clk WHERE " + where,
                tuple(params),
            )
            ids = [int(r[0]) for r in cur.fetchall() if r and r[0]]
            if not ids:
                return {"tab": tab, "rows": []}
        marks = ",".join(["%s"] * len(ids)) if ids else ""
        rows: list[dict] = []
        if tab == "here" and ids:
            cur.execute(
                "SELECT n.name,"
                " (j.time_connect IS NOT NULL AND (j.time_disconnect IS NULL"
                "  OR j.time_connect >= j.time_disconnect)) AS connected,"
                + _mw()._RECENT_ACTIVITY_EXPR
                + " FROM name n JOIN seat j ON j.desk_id=n.id"
                + _mw()._RECENT_ACTIVITY_JOINS.format(desk="n.id")
                + " WHERE n.id IN (" + marks + ") ORDER BY connected DESC, n.name LIMIT 40",
                tuple(ids),
            )
            rows = [
                {
                    "desk": _mw()._stored(str(r[0] or "")),
                    "connected": bool(r[1]),
                    "recent_activity": _mw()._recent(r[2]),
                }
                for r in cur.fetchall()
            ]
        elif tab == "here" and affil:
            cur.execute(
                "SELECT d.name,"
                " (j.time_connect IS NOT NULL AND (j.time_disconnect IS NULL"
                "  OR j.time_connect >= j.time_disconnect)) AS connected,"
                + _mw()._RECENT_ACTIVITY_EXPR
                + " FROM member m"
                " JOIN name d ON d.id=m.desk_id AND d.deleted IS NULL"
                " LEFT JOIN seat j ON j.desk_id=d.id"
                + _mw()._RECENT_ACTIVITY_JOINS.format(desk="d.id")
                + " WHERE m.name_id=%s ORDER BY connected DESC, d.name LIMIT 40",
                (affil,),
            )
            rows = [
                {
                    "desk": _mw()._stored(str(r[0] or "")),
                    "connected": bool(r[1]),
                    "recent_activity": _mw()._recent(r[2]),
                }
                for r in cur.fetchall()
            ]
        elif tab in ("unread",) and ids:
            cur.execute(
                "SELECT src.name, dst.name, LEFT(m.body, 80),"
                " TIMESTAMPDIFF(HOUR, t.created, mill_now())"
                " FROM mail_to t"
                " JOIN mail m ON m.id=t.id"
                " JOIN name dst ON dst.id=t.desk_id"
                " JOIN name src ON src.id=m.desk_id"
                " WHERE t.opened IS NULL AND t.desk_id IN (" + marks + ")"
                " ORDER BY t.created LIMIT 40",
                tuple(ids),
            )
            rows = [
                {"from": _mw()._stored(str(r[0] or "")), "to": _mw()._stored(str(r[1] or "")),
                 "text": str(r[2] or ""), "age": int(r[3] or 0)}
                for r in cur.fetchall()
            ]
        elif tab == "unread" and affil:
            cur.execute(
                "SELECT ANY_VALUE(d.name), COUNT(*), TIMESTAMPDIFF(HOUR, MIN(t.created), mill_now())"
                " FROM mail_to t JOIN name d ON d.id=t.desk_id"
                " JOIN mail m ON m.type = 'mail' AND m.id = t.id"
                " JOIN activity a ON a.type = 'mail' AND a.id = m.id"
                " WHERE t.opened IS NULL"
                " AND (m.roster_id=%s OR a.roster_id=%s)"
                " GROUP BY d.name ORDER BY COUNT(*) DESC LIMIT 40",
                (affil, affil),
            )
            rows = [
                {"to": _mw()._stored(str(r[0] or "")), "n": int(r[1] or 0), "age": int(r[2] or 0)}
                for r in cur.fetchall()
            ]
        elif tab == "claimed" and ids:
            cur.execute(
                "SELECT t.status, LEFT(t.body, 180), d.name, a.name,"
                " TIMESTAMPDIFF(HOUR, t.updated, mill_now())"
                " FROM todo t"
                " JOIN name d ON d.id=t.assigned_id"
                " JOIN name a ON a.id=t.roster_id"
                " WHERE t.status='claimed' AND t.assigned_id IN (" + marks + ")"
                " ORDER BY t.updated LIMIT 40",
                tuple(ids),
            )
            rows = [
                {"status": str(r[0] or ""), "title": _mw()._todo_title(r[1]),
                 "desk": _mw()._stored(str(r[2] or "")), "project": _mw()._stored(str(r[3] or "")),
                 "age": int(r[4] or 0)}
                for r in cur.fetchall()
            ]
        elif tab == "unassigned" and affil:
            cur.execute(
                "SELECT LEFT(t.body, 180), a.name, TIMESTAMPDIFF(HOUR, t.updated, mill_now())"
                " FROM todo t JOIN name a ON a.id=t.roster_id"
                " WHERE t.roster_id=%s AND t.status='open' AND t.assigned_id IS NULL"
                " ORDER BY t.updated LIMIT 40",
                (affil,),
            )
            rows = [
                {"status": "open", "title": _mw()._todo_title(r[0]),
                 "project": _mw()._stored(str(r[1] or "")), "age": int(r[2] or 0)}
                for r in cur.fetchall()
            ]
        elif tab == "holds" and ids:
            cur.execute(
                "SELECT r.name, d.name, an.name, TIMESTAMPDIFF(HOUR, h.updated, mill_now())"
                " FROM hold h"
                " JOIN name r ON r.id=h.resource_id"
                " JOIN name d ON d.id=h.desk_id"
                " JOIN activity act ON act.type='hold' AND act.id=h.id"
                " JOIN name an ON an.id=act.roster_id"
                " WHERE h.desk_id IN (" + marks + ")"
                " ORDER BY h.updated LIMIT 40",
                tuple(ids),
            )
            rows = [
                {"resource": _mw()._stored(str(r[0] or "")), "desk": _mw()._stored(str(r[1] or "")),
                 "project": _mw()._stored(str(r[2] or "")), "age": int(r[3] or 0)}
                for r in cur.fetchall()
            ]
        elif tab == "holds" and affil:
            cur.execute(
                "SELECT r.name, d.name, TIMESTAMPDIFF(HOUR, h.updated, mill_now())"
                " FROM hold h"
                " JOIN name r ON r.id=h.resource_id"
                " JOIN name d ON d.id=h.desk_id"
                " JOIN (SELECT MILL_NOW() AS n) clk"
                " WHERE h.desk_id IS NOT NULL"
                " AND h.updated < clk.n - INTERVAL 1 DAY"
                " ORDER BY h.updated LIMIT 40",
            )
            rows = [
                {"resource": _mw()._stored(str(r[0] or "")), "desk": _mw()._stored(str(r[1] or "")),
                 "age": int(r[2] or 0)}
                for r in cur.fetchall()
            ]
        elif tab == "misses":
            sql = (
                "SELECT d.name, s.kpi, CAST(lp.value AS CHAR),"
                " JSON_UNQUOTE(JSON_EXTRACT(s.meta, '$.target')) FROM score s"
                " JOIN name d ON d.id=s.desk_id"
                " LEFT JOIN score_point lp ON lp.id = ("
                " SELECT p2.id FROM score_point p2 WHERE p2.score_id = s.id"
                " ORDER BY p2.created DESC, p2.id DESC LIMIT 1)"
                " JOIN member m ON m.desk_id = s.desk_id WHERE "
            )
            if affil:
                cur.execute(sql + "m.name_id=%s LIMIT 80", (affil,))
            else:
                cur.execute(sql + "s.desk_id IN (" + marks + ") LIMIT 80", tuple(ids))
            for dname, kname, val, tgt in cur.fetchall():
                if not _mw()._score_miss(val, tgt):
                    continue
                rows.append({
                    "desk": _mw()._stored(str(dname or "")),
                    "kpi": _mw()._stored(str(kname or "")),
                    "value": str(val or ""),
                    "target": str(tgt or ""),
                })
                if len(rows) >= 40:
                    break
        if tab == "here" and rows:
            from agent_coord.server.records.doing import live_doings

            # card 1207 (wall-ui shape): each desk's live doings (tw runs), newest 20, and n.
            live = live_doings(cn, [r["desk"] for r in rows])
            for r in rows:
                got = live.get(r["desk"]) or {}
                r["n"] = got.get("n", 0)
                r["doings"] = got.get("doings", [])
        return {"tab": tab, "rows": rows}
    finally:
        cur.close()


def _todo_title(body) -> str:
    from agent_coord.server.records.todo import unpack

    raw = str(body or "")
    try:
        text = str(unpack(raw, "").get("detail") or "")
    except Exception:
        text = raw
    return " ".join(text.split())[:80]


