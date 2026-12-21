"""Floor for a role or a station scope, and the per-roster reads behind it.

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


def floor_scope(
    cn,
    kind: str,
    ident: str,
    parts: list[str] | None = None,
    client_fps: dict[str, str] | None = None,
    *,
    limit: int | None = None,
    cursor: str | None = None,
) -> dict[str, Any]:
    """One stored call per displayed part. kind is role or lan. No row discard pass."""
    from agent_coord.server.records.db import call
    from agent_coord.helpers.ident import this_host
    from agent_coord.install.packver import package_version
    kind_s = (kind or "").strip().lower()
    ident_s = _floor()._nm((ident or "").strip())
    partset = [p.strip() for p in (parts or []) if p and str(p).strip()]
    client_fps = {str(k).lower(): str(v).lower() for k, v in (client_fps or {}).items() if k and v}
    fps_out: dict[str, str] = {}
    agents: list[dict] = []
    mailbox: list[dict] = []
    needs: list[dict] = []
    issues: list[dict] = []
    locks: list[dict] = []
    kpis: list[dict] = []
    events: list[dict] = []
    def _skip(part: str) -> bool:
        if part not in partset:
            return False
        cur = _floor()._part_fp(cn, kind_s, ident_s, part)
        fps_out[part] = cur
        return bool(cur) and client_fps.get(part) == cur
    mail_skip = _skip("mail") if "mail" in partset else False
    trees_skip = _skip("trees") if "trees" in partset else False
    agents_skip = _skip("agents") if "agents" in partset else False
    todos_skip = _skip("todos") if "todos" in partset else False
    holds_skip = _skip("holds") if "holds" in partset else False
    scores_skip = _skip("scores") if "scores" in partset else False
    events_skip = _skip("events") if "events" in partset else False
    if "agents" in partset and not agents_skip:
        agents = call(cn, "mill_floor_part", [kind_s, ident_s, "agents"])
    if "mail" in partset and not mail_skip:
        raw_mail = call(cn, "mill_floor_part", [kind_s, ident_s, "mail"])
        seen_m: set[int] = set()
        ordered: list[dict] = []
        for r in raw_mail:
            mid = int(r.get("id") or 0)
            if not mid or mid in seen_m:
                continue
            seen_m.add(mid)
            ordered.append(r)
        # mill_floor_part mail carries every dest per letter (JSON_ARRAYAGG). Old shape
        # (one row per dest, no dests column) falls back to one batch tos_by_id.
        if all("dests" in r for r in ordered):
            dests = {int(r.get("id") or 0): _floor().rec_mail.dest_rows_json(r.get("dests")) for r in ordered}
        else:
            dests = _floor().rec_mail.tos_by_id(cn, list(seen_m))
        crumbs_by = _floor().rec_mail.tree_crumbs_batch(cn, list(seen_m))
        mailbox = []
        for r in ordered:
            mid = int(r.get("id") or 0)
            created = _floor().iso6(r.get("created") or r.get("updated") or r.get("at"))
            mailbox.append(
                _floor().rec_mail.public_mail(
                    {
                        "id": mid,
                        "created": created or r.get("created"),
                        "desk": r.get("desk") or r.get("src"),
                        "sender": r.get("sender"),
                        "sender_roster": r.get("sender_roster"),
                        "body": r.get("body") or "",
                    },
                    dests.get(mid, []),
                    crumbs=crumbs_by.get(mid) or None,
                    lean=True,
                )
            )
    if "todos" in partset and not todos_skip:
        for row in call(cn, "mill_floor_part", [kind_s, ident_s, "todos"]):
            # #818: cards have no title; a legacy stored doing heads the detail (as rec_todo.unpack).
            legacy = str(row.get("doing") or "").strip()
            raw_detail = str(row.get("detail") or "")
            if legacy and not raw_detail.startswith(legacy):
                raw_detail = legacy + ("\n" + raw_detail if raw_detail else "")
            detail, detail_trunc = _floor().lean_text(raw_detail)
            card = {
                "roster_id": row.get("roster_id") or "",
                "need_id": row.get("need_id") or "",
                "id": row.get("id"),
                "status": row.get("status") or "open",
                "detail": detail,
                "progress": row.get("progress") or "",
                "assigned": row.get("assigned") or "",
                "creator": row.get("creator") or "",
                "volunteer": row.get("assigned") or "",
                "asker": row.get("creator") or "",
            }
            if detail_trunc:
                card["detail_trunc"] = True
            if card["status"] == "parked":
                issues.append({**card, "title": "", "kind": "next"})
            else:
                needs.append(card)
    if "holds" in partset and not holds_skip:
        locks = call(cn, "mill_floor_part", [kind_s, ident_s, "holds"])
    if "scores" in partset and not scores_skip:
        kpis = call(cn, "mill_floor_part", [kind_s, ident_s, "scores"])
    if "events" in partset and not events_skip:
        events = _floor().stamp_event_state(cn, call(cn, "mill_floor_part", [kind_s, ident_s, "events"]))
    trees: list = []  # lan/role trees empty; fp still echoed when requested
    desk_unread: dict[str, int] = {}
    for m in mailbox:
        dst = str(m.get("dst") or "")
        if dst and dst != "*":
            desk_unread[dst] = desk_unread.get(dst, 0) + 1
    g = _floor()._glance(agents, mailbox, needs) if (agents or mailbox or needs) else {}
    from agent_coord.config import mill_trust

    out = {
        "at": _floor().iso6(_floor().datetime.now()),
        "node": this_host(),
        "version": package_version(),
        # Mill trust matrix; Stations floor envelope carries the INVITE gate stamp.
        "trust": mill_trust(),
        "office": "",
        "office_id": 1,
        "groups": [],
        "locks": locks,
        "agents": agents,
        "events": events,
        "timeline": [],
        "parts": sorted(set(partset)),
        "mailbox": mailbox,
        "kpis": kpis,
        "needs": needs,
        "issues": issues,
        "trees": trees,
        "watchers": [],
        "catalog": [],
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
    # limit/cursor accepted for API signature; /api/floor pages AFTER board_view.
    del limit, cursor
    return out

def v1_by_scope(
    cn,
    route: str,
    kind: str,
    ident: str,
    client_fps: dict[str, str] | None = None,
    *,
    limit: int | None = None,
    cursor: str | None = None,
    parts: list[str] | None = None,
) -> dict[str, Any]:
    """One /api/v1 part for a role or a station. Same keys as the project route.

    Agents, mail, todos, holds, scores, and events come from mill_floor_part.
    Names stay the office catalog. Rooms, trees, and watchers are empty here,
    matching the role and station floor envelope. A timeline part is empty;
    events are the activity rows for those desks.
    """
    route_s = (route or "").strip().lower()
    page_lim, page_cur = _floor().parse_list_page(limit=limit, cursor=cursor)
    if route_s == "names":
        return _floor().v1_names(cn, client_fps=client_fps, limit=limit, cursor=cursor)
    if route_s in ("rooms", "tree-mail", "tree-todo"):
        out = _floor()._v1_envelope(["rooms"] if route_s == "rooms" else ["trees"])
        out["trees"] = []
        out["next"] = None
        return out
    if route_s == "watchers":
        out = _floor()._v1_envelope(["watchers"])
        out["watchers"] = []
        out["next"] = None
        return out

    use_timeline = False
    if route_s == "map":
        part_list = ["agents", "mail"]
        envelope = ["agents", "mail"]
    elif route_s == "timeline":
        raw_parts: list[str] = []
        for raw in parts or []:
            for bit in str(raw).split(","):
                bit = bit.strip().lower()
                if bit and bit not in raw_parts:
                    raw_parts.append(bit)
        use_timeline = "timeline" in raw_parts and "events" not in raw_parts
        if use_timeline:
            part_list = ["agents"]
            envelope = ["agents", "timeline"]
        else:
            part_list = ["agents", "events"]
            envelope = ["agents", "events"]
    else:
        part_list = {
            "mailbox": ["mail"],
            "todos": ["todos"],
            "agents": ["agents"],
            "scores": ["scores"],
            "holds": ["holds"],
            "events": ["events"],
        }.get(route_s)
        if not part_list:
            raise ValueError(f"unknown v1 route {route_s}")
        envelope = list(part_list)
        if route_s == "mailbox":
            envelope = ["mail"]
        elif route_s == "scores":
            envelope = ["scores"]
        elif route_s == "holds":
            envelope = ["holds"]

    view = _floor().floor_scope(cn, kind, ident, part_list, client_fps=client_fps)
    out = _floor()._v1_envelope(envelope)
    if view.get("fp"):
        out["fp"] = view["fp"]

    def stamp_agents(rows: list[dict] | None) -> list[dict]:
        agents: list[dict] = []
        for raw in rows or []:
            row = dict(raw)
            if row.get("id") in (None, ""):
                row["id"] = row.get("owner") or row.get("pid") or ""
            agents.append(row)
        return agents

    if route_s == "agents":
        page, nxt = _floor().page_by_cursor(stamp_agents(view.get("agents")), page_lim, page_cur)
        out["agents"] = page
        out["next"] = nxt
        return out
    if route_s == "mailbox":
        page, nxt = _floor().page_by_cursor(list(view.get("mailbox") or []), page_lim, page_cur)
        out["mailbox"] = page
        out["desk_unread"] = view.get("desk_unread") or {}
        out["next"] = nxt
        return out
    if route_s == "todos":
        needs = list(view.get("needs") or [])
        issues = list(view.get("issues") or [])
        need_ids = {int(c.get("id") or 0) for c in needs}
        page, nxt = _floor().page_by_cursor(needs + issues, page_lim, page_cur)
        out["needs"] = [c for c in page if int(c.get("id") or 0) in need_ids]
        out["issues"] = [c for c in page if int(c.get("id") or 0) not in need_ids]
        out["next"] = nxt
        return out
    if route_s == "scores":
        rows = []
        for raw in view.get("kpis") or []:
            item = dict(raw)
            if item.get("id") in (None, ""):
                item["id"] = "|".join(
                    str(item.get(k) or "") for k in ("owner", "kpi", "roster_id")
                )
            rows.append(item)
        page, nxt = _floor().page_by_cursor(rows, page_lim, page_cur)
        out["kpis"] = page
        out["next"] = nxt
        return out
    if route_s == "holds":
        rows = []
        for raw in view.get("locks") or []:
            item = dict(raw)
            if item.get("id") in (None, ""):
                item["id"] = "|".join(
                    str(item.get(k) or "") for k in ("resource", "owner", "roster_id")
                )
            rows.append(item)
        page, nxt = _floor().page_by_cursor(rows, page_lim, page_cur)
        out["locks"] = page
        out["next"] = nxt
        return out
    if route_s == "events":
        page, nxt = _floor().page_by_cursor(
            list(view.get("events") or []), page_lim, page_cur, get_key=_floor()._events_cursor_key
        )
        out["events"] = page
        out["next"] = nxt
        return out
    if route_s == "map":
        out["agents"] = stamp_agents(view.get("agents"))
        out["mailbox"] = list(view.get("mailbox") or [])
        out["desk_unread"] = view.get("desk_unread") or {}
        _floor().apply_floor_list_page(
            out, limit=page_lim, cursor=page_cur, partset={"agents", "mail"}
        )
        return out
    out["agents"] = stamp_agents(view.get("agents"))
    if use_timeline:
        out["timeline"] = []
        _floor().apply_floor_list_page(out, limit=page_lim, cursor=page_cur, partset={"agents"})
        return out
    out["events"] = list(view.get("events") or [])
    _floor().apply_floor_list_page(
        out, limit=page_lim, cursor=page_cur, partset={"agents", "events"}
    )
    return out

def _by_aff(pairs: list[tuple[str, dict]]) -> list[tuple[str, list[dict]]]:
    """[(name, row), ...] -> [(name, [rows])] keeping first-seen name order."""
    out: list[tuple[str, list[dict]]] = []
    idx: dict[str, int] = {}
    for name, row in pairs:
        if name not in idx:
            idx[name] = len(out)
            out.append((name, []))
        out[idx[name]][1].append(row)
    return out

def _aff_names(names: list[str] | None) -> list[str]:
    """Drop blank names (no per-name fallback read); input order kept."""
    return [n for n in (names or []) if str(n or "").strip()]

def _mail_by_aff(cn, names: list[str]) -> list[tuple[str, list[dict]]]:
    """Mail letters per roster: blanks dropped, ids resolved once, one IN (...) read."""
    names = _floor()._aff_names(names)
    if not names:
        return []
    return _floor()._by_aff(_floor().rec_mail.list_rosters(cn, names))

def _todo_by_aff(cn, names: list[str]) -> list[tuple[str, list[dict]]]:
    """Todo cards per roster: blanks dropped, one IN (...) read."""
    names = _floor()._aff_names(names)
    if not names:
        return []
    return _floor()._by_aff(_floor().rec_todo.select_rosters(cn, names))

def _score_by_aff(cn, names: list[str]) -> list[tuple[str, list[dict]]]:
    """Score rows per roster: blanks dropped, one IN (...) read."""
    names = _floor()._aff_names(names)
    if not names:
        return []
    return _floor()._by_aff(_floor().rec_score.select_rosters(cn, names))

def _v1_project_scope(
    project: str | None = None,
    projects: list[str] | None = None,
) -> tuple[list[str], set[str] | None]:
    """Resolve project= / projects= into stored project names and a want set."""
    want: set[str] | None = None
    raws: list[str] = []
    if projects:
        raws = [str(x).strip() for x in projects if str(x).strip()]
    elif project:
        raws = [x.strip() for x in str(project).split(",") if x.strip()]
    if raws:
        want = set()
        for r in raws:
            want.add(_floor()._nm(_floor()._nm(r)))
            want.add(str(r).strip())
    mail_ps: list[str] = []
    for r in raws:
        slug = _floor()._nm(r)
        if slug not in mail_ps:
            mail_ps.append(slug)
    return mail_ps, want

def _v1_envelope(parts: list[str]) -> dict[str, Any]:
    from agent_coord.helpers.ident import this_host
    from agent_coord.install.packver import package_version
    from agent_coord.config import mill_trust

    return {
        "at": _floor().iso6(_floor().datetime.now()),
        "node": this_host(),
        "version": package_version(),
        "parts": list(parts),
        # Wall browse vs agent commands trust matrix (Host GO). Roles only.
        "trust": mill_trust(),
    }

def _v1_aff_ids(cn, want: set[str] | None) -> list[int] | None:
    if not want:
        return None
    names = {int(r["id"]): str(r.get("name") or "") for r in _floor().rec_name.select(cn)}
    return [i for i, nm in names.items() if nm in want or _floor()._nm(nm) in want]
