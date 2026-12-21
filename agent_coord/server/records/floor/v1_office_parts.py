"""/api/v1 isolates for agents, scores, Score tab activity and runs, holds, labels, watchers, events and names.

Split out of agent_coord/server/records/floor.py with no behavior change.
"""
from __future__ import annotations
from ..wall_scope import ALL as SCOPE_ALL


_OWNER_DICT: dict | None = None


class _OwnerView:
    """Attribute access to one floor module's namespace dict."""

    __slots__ = ("_ns",)

    def __init__(self, ns: dict) -> None:
        object.__setattr__(self, "_ns", ns)

    def __getattr__(self, name: str):
        try:
            return self._ns[name]
        except KeyError:
            raise AttributeError(name) from None


def _floor():
    """The floor module these names belong to, looked up per call.

    Every name that lived at the top of the former records/floor.py is read
    through it, so a test or caller that patches or replaces
    agent_coord.server.records.floor.<name> is seen here exactly as when the
    code lived in floor.py. The namespace dict is used, so a copy of the
    package __init__ loaded from __file__ under another module name still
    resolves to its own namespace.
    """
    ns = _OWNER_DICT
    if ns is None:
        import sys

        ns = sys.modules["agent_coord.server.records.floor"].__dict__
    return _OwnerView(ns)


def v1_agents(
    cn,
    project: str | None = None,
    projects: list[str] | None = None,
    client_fps: dict[str, str] | None = None,
    *,
    limit: int | None = None,
    cursor: str | None = None,
) -> dict[str, Any]:
    """Agents isolate. ?fp=agents:hex empty-on-match (body skip; fp echoed).
    Lean list page: ?limit= (default 50) + ?cursor=; response next cursor or null.
    """
    mail_ps, want = _floor()._v1_project_scope(project, projects)
    out = _floor()._v1_envelope(["agents"])
    page_lim, page_cur = _floor().parse_list_page(limit=limit, cursor=cursor)
    client_fps = {str(k).lower(): str(v).lower() for k, v in (client_fps or {}).items() if k and v}
    agents_fp = _floor()._projects_part_fp(cn, mail_ps, "agents") if mail_ps else ""
    if agents_fp:
        out["fp"] = {"agents": agents_fp}
    if agents_fp and client_fps.get("agents") == agents_fp:
        out["agents"] = []
        out["next"] = None
        return out
    agents = _floor().build_agents(cn, mail_ps, want)
    for a in agents:
        if a.get("id") in (None, ""):
            a["id"] = a.get("owner") or a.get("pid") or ""
    page, nxt = _floor().page_by_cursor(agents, page_lim, page_cur)
    out["agents"] = page
    out["next"] = nxt
    return out

def v1_scores(
    cn,
    project: str | None = None,
    projects: list[str] | None = None,
    client_fps: dict[str, str] | None = None,
    *,
    limit: int | None = None,
    cursor: str | None = None,
    scope: WallScope = SCOPE_ALL,
) -> dict[str, Any]:
    """Scores isolate. ?fp=scores:hex empty-on-match (body skip; fp echoed).
    Card 1193: ?desks= is the score's desk; ?window= cuts on score updated.
    Lean list page: ?limit= (default 50) + ?cursor=; response next cursor or null.
    """
    mail_ps, want = _floor()._v1_project_scope(project, projects)
    out = _floor()._v1_envelope(["scores"])
    page_lim, page_cur = _floor().parse_list_page(limit=limit, cursor=cursor)
    client_fps = {str(k).lower(): str(v).lower() for k, v in (client_fps or {}).items() if k and v}
    scores_fp = _floor()._projects_part_fp(cn, mail_ps, "scores") if mail_ps else ""
    if scores_fp:
        out["fp"] = {"scores": scores_fp}
    if scores_fp and not scope.active and client_fps.get("scores") == scores_fp:
        out["kpis"] = []
        out["next"] = None
        return out
    kpis = _floor().build_scores(cn, mail_ps, want, scope=scope)
    for row in kpis:
        if row.get("id") in (None, ""):
            row["id"] = "|".join(
                str(row.get(k) or "") for k in ("owner", "kpi", "roster_id")
            )
    page, nxt = _floor().page_by_cursor(kpis, page_lim, page_cur)
    out["kpis"] = page
    out["next"] = nxt
    return out

def _roster_list(project: str | list[str]) -> list[str]:
    raws = project if isinstance(project, (list, tuple)) else str(project or "").split(",")
    return list(dict.fromkeys(_floor()._nm(x.strip()) for x in raws if str(x).strip()))

def v1_activity_buckets(
    cn,
    project: str | list[str],
    *,
    bucket: str = "hour",
    since: datetime | None = None,
    type_s: str = "",
    act: str = "",
    limit: int | None = None,
    cursor: str | None = None,
    scope: WallScope = SCOPE_ALL,
) -> dict[str, Any]:
    """Card 1160: Score tab activity counts for one roster.

    rows: updated (bucket start), type, act, desk, desk_id, roster, items, id.
    Lean list page: ?limit= (default 50) + ?cursor=; next cursor or null.
    Card 1193: project is a roster or a comma list (rows of every roster, oldest
    bucket first); ?desks= narrows to those desks; ?window= is a since= (the later wins).
    """
    page_lim, page_cur = _floor().parse_list_page(limit=limit, cursor=cursor)
    rosters = _floor()._roster_list(project)
    if scope.since is not None and (since is None or scope.since > since):
        since = scope.since
    rows = []
    for roster in rosters:
        rows.extend(r for r in _floor().rec_activity.buckets(cn, roster, bucket, since, type_s, act) if scope.desk_hit(r.get("desk")))
    if len(rosters) > 1:
        rows.sort(key=lambda r: (str(r.get("updated") or ""), str(r.get("type") or ""), str(r.get("act") or ""),
                                 int(r.get("desk_id") or 0), str(r.get("roster") or "")))
    for row in rows:
        row["id"] = "|".join(str(row.get(k) or "") for k in ("updated", "type", "act", "desk_id"))
        if len(rosters) > 1:
            row["id"] += "|" + str(row.get("roster") or "")
    page, nxt = _floor().page_by_cursor(rows, page_lim, page_cur)
    out = _floor()._v1_envelope(["activity-buckets"])
    out["bucket"] = bucket
    out["rows"] = page
    out["next"] = nxt
    return out

def v1_score_runs(
    cn,
    project: str | list[str],
    *,
    phase: str = "",
    limit: int | None = None,
    cursor: str | None = None,
    scope: WallScope = SCOPE_ALL,
) -> dict[str, Any]:
    """Card 1160: Score tab tw runs for one roster, newest first.

    rows: id, desk, phase, last_run, at, plus the stored dwell and end fields.
    Lean list page: ?limit= (default 50) + ?cursor=; next cursor or null.
    Card 1193: project is a roster or a comma list (merged, newest first);
    ?desks= narrows to those desks; ?window= cuts on at.
    """
    page_lim, page_cur = _floor().parse_list_page(limit=limit, cursor=cursor)
    rosters = _floor()._roster_list(project)
    rows = []
    for roster in rosters:
        rows.extend(
            r for r in _floor().rec_score.runs(cn, roster, phase)
            if scope.desk_hit(r.get("desk")) and scope.in_window(r.get("at"))
        )
    if len(rosters) > 1:
        rows.sort(key=lambda r: (str(r.get("at") or ""), int(r.get("id") or 0)), reverse=True)
    page, nxt = _floor().page_by_cursor(rows, page_lim, page_cur)
    out = _floor()._v1_envelope(["score-runs"])
    out["rows"] = page
    out["next"] = nxt
    return out

def v1_holds(
    cn,
    project: str | None = None,
    projects: list[str] | None = None,
    client_fps: dict[str, str] | None = None,
    *,
    limit: int | None = None,
    cursor: str | None = None,
    scope: WallScope = SCOPE_ALL,
) -> dict[str, Any]:
    """Holds isolate. ?fp=holds:hex empty-on-match (body skip; fp echoed).
    Card 1193: ?desks= is the holder; ?window= cuts on held-since.
    Lean list page: ?limit= (default 50) + ?cursor=; response next cursor or null.
    """
    mail_ps, want = _floor()._v1_project_scope(project, projects)
    out = _floor()._v1_envelope(["holds"])
    page_lim, page_cur = _floor().parse_list_page(limit=limit, cursor=cursor)
    client_fps = {str(k).lower(): str(v).lower() for k, v in (client_fps or {}).items() if k and v}
    holds_fp = _floor()._projects_part_fp(cn, mail_ps, "holds") if mail_ps else ""
    if holds_fp:
        out["fp"] = {"holds": holds_fp}
    if holds_fp and not scope.active and client_fps.get("holds") == holds_fp:
        out["locks"] = []
        out["next"] = None
        return out
    locks = _floor().build_holds(cn, mail_ps, want, scope=scope)
    for row in locks:
        if row.get("id") in (None, ""):
            row["id"] = "|".join(
                str(row.get(k) or "") for k in ("resource", "owner", "roster_id")
            )
    page, nxt = _floor().page_by_cursor(locks, page_lim, page_cur)
    out["locks"] = page
    out["next"] = nxt
    return out

def v1_labels(
    cn,
    *,
    names: list[str] | None = None,
    limit: int | None = None,
    cursor: str | None = None,
    projects: list[str] | None = None,
    scope: WallScope = SCOPE_ALL,
) -> dict[str, Any]:
    """Card 1153: the Wall PRIORITIES tab. Office-wide label rows (records.label.wall_rows).

    rows: label, type, id, ord, updated, card (todo only). checks.off_roster lists
    desk-labelled cards on a roster that desk is not a member of (a fact, never a block).
    Lean list page: ?limit= (default 50) + ?cursor=; next cursor or null.
    """
    from .. import label as rec_label

    page_lim, page_cur = _floor().parse_list_page(limit=limit, cursor=cursor)
    rows = rec_label.wall_rows(cn, names)
    rows = _floor().narrow_label_rows(rows, projects, scope)
    off = [
        {"label": r["label"], "id": r["id"], "roster": r["card"]["roster"]}
        for r in rows
        if (r.get("card") or {}).get("off_roster")
    ]
    page, nxt = _floor().page_by_cursor(rows, page_lim, page_cur, get_key=lambda r: f"{r['label']}|{r['type']}|{r['id']}")
    out = _floor()._v1_envelope(["labels"])
    shown = [p for p in (projects or []) if p.casefold() != _floor().CONST_OFFICE.casefold()]
    out["project"] = ",".join(shown) if shown else _floor().CONST_OFFICE
    out["rows"] = page
    out["next"] = nxt
    out["checks"] = {"off_roster": off}
    return out

def narrow_label_rows(
    rows: list[dict], projects: list[str] | None, scope: WallScope = SCOPE_ALL
) -> list[dict]:
    """Card 1193: narrow office-wide label rows to the Wall filter.

    A project list other than Office alone keeps a row when its card's roster is
    listed or the label is named after a listed roster. desks= keeps a row whose
    label is a selected desk's list or whose card's volunteer is selected.
    window= keeps a row ranked (updated) or whose card moved (last_activity_at)
    inside the window.
    """
    picked = {p.casefold() for p in projects or [] if p.casefold() != _floor().CONST_OFFICE.casefold()}
    out = []
    for r in rows:
        card = r.get("card") or {}
        if picked and str(card.get("roster") or "").casefold() not in picked and str(r.get("label") or "").casefold() not in picked:
            continue
        if not scope.desk_hit(r.get("label"), card.get("volunteer")):
            continue
        if not scope.in_window(r.get("updated"), card.get("last_activity_at")):
            continue
        out.append(r)
    return out

def v1_watchers(
    cn,
    project: str | None = None,
    projects: list[str] | None = None,
    client_fps: dict[str, str] | None = None,
    *,
    limit: int | None = None,
    cursor: str | None = None,
) -> dict[str, Any]:
    """Watchers isolate. ?fp=watchers:hex empty-on-match (body skip; fp echoed).
    Lean list page: ?limit= (default 50) + ?cursor=; response next cursor or null.
    Cursor key is type:id (same as floor list page for watchers).
    """
    mail_ps, want = _floor()._v1_project_scope(project, projects)
    out = _floor()._v1_envelope(["watchers"])
    page_lim, page_cur = _floor().parse_list_page(limit=limit, cursor=cursor)
    client_fps = {str(k).lower(): str(v).lower() for k, v in (client_fps or {}).items() if k and v}
    watchers_fp = _floor()._projects_part_fp(cn, mail_ps, "watchers") if mail_ps else ""
    if watchers_fp:
        out["fp"] = {"watchers": watchers_fp}
    if watchers_fp and client_fps.get("watchers") == watchers_fp:
        out["watchers"] = []
        out["next"] = None
        return out
    rows = _floor().build_watchers(cn, mail_ps, want)
    page, nxt = _floor().page_by_cursor(rows, page_lim, page_cur, get_key=_floor()._events_cursor_key)
    out["watchers"] = page
    out["next"] = nxt
    return out

def v1_events(
    cn,
    project: str | None = None,
    projects: list[str] | None = None,
    client_fps: dict[str, str] | None = None,
    *,
    limit: int | None = None,
    cursor: str | None = None,
) -> dict[str, Any]:
    """Events isolate. ?fp=events:hex empty-on-match (body skip; fp echoed).
    Lean list page: ?limit= (default 50) + ?cursor=; response next cursor or null.
    Cursor key is type:id (same as floor list page for events).
    """
    mail_ps, want = _floor()._v1_project_scope(project, projects)
    out = _floor()._v1_envelope(["events"])
    page_lim, page_cur = _floor().parse_list_page(limit=limit, cursor=cursor)
    client_fps = {str(k).lower(): str(v).lower() for k, v in (client_fps or {}).items() if k and v}
    events_fp = _floor()._projects_part_fp(cn, mail_ps, "events") if mail_ps else ""
    if events_fp:
        out["fp"] = {"events": events_fp}
    if events_fp and client_fps.get("events") == events_fp:
        out["events"] = []
        out["next"] = None
        return out
    rows = _floor().build_events(cn, mail_ps, want)
    page, nxt = _floor().page_by_cursor(rows, page_lim, page_cur, get_key=_floor()._events_cursor_key)
    out["events"] = page
    out["next"] = nxt
    return out

def v1_names(
    cn,
    project: str | None = None,
    projects: list[str] | None = None,
    client_fps: dict[str, str] | None = None,
    *,
    limit: int | None = None,
    cursor: str | None = None,
) -> dict[str, Any]:
    """Names (glossary) isolate. ?fp=names:hex empty-on-match (body skip; fp echoed).
    Lean list page: ?limit= (default 50) + ?cursor=; response next cursor or null.
    Payload key catalog (same as floor parts=names). Cursor key is kind:name.
    """
    mail_ps, want = _floor()._v1_project_scope(project, projects)
    out = _floor()._v1_envelope(["names"])
    page_lim, page_cur = _floor().parse_list_page(limit=limit, cursor=cursor)
    client_fps = {str(k).lower(): str(v).lower() for k, v in (client_fps or {}).items() if k and v}
    names_fp = _floor()._projects_part_fp(cn, mail_ps, "names") if mail_ps else ""
    if names_fp:
        out["fp"] = {"names": names_fp}
    if names_fp and client_fps.get("names") == names_fp:
        out["catalog"] = []
        out["next"] = None
        return out
    rows = _floor().build_names(cn, mail_ps, want)
    page, nxt = _floor().page_by_cursor(rows, page_lim, page_cur, get_key=_floor()._names_cursor_key)
    out["catalog"] = page
    out["next"] = nxt
    return out
