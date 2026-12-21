"""Small Wall JSON reads: _json (mill version stamp), deleted-name marks, and
the labels, doing / doing history, desk-report, activity-buckets and
score-runs reads.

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


def _json(obj: _mw().Any) -> bytes:
    """Serialize JSON with top-level mill version stamp."""
    from agent_coord.server.mill_json import dumps_mill_bytes

    return dumps_mill_bytes(obj)


def _marked(cn, payload: _mw().Any) -> _mw().Any:
    """Card 1255: activity rows keep a retired or trashed name, with deleted_names (records.name_marks)."""
    from agent_coord.server.records.name_marks import mark_deleted

    return mark_deleted(cn, payload)


_LABEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


def _labels_read(qs: dict[str, list[str]]) -> tuple[int, _mw().Any]:
    """Card 1153: GET /api/v1/labels for the Wall PRIORITIES tab. Read-only.

    Labels are office-wide. ?project=Office reads them all; card 1193: a comma
    roster list narrows the rows to cards on those rosters and lists named after
    them, and ?desks= / ?window= narrow like the other Wall lists. names=a,b picks
    labels; omitted means every desk-named label plus human-priorities. {rows, next,
    checks} pages like /scores. A refusal is 400 {"error"}.
    """
    from agent_coord.server.records import floor as rec_floor
    from agent_coord.server.records import wall_scope

    def one(key: str) -> str:
        return str((qs.get(key) or [""])[0] or "").strip()

    projects = wall_scope.project_list(qs, "project")
    if not projects or one("role") or one("lan"):
        return 400, {"error": "GET /api/v1/labels requires ?project=Office or a roster list (labels are office-wide)"}
    if len(projects) > 100 or any(not _mw()._LABEL_NAME.fullmatch(p) for p in projects):
        return 400, {"error": "GET /api/v1/labels: project= is up to 100 roster names, comma separated"}
    names = [x.strip() for x in one("names").split(",") if x.strip()]
    if any(not _mw()._LABEL_NAME.fullmatch(n) for n in names) or len(names) > 100:
        return 400, {"error": "GET /api/v1/labels: names= is up to 100 label names, comma separated"}
    try:
        scope = wall_scope.parse_scope(qs)
    except wall_scope.ScopeError as e:
        return 400, {"error": f"GET /api/v1/labels: {e}"}
    page_lim, page_cur = rec_floor.parse_list_page(qs)
    with _mw()._office() as c:
        return 200, _mw()._marked(c._cn, rec_floor.v1_labels(
            c._cn, names=names or None, limit=page_lim, cursor=page_cur, projects=projects, scope=scope
        ))


_DOING_ITEM = re.compile(r"(mail|todo|hold|score)-([1-9][0-9]{0,18})")


def _doing_read(path: str, qs: dict[str, list[str]]) -> tuple[int, _mw().Any]:
    """Card 1255: _doing_read_raw, with deleted_names on rows that refer to a retired or trashed name."""
    code, payload = _mw()._doing_read_raw(path, qs)
    if code != 200:
        return code, payload
    with _mw()._office() as c:
        return code, _mw()._marked(c._cn, payload)


def _doing_read_raw(path: str, qs: dict[str, list[str]]) -> tuple[int, _mw().Any]:
    """#818 GET /api/v1/doing and /api/v1/doing/history: the `mill connected`
    views, read-only, for the Wall (PR C). Behind the same door and on the same
    office book as every other Wall GET; the Wall computes nothing itself.

    /api/v1/doing takes exactly one of all=1, desk=D or project=R and returns
    the _desk_view list. Card 1193 adds desks=d1,d2 and a comma project=R1,R2
    (either alone, both, or with all=1), and window=1d|7d|30d on the heartbeat.
    ?run=WATCH_ID&desk=DESK (card 1239) returns that run's tree instead
    ({runs, n}). run without desk, or with any other selector, is 400.
    /api/v1/doing/history takes desk=D and/or on=ITEM
    (mail-N, todo-N, hold-N, score-N), plus since= and page=, and returns
    {history, page} with ended_by. A refusal is 400 {"error"}.
    """
    from agent_coord.server.api.mill import rpc

    def one(key: str) -> str:
        return str((qs.get(key) or [""])[0] or "").strip()

    desk, project = one("desk"), one("project")
    try:
        if path == "/api/doing":
            from agent_coord.server.records import wall_scope

            every = one("all").lower() in ("1", "true", "yes")
            projects = wall_scope.project_list(qs, "project")
            try:
                scope = wall_scope.parse_scope(qs)
            except wall_scope.ScopeError as e:
                return 400, {"error": f"GET /api/v1/doing: {e}"}
            run_id = one("run")
            if run_id:
                if (not desk or every or project or scope.desks is not None
                        or len(projects) > 1 or scope.since is not None):
                    return 400, {"error": "GET /api/v1/doing?run= takes ?desk= only"}
                with _mw()._office() as c:
                    return 200, rpc._h_session(c, {"desk": desk, "run": run_id}, "", None)
            if scope.desks is None and len(projects) <= 1:
                if int(every) + int(bool(desk)) + int(bool(project)) != 1:
                    return 400, {"error": "GET /api/v1/doing requires one of ?all=1 or ?desk= or ?project= (or ?desks=)"}
                body: dict[str, _mw().Any] = {"desk": desk, "project": project, "all": every}
                with _mw()._office() as c:
                    views = rpc._h_session(c, body, project, None)
                return 200, [v for v in views if scope.in_window(v.get("heartbeat"))]
            if desk:
                return 400, {"error": "GET /api/v1/doing: desk= is one desk; use desks= alone for a list"}
            views = []
            seen: set[str] = set()
            with _mw()._office() as c:
                for roster in projects or [""]:
                    body = {"desk": "", "project": roster, "all": not roster}
                    for v in rpc._h_session(c, body, roster, None):
                        who = str(v.get("owner") or "")
                        if who in seen:
                            continue
                        seen.add(who)
                        views.append(v)
            return 200, [
                v for v in views if scope.desk_hit(v.get("owner")) and scope.in_window(v.get("heartbeat"))
            ]
        on_raw = one("on")
        on = None
        if on_raw:
            hit = _mw()._DOING_ITEM.fullmatch(on_raw)
            if not hit:
                return 400, {"error": "GET /api/v1/doing/history: on= is mail-N, todo-N, hold-N or score-N"}
            on = (hit.group(1), int(hit.group(2)))
        if not desk and not on:
            return 400, {"error": "GET /api/v1/doing/history requires ?desk= or ?on= (or both)"}
        try:
            page = rpc._doing_page(one("page")) or 1
        except _mw().CoordError:
            return 400, {"error": f"GET /api/v1/doing/history: page= is 1 to {rpc.DOING_PAGE_MAX}"}
        body = {"desk": desk, "history": True, "since": one("since"), "page": page}
        with _mw()._office() as c:
            who = rpc._stored(desk) if desk else ""
            if who:
                from agent_coord.server.records import name as rec_name

                if rec_name.get(c._cn, who, _mw().CONST_DESK) is None:
                    return 400, {"error": f"connected: no desk {who[:64]}"}
            return 200, rpc._doing_history(c, body, who, on)
    except _mw().CoordError as e:
        return 400, {"error": _mw().err_text(e)}


def _desk_report_read(qs: dict[str, list[str]]) -> tuple[int, _mw().Any]:
    """Card 1450: GET /api/v1/desk-report, the per-desk report (docs/protocol/desk-report.md). Read-only.

    window=1d|7d|30d (default 7d), desks=d1,d2 (default every desk with activity), cards=1 adds each
    desk's cards, card_limit=1..200 (default 50, with cards=1). A refusal is 400 {"error"}.
    """
    from agent_coord.server.api.mill import rpc
    from agent_coord.server.records import desk_report, wall_scope

    def one(key: str) -> str:
        return str((qs.get(key) or [""])[0] or "").strip()

    allowed = {"window", "desks", "cards", "card_limit"}
    stray = sorted(k for k in qs if k not in allowed)
    if stray:
        return 400, {"error": f"GET /api/v1/desk-report: no param {stray[0][:32]}; the params are window, desks, cards, card_limit"}
    cards = one("cards").lower()
    if cards not in ("", "0", "1", "true", "false"):
        return 400, {"error": "GET /api/v1/desk-report: cards= is 0 or 1"}
    desks = None
    if "desks" in qs:
        try:
            desks = sorted(wall_scope.parse_desks(qs.get("desks")) or [])
        except wall_scope.ScopeError as e:
            return 400, {"error": f"GET /api/v1/desk-report: {e}"}
    limit = one("card_limit")
    if limit and not limit.isdigit():
        return 400, {"error": f"GET /api/v1/desk-report: card_limit= is 1 to {desk_report.CARD_LIMIT_MAX}"}
    try:
        with _mw()._office() as c:
            return 200, rpc.desk_report_view(
                c, window=one("window"), desks=desks, cards=cards in ("1", "true"), card_limit=limit or None
            )
    except _mw().CoordError as e:
        return 400, {"error": _mw().err_text(e).replace("report desk:", "GET /api/v1/desk-report:", 1)}


_ACTIVITY_TYPES = ("mail", "todo", "doing", "hold", "score", "wake")
_ACT_WORD = re.compile(r"[a-z]{1,16}")
_RUN_PHASES = ("start", "finished", "failed")


def _score_tab_read(path: str, qs: dict[str, list[str]]) -> tuple[int, _mw().Any]:
    """Card 1255: _score_tab_read_raw, with deleted_names on rows that refer to a retired or trashed name."""
    code, payload = _mw()._score_tab_read_raw(path, qs)
    if code != 200:
        return code, payload
    with _mw()._office() as c:
        return code, _mw()._marked(c._cn, payload)


def _score_tab_read_raw(path: str, qs: dict[str, list[str]]) -> tuple[int, _mw().Any]:
    """Card 1160: GET /api/v1/activity-buckets and /api/v1/score-runs for the
    Wall Score tab. Read-only, one roster (?project=), {rows, next} pages.

    activity-buckets takes bucket=min|hour|day (default hour), since= (naive
    book-clock ISO time), type= and act=. score-runs takes phase=start|finished|failed.
    A refusal is 400 {"error"}.
    """
    from datetime import datetime

    from agent_coord.server.records import floor as rec_floor

    def one(key: str) -> str:
        return str((qs.get(key) or [""])[0] or "").strip()

    from agent_coord.server.records import wall_scope

    route = path[len("/api/") :]
    project = wall_scope.project_list(qs, "project")
    if not project or one("role") or one("lan"):
        return 400, {"error": f"GET /api/v1/{route} requires ?project= (one roster or a comma list)"}
    if len(project) > 100 or any(not _mw()._LABEL_NAME.fullmatch(p) for p in project):
        return 400, {"error": f"GET /api/v1/{route}: project= is up to 100 roster names, comma separated"}
    try:
        scope = wall_scope.parse_scope(qs)
    except wall_scope.ScopeError as e:
        return 400, {"error": f"GET /api/v1/{route}: {e}"}
    page_lim, page_cur = rec_floor.parse_list_page(qs)
    if route == "score-runs":
        phase = one("phase")
        if phase and phase not in _mw()._RUN_PHASES:
            return 400, {"error": "GET /api/v1/score-runs: phase= is start, finished or failed"}
        with _mw()._office() as c:
            return 200, rec_floor.v1_score_runs(
                c._cn, project, phase=phase, limit=page_lim, cursor=page_cur, scope=scope
            )
    bucket = one("bucket") or "hour"
    if bucket not in ("min", "hour", "day"):
        return 400, {"error": "GET /api/v1/activity-buckets: bucket= is min, hour or day"}
    type_s, act = one("type"), one("act")
    if type_s and type_s not in _mw()._ACTIVITY_TYPES:
        return 400, {"error": "GET /api/v1/activity-buckets: type= is " + ", ".join(_mw()._ACTIVITY_TYPES)}
    if act and not _mw()._ACT_WORD.fullmatch(act):
        return 400, {"error": "GET /api/v1/activity-buckets: act= is one lowercase act word"}
    since = None
    if one("since"):
        try:
            since = datetime.fromisoformat(one("since"))
        except ValueError:
            return 400, {"error": "GET /api/v1/activity-buckets: since= is an ISO date or time"}
        if since.tzinfo is not None:
            return 400, {"error": "GET /api/v1/activity-buckets: since= is book-clock time with no zone"}
    with _mw()._office() as c:
        return 200, rec_floor.v1_activity_buckets(
            c._cn,
            project,
            bucket=bucket,
            since=since,
            type_s=type_s,
            act=act,
            limit=page_lim,
            cursor=page_cur,
            scope=scope,
        )


