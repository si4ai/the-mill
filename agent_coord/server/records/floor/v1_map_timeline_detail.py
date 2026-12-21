"""Joined /api/v1 map and timeline, one letter or card detail, and the office glance.

Split out of agent_coord/server/records/floor.py with no behavior change.
"""
from __future__ import annotations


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


def v1_map(
    cn,
    project: str | None = None,
    projects: list[str] | None = None,
    client_fps: dict[str, str] | None = None,
    *,
    limit: int | None = None,
    cursor: str | None = None,
    parts: list[str] | None = None,
) -> dict[str, Any]:
    """Joined FLOOR Map isolate: agents + mail (mailbox).

    Same keys as GET /api/floor?parts=agents,mail so wall Map paint can drop in.
    Per-part ?fp= empty-on-match; ?limit=/?cursor= via apply_floor_list_page
    (primary pageable part = mail).
    """
    del parts  # locked agents,mail
    mail_ps, want = _floor()._v1_project_scope(project, projects)
    out = _floor()._v1_envelope(["agents", "mail"])
    page_lim, page_cur = _floor().parse_list_page(limit=limit, cursor=cursor)
    client_fps = {str(k).lower(): str(v).lower() for k, v in (client_fps or {}).items() if k and v}
    fps_out: dict[str, str] = {}
    agents_skip = mail_skip = False
    if mail_ps:
        agents_fp = _floor()._projects_part_fp(cn, mail_ps, "agents")
        if agents_fp:
            fps_out["agents"] = agents_fp
            agents_skip = client_fps.get("agents") == agents_fp
        mail_fp = _floor()._projects_part_fp(cn, mail_ps, "mail")
        if mail_fp:
            fps_out["mail"] = mail_fp
            mail_skip = client_fps.get("mail") == mail_fp
    if fps_out:
        out["fp"] = fps_out
    agents: list[dict] = []
    if not agents_skip:
        agents = _floor().build_agents(cn, mail_ps, want)
        for a in agents:
            if a.get("id") in (None, ""):
                a["id"] = a.get("owner") or a.get("pid") or ""
    mailbox: list[dict] = []
    desk_unread: dict[str, int] = {}
    if not mail_skip:
        mailbox, desk_unread = _floor().build_mailbox(cn, mail_ps, want)
    out["agents"] = agents
    out["mailbox"] = mailbox
    out["desk_unread"] = desk_unread
    _floor().apply_floor_list_page(
        out, limit=page_lim, cursor=page_cur, partset={"agents", "mail"}
    )
    return out

def v1_timeline(
    cn,
    project: str | None = None,
    projects: list[str] | None = None,
    client_fps: dict[str, str] | None = None,
    *,
    limit: int | None = None,
    cursor: str | None = None,
    parts: list[str] | None = None,
) -> dict[str, Any]:
    """Joined FLOOR Timeline isolate: agents + events|timeline.

    Default parts=agents,events (LAN style). Pass parts=agents,timeline (or
    parts=timeline) for project-style activity buckets. Same keys as
    /api/floor?parts=agents,events|agents,timeline. Per-part ?fp= for agents
    and events (timeline has no mill_fp). ?limit=/?cursor= on pageable lists.
    """
    mail_ps, want = _floor()._v1_project_scope(project, projects)
    raw_parts: list[str] = []
    for raw in parts or []:
        for x in str(raw).split(","):
            x = x.strip().lower()
            if x and x not in raw_parts:
                raw_parts.append(x)
    use_timeline = "timeline" in raw_parts and "events" not in raw_parts
    if use_timeline:
        part_names = ["agents", "timeline"]
    else:
        part_names = ["agents", "events"]
    out = _floor()._v1_envelope(part_names)
    page_lim, page_cur = _floor().parse_list_page(limit=limit, cursor=cursor)
    client_fps = {str(k).lower(): str(v).lower() for k, v in (client_fps or {}).items() if k and v}
    fps_out: dict[str, str] = {}
    agents_skip = events_skip = False
    if mail_ps:
        agents_fp = _floor()._projects_part_fp(cn, mail_ps, "agents")
        if agents_fp:
            fps_out["agents"] = agents_fp
            agents_skip = client_fps.get("agents") == agents_fp
        if not use_timeline:
            events_fp = _floor()._projects_part_fp(cn, mail_ps, "events")
            if events_fp:
                fps_out["events"] = events_fp
                events_skip = client_fps.get("events") == events_fp
    if fps_out:
        out["fp"] = fps_out
    agents: list[dict] = []
    if not agents_skip:
        agents = _floor().build_agents(cn, mail_ps, want)
        for a in agents:
            if a.get("id") in (None, ""):
                a["id"] = a.get("owner") or a.get("pid") or ""
    out["agents"] = agents
    if use_timeline:
        proj_slug = mail_ps[0] if mail_ps else _floor()._nm("the-mill")
        # timeline has no mill_fp; always build (activity buckets)
        out["timeline"] = _floor()._timeline(cn, proj_slug, "24h")
        # page agents (cursor primary) + clamp timeline to first page
        _floor().apply_floor_list_page(
            out, limit=page_lim, cursor=page_cur, partset={"agents"}
        )
        tl_page, _tl_nxt = _floor().page_activity_rows(
            list(out.get("timeline") or []), limit=page_lim, cursor=None
        )
        out["timeline"] = tl_page
    else:
        events: list[dict] = []
        if not events_skip:
            events = _floor().build_events(cn, mail_ps, want)
        out["events"] = events
        _floor().apply_floor_list_page(
            out, limit=page_lim, cursor=page_cur, partset={"agents", "events"}
        )
    return out

def v1_mail(cn, mail_id: int) -> dict[str, Any]:
    """GET /api/v1/mail/{id} - one letter full body (open/detail; not list lean)."""
    mid = int(mail_id)
    out = _floor()._v1_envelope(["mail"])
    letter = _floor().rec_mail.letter_row(cn, mid)
    if not letter:
        rows = _floor().rec_mail.get(cn, mid)
        if not rows:
            out["error"] = "mail not found"
            out["mail"] = None
            return out
        letter = rows[0]
    dest_rows = _floor().rec_mail.to_list(cn, mid)
    crumbs = _floor().rec_mail.tree_crumbs(cn, mid)
    created = _floor().iso6(letter.get("created") or letter.get("updated"))
    out["mail"] = _floor().rec_mail.public_mail(
        {
            "id": mid,
            "created": created or letter.get("created"),
            "desk": letter.get("desk"),
            "sender_roster": letter.get("sender_roster"),
            "body": letter.get("body") or "",
        },
        dest_rows,
        crumbs=crumbs or None,
        lean=False,
    )
    return out

def v1_todo(cn, todo_id: int) -> dict[str, Any]:
    """GET /api/v1/todo/{id} - one card full detail (open/detail; not list lean)."""
    tid = int(todo_id)
    out = _floor()._v1_envelope(["todos"])
    rows = _floor().rec_todo.get(cn, tid)
    if not rows:
        out["error"] = "todo not found"
        out["todo"] = None
        return out
    r = rows[0]
    st = r.get("status") or "open"
    fields = _floor().rec_todo.unpack(r.get("body") or "", r.get("id"))
    out["todo"] = {
        "roster_id": _floor()._nm(r.get("roster")),
        "need_id": str(r.get("id") or ""),  # need_id = card id (todo.id)
        "id": r.get("id"),
        "status": st,
        "detail": fields["detail"],
        "progress": fields["progress"],
        "assigned": _floor()._nm(r.get("assigned")),
        "creator": _floor()._nm(r.get("creator")),
        "volunteer": _floor()._nm(r.get("assigned")),
        "asker": _floor()._nm(r.get("creator")),
    }
    return out

def office_glance(
    cn, project_id: str | None = None, *, window: str = "24h"
) -> dict[str, Any]:
    """GET /api/office-glance - slice of floor, not leftover Coord."""
    w = (window or "24h").strip().lower()
    if w not in ("1h", "24h", "7d"):
        w = "24h"
    plist = []
    if project_id:
        plist = [x.strip() for x in str(project_id).split(",") if x.strip()]
    f = _floor().floor(
        cn,
        None if len(plist) != 1 else plist[0],
        projects=plist or None,
    )
    g = f.get("office_glance") or {}
    g["window"] = w
    g["desk_unread"] = f.get("desk_unread") or {}
    g["projects"] = f.get("projects") or plist
    return g
