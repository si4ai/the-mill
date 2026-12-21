"""GET /api/floor for one or more projects.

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


def floor(
    cn,
    project: str | None = None,
    projects: list[str] | None = None,
    parts: list[str] | None = None,
    client_fps: dict[str, str] | None = None,
    *,
    limit: int | None = None,
    cursor: str | None = None,
) -> dict[str, Any]:
    from agent_coord.helpers.ident import this_host
    from agent_coord.install.packver import package_version
    partset = {str(x).strip() for x in (parts or []) if str(x).strip()} or None
    def use(name: str) -> bool:
        return partset is None or name in partset
    want: set[str] | None = None
    if projects:
        want = {_floor()._nm(str(x).strip()) for x in projects if str(x).strip()}
    elif project:
        want = {_floor()._nm(str(project).strip())}
    if projects:
        p = _floor()._nm(str(projects[0]).strip())
    elif project:
        p = _floor()._nm(str(project).strip())
    else:
        p = ""
    client_fps = {str(k).lower(): str(v).lower() for k, v in (client_fps or {}).items() if k and v}
    fps_out: dict[str, str] = {}
    # Bare project names. mill_floor_fp looks up type project and that string.
    if projects:
        mail_ps = []
        for raw in projects:
            slug = _floor()._nm(str(raw).strip())
            if slug not in mail_ps:
                mail_ps.append(slug)
    elif p:
        mail_ps = [p]
    else:
        mail_ps = []
    def _fp_for(part: str) -> str:
        if mail_ps:
            return _floor()._projects_part_fp(cn, mail_ps, part)
        return _floor()._part_fp(cn, "project", "", part)
    mail_skip = False
    if use("mail"):
        cur = _fp_for("mail")
        fps_out["mail"] = cur
        mail_skip = client_fps.get("mail") == cur and bool(cur)
    trees_skip = False
    if use("trees"):
        cur = _fp_for("trees")
        fps_out["trees"] = cur
        trees_skip = client_fps.get("trees") == cur and bool(cur)
    todos_skip = False
    if use("todos"):
        cur = _fp_for("todos")
        fps_out["todos"] = cur
        todos_skip = client_fps.get("todos") == cur and bool(cur)
    agents_skip = False
    if use("agents"):
        cur = _fp_for("agents")
        fps_out["agents"] = cur
        agents_skip = client_fps.get("agents") == cur and bool(cur)
    scores_skip = False
    if use("scores"):
        cur = _fp_for("scores")
        fps_out["scores"] = cur
        scores_skip = client_fps.get("scores") == cur and bool(cur)
    holds_skip = False
    if use("holds"):
        cur = _fp_for("holds")
        fps_out["holds"] = cur
        holds_skip = client_fps.get("holds") == cur and bool(cur)
    events_skip = False
    if use("events"):
        cur = _fp_for("events")
        fps_out["events"] = cur
        events_skip = client_fps.get("events") == cur and bool(cur)
    agents = []
    if (use("agents") and not agents_skip) or (use("mail") and not mail_skip):
        agents = _floor().build_agents(cn, [p] if p else [""], want)
    if agents_skip:
        agents = []
    if not mail_ps:
        mail_ps = list({_floor()._nm(str(a.get("group_id") or "the-mill")) for a in agents} or ["the-mill"])
        # Recompute fps that depended on empty mail_ps once desks known (cold no-project rare).
        if use("mail") and "mail" in fps_out and not mail_skip:
            fps_out["mail"] = _fp_for("mail")
            mail_skip = client_fps.get("mail") == fps_out["mail"] and bool(fps_out["mail"])
        if use("trees") and "trees" in fps_out and not trees_skip:
            fps_out["trees"] = _fp_for("trees")
            trees_skip = client_fps.get("trees") == fps_out["trees"] and bool(fps_out["trees"])
    mailbox = []
    if use("mail") and not mail_skip:
        seen_mail: set[int] = set()
        pending: list[tuple[str, dict, list[dict]]] = []
        for mp, mp_rows in _floor()._mail_by_aff(cn, mail_ps):
            grouped = _floor().rec_mail.group_list_rows(mp_rows)
            for letter, dest_rows in grouped:
                mid = int(letter["id"])
                if mid in seen_mail:
                    continue
                seen_mail.add(mid)
                pending.append((mp, letter, dest_rows))
        crumbs_by = _floor().rec_mail.tree_crumbs_batch(cn, [int(letter["id"]) for _mp, letter, _d in pending])
        for mp, letter, dest_rows in pending:
            mid = int(letter["id"])
            created = _floor().iso6(letter.get("created"))
            row = _floor().rec_mail.public_mail(
                {
                    "id": mid,
                    "created": created,
                    "desk": letter.get("desk"),
                    "sender_roster": letter.get("sender_roster"),
                    "body": letter.get("body") or "",
                },
                dest_rows,
                crumbs=crumbs_by.get(mid) or None,
                lean=True,
            )
            # list_project scoped by mp; letter sender.roster is the project or role name
            if want and _floor()._nm(mp) not in want and not _floor()._keep(row, want):
                continue
            mailbox.append(row)
    needs = []
    issues = []
    if use("todos") and not todos_skip:
        for mp, mp_rows in _floor()._todo_by_aff(cn, mail_ps):
            for r in mp_rows:
                st = r.get("status") or "open"
                fields = _floor().rec_todo.unpack(r.get("body") or "", r.get("id"))
                detail, detail_trunc = _floor().lean_text(fields["detail"])
                card = {
                    "roster_id": _floor()._nm(r.get("roster")),
                    "need_id": str(r.get("id") or ""),  # need_id = card id (todo.id)
                    "id": r.get("id"),
                    "status": st,
                    "detail": detail,
                    "progress": fields["progress"],
                    "assigned": _floor()._nm(r.get("assigned")),
                    "creator": _floor()._nm(r.get("creator")),
                    "volunteer": _floor()._nm(r.get("assigned")),
                    "asker": _floor()._nm(r.get("creator")),
                }
                if detail_trunc:
                    card["detail_trunc"] = True
                if not _floor()._keep(card, want):
                    continue
                if st == "parked":
                    issues.append({**card, "title": "", "kind": "next"})
                else:
                    needs.append(card)
    events = []
    if use("events") and not events_skip:
        events = _floor().build_events(cn, mail_ps or [], want)
    locks = []
    if use("holds") and not holds_skip:
        locks = _floor().build_holds(cn, mail_ps or [], want)
    kpis = []
    if use("scores") and not scores_skip:
        kpis = _floor().build_scores(cn, mail_ps or [], want)
    desk_unread: dict[str, int] = {}
    for m in mailbox:
        tos = m.get("mail_tos") or []
        if tos:
            for t in tos:
                dst = str((t or {}).get("deskId") or (t or {}).get("desk") or "")
                if not dst or dst == "*":
                    continue
                desk_unread[dst] = desk_unread.get(dst, 0) + 1
        else:
            dst = str(m.get("dst") or "")
            if not dst or dst == "*":
                continue
            desk_unread[dst] = desk_unread.get(dst, 0) + 1
    g = _floor()._glance(agents, mailbox, needs)
    for d in g.get("desks") or []:
        d["unread"] = int(desk_unread.get(str(d.get("owner") or ""), 0) or 0)
    names = {}
    name_rows: list[dict] = []
    need_names = use("names") or ((use("trees") and not trees_skip) or use("watchers"))
    if use("names"):
        name_rows = _floor().rec_name.select(cn, include_deleted=True)
        names = {
            int(r["id"]): str(r.get("name") or "")
            for r in name_rows
            if r.get("deleted") is None
        }
    elif need_names:
        names = {int(r["id"]): str(r.get("name") or "") for r in _floor().rec_name.select(cn, include_deleted=True)}
    aff_ids = None
    if want:
        aff_ids = [i for i, nm in names.items() if nm in want or _floor()._nm(nm) in want]
    office_slug = _floor()._nm(names.get(1) or _floor().CONST_OFFICE)
    groups = sorted({a.get("group_id") or "" for a in agents if a.get("group_id")})
    todos: dict[int, dict] = {}
    for row in list(needs) + list(issues):
        try:
            todos[int(row.get("id") or 0)] = row
        except (TypeError, ValueError):
            continue
    mails: dict[int, dict] = {}
    for row in mailbox:
        try:
            mails[int(row.get("id") or 0)] = row
        except (TypeError, ValueError):
            continue
    trees = _floor()._floor_trees(cn, want, todos, mails, names, aff_ids) if (use("trees") and not trees_skip) else []
    watchers = (
        _floor().build_watchers(
            cn,
            mail_ps or [],
            want,
            todos=todos,
            mails=mails,
            names=names,
            roster_ids=aff_ids,
        )
        if use("watchers")
        else []
    )
    from agent_coord.config import mill_trust

    out = {
        "at": _floor().iso6(_floor().datetime.now()),
        "node": this_host(),
        "version": package_version(),
        # Mill trust matrix; Stations floor envelope carries the INVITE gate stamp.
        "trust": mill_trust(),
        "office": office_slug,
        "office_id": 1,
        "groups": groups,
        "locks": locks,
        "agents": agents,
        "events": events,
        "timeline": _floor()._timeline(cn, p or (mail_ps[0] if mail_ps else _floor()._nm("the-mill")), "24h") if use("timeline") else [],
        "parts": sorted(partset) if partset else [],
        "mailbox": mailbox,
        "kpis": kpis,
        "needs": needs,
        "issues": issues,
        "trees": trees,
        "watchers": watchers,
        "catalog": _floor().build_names(cn, mail_ps or [], want, name_rows=name_rows) if use("names") else [],
        "spend": [],
        "spend_lines": [],
        "desk_unread": desk_unread,
        "desk_human_required": {},
        "desk_attention": {},
        "office_glance": g,
        "live_agents": len({a.get("owner") for a in agents if a.get("owner")}),
        "live_locks": len(locks),
        "dead_holders": 0,
        "remote_holders": 0,
    }
    if fps_out:
        out["fp"] = fps_out
    # limit/cursor accepted for API signature; /api/floor pages AFTER board_view
    # (see middleware) so next matches post-TTL/fixture lists.
    del limit, cursor
    return out
