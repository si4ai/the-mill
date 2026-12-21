"""Builders for each floor part: mailbox, todos, typed trees, names, events, holds, scores, agents, rooms.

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


def build_mailbox(
    cn,
    mail_ps: list[str],
    want: set[str] | None = None,
) -> tuple[list[dict], dict[str, int]]:
    """Mailbox isolate: mill_mail_list JOIN dests grouped + one batch tree_crumbs."""
    mailbox: list[dict] = []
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
        if want and _floor()._nm(mp) not in want and not _floor()._keep(row, want):
            continue
        mailbox.append(row)
    return mailbox, _floor()._desk_unread(mailbox)

def _desk_unread(mailbox: list[dict]) -> dict[str, int]:
    """Letters per recipient desk over the listed rows."""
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
    return desk_unread

def build_todos(
    cn,
    mail_ps: list[str],
    want: set[str] | None = None,
    *,
    lean: bool = True,
    scope: WallScope = SCOPE_ALL,
) -> tuple[list[dict], list[dict]]:
    """Todos isolate: mill_todo_select -> needs + issues.
    lean=True (list/poll): truncate detail to LIST_TEXT_MAX; set detail_trunc when
    clipped (omit the flag when full). #818: cards carry no doing key.
    """
    needs: list[dict] = []
    issues: list[dict] = []
    for mp, mp_rows in _floor()._todo_by_aff(cn, mail_ps):
        for r in mp_rows:
            st = r.get("status") or "open"
            # card 1193: desks= is the volunteer or the asker; window= cuts on card updated.
            if not scope.desk_hit(r.get("assigned"), r.get("creator")) or not scope.in_window(r.get("updated")):
                continue
            fields = _floor().rec_todo.unpack(r.get("body") or "", r.get("id"))
            detail = fields["detail"]
            detail_trunc = False
            if lean:
                detail, detail_trunc = _floor().lean_text(detail)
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
    return needs, issues

def build_trees_typed(
    cn,
    want: set[str] | None,
    type_filter: str,
    roster_ids: list[int] | None = None,
) -> list[dict]:
    """Full slice of glance trees for one activity type (mail|todo). Not progressive."""
    typ = (type_filter or "").strip().lower()
    names = {int(r["id"]): str(r.get("name") or "") for r in _floor().rec_name.select(cn, include_deleted=True)}
    whole = typ in ("mail", "todo")
    if typ == "mail":
        raw_rows = _floor().rec_tree.mail_forest_rows(cn, roster_ids)
    elif typ == "todo":
        raw_rows = _floor().rec_tree.todo_forest_rows(cn, roster_ids)
    else:
        raw_rows = None
    trees = _floor()._floor_trees(
        cn,
        want,
        {},
        {},
        names,
        roster_ids,
        rows=raw_rows,
        keep_all_nodes=whole,
    )
    out: list[dict] = []
    for tree in trees:
        nodes = [n for n in (tree.get("nodes") or []) if str(n.get("type") or "") == typ]
        if not nodes:
            continue
        for node in nodes:
            lft = int(node.get("lft") or 0)
            rgt = int(node.get("rgt") or 0)
            node["depth"] = sum(
                1
                for other in nodes
                if int(other.get("lft") or 0) < lft and int(other.get("rgt") or 0) > rgt
            )
            node["has_children"] = any(
                other is not node
                and int(other.get("lft") or 0) > lft
                and int(other.get("rgt") or 0) < rgt
                for other in nodes
            )
        out.append({**tree, "nodes": nodes})
    return out

def build_names(
    cn,
    mail_ps: list[str],
    want: set[str] | None = None,
    *,
    name_rows: list[dict] | None = None,
) -> list[dict]:
    """Names (glossary) isolate: catalog from name table (include deleted)."""
    del mail_ps, want  # office-global catalog; floor does not filter by project
    rows = name_rows if name_rows is not None else _floor().rec_name.select(cn, include_deleted=True)
    return _floor()._name_catalog(rows)

SCOPE_EVENTS_LIMIT = 120  # mill_floor_part events LIMIT (sp_floor_scope.sql)

def stamp_event_state(cn, events: list[dict] | None) -> list[dict]:
    """Role and station events come from mill_floor_part, which has no state column.

    Stamp each row with the state mill_activity_select gives (#91/#92): deleted
    (any type), sent (live letter), or None. One office-wide read covers the
    usual case. A row older than that read is looked up per desk, and a desk's
    own newest SCOPE_EVENTS_LIMIT rows always hold every row of that desk the
    scope read could return.
    """
    rows = [dict(r) for r in events or []]
    if not rows:
        return rows

    def key(typ: Any, ident: Any) -> tuple[str, str]:
        return (str(typ or ""), str(ident if ident is not None else ""))

    def row_key(r: dict) -> tuple[str, str]:
        return key(r.get("type") or r.get("kind"), r.get("id"))

    state: dict[tuple[str, str], _floor().Any] = {}
    for a in _floor().rec_activity.select(cn, 0, _floor().LIST_PAGE_MAX):
        state[key(a.get("type"), a.get("id"))] = a.get("state")
    missing = {
        (_floor()._nm(r.get("owner")), str(r.get("owner_type") or ""))
        for r in rows
        if row_key(r) not in state and _floor()._nm(r.get("owner"))
    }
    if missing:
        names = {_floor()._nm(o) for o, _t in missing}
        desk_ids: set[int] = set()
        for n in _floor().rec_name.select(cn, include_deleted=True):
            nm = _floor()._nm(n.get("name"))
            if nm not in names:
                continue
            typ = str(n.get("type") or "")
            if (nm, typ) in missing or (nm, "") in missing:
                desk_ids.add(int(n["id"]))
        for did in sorted(desk_ids):
            for a in _floor().rec_activity.select(cn, did, _floor().SCOPE_EVENTS_LIMIT):
                state.setdefault(key(a.get("type"), a.get("id")), a.get("state"))
    for r in rows:
        r["state"] = state.get(row_key(r))
    return rows

def build_events(
    cn,
    mail_ps: list[str],
    want: set[str] | None = None,
) -> list[dict]:
    """Events isolate: mill_activity_select (LIST_PAGE_MAX) + want filter."""
    del mail_ps  # scope via want (activity is global select then _keep)
    events: list[dict] = []
    for r in _floor().rec_activity.select(cn, 0, _floor().LIST_PAGE_MAX):
        proj_s = _floor()._nm(r.get("roster"))
        ev = {
            "id": r.get("id"),
            "kind": r.get("type"),
            "type": r.get("type"),
            "at": _floor().iso6(r.get("updated") or r.get("lastUpdate")),
            "owner": _floor()._nm(r.get("desk")),
            "roster_id": proj_s,
            "desk_id": r.get("desk_id"),
            "state": r.get("state"),
        }
        if _floor()._keep(ev, want):
            events.append(ev)
    return events

def build_holds(
    cn,
    mail_ps: list[str],
    want: set[str] | None = None,
    *,
    scope: WallScope = SCOPE_ALL,
) -> list[dict]:
    """Currently held locks. One row per resource, not per project. Free rows stay out.

    Card 1193: desks= is the holder; window= cuts on held-since (hold.updated).
    """
    del mail_ps, want
    locks: list[dict] = []
    for r in _floor().rec_hold.find(cn, held=True):
        if r.get("desk_id") is None:
            continue
        if not scope.desk_hit(r.get("desk")) or not scope.in_window(r.get("updated")):
            continue
        locks.append(
            {
                "id": r.get("id"),
                "roster_id": _floor()._nm(r.get("roster")),
                "resource": _floor()._nm(r.get("resource")),
                "owner": _floor()._nm(r.get("desk")),
                "holder_dead": False,
            }
        )
    return locks

def build_scores(
    cn,
    mail_ps: list[str],
    want: set[str] | None = None,
    *,
    scope: WallScope = SCOPE_ALL,
) -> list[dict]:
    """Scores isolate: mill_score_select per project and Office; dedupe owner|kpi|aff."""
    kpis: list[dict] = []
    from agent_coord.server.admin.guard import office_name

    score_ps = list(dict.fromkeys([*(mail_ps or []), office_name(cn)]))  # #722: id 1's name
    seen_kpi: set[tuple] = set()
    for mp, mp_rows in _floor()._score_by_aff(cn, score_ps):
        for r in mp_rows:
            aff = _floor()._nm(r.get("roster"))
            row = {
                "id": r.get("id"),
                "roster_id": aff,
                "project_id": aff,
                "kpi": _floor()._nm(r.get("kpi")),
                "value": r.get("value") or "",
                "target": r.get("target") or "",
                "note": r.get("note") or "",
                "owner": _floor()._nm(r.get("desk")),
                # Card 1160: when the score row was last written (naive book clock).
                "updated": _floor().iso6(r.get("updated")),
            }
            key = (row["owner"], row["kpi"], aff)
            if key in seen_kpi:
                continue
            # card 1193: desks= is the score's desk; window= cuts on score updated.
            if not scope.desk_hit(row["owner"]) or not scope.in_window(r.get("updated")):
                continue
            office = aff in (_floor().CONST_OFFICE,) or int(_floor()._gid(r) or 0) == 1
            if office or _floor()._keep(row, want):
                seen_kpi.add(key)
                kpis.append(row)
    return kpis

def build_agents(
    cn,
    mail_ps: list[str],
    want: set[str] | None = None,
) -> list[dict]:
    """Agents for each project: mill_join_select, skipping a join row with no token_hash."""
    from agent_coord.lib.observe import heartbeat_flags

    agents: list[dict] = []
    seen: set[_floor().Any] = set()
    scopes = list(mail_ps) if mail_ps else [""]
    for mp in scopes:
        for r in _floor().rec_join.select(cn, mp):
            # A join row with no token_hash is not a live seat.
            if not str(r.get("token_hash") or "").strip():
                continue
            rid = r.get("id")
            if rid in seen:
                continue
            seen.add(rid)
            pid_s = _floor()._nm(mp) if mp else _floor()._nm(r.get("roster"))
            hb = r.get("updated") or r.get("lastUpdated")
            alive, stale = heartbeat_flags(hb)
            row = {
                "id": rid,
                "roster_id": pid_s,
                "owner": _floor()._nm(r.get("desk")),
                "pid": r.get("pid") or rid,
                "role": "",
                "alive": alive,
                "stale": stale,
                "heartbeat": _floor().iso6(hb),
                "doing_n": int(r.get("doing_n") or 0),  # card 1207: live doings, no focus text
                "root": "",
            }
            lan = str(r.get("lan_ip") or "").strip()
            if lan:
                row["lan_ip"] = lan
            if mp or _floor()._keep(row, want):
                agents.append(row)
    return agents

def build_rooms(
    cn,
    want: set[str] | None = None,
    roster_ids: list[int] | None = None,
) -> list[dict]:
    """Lean mail room roots only (type=mail lft=1). No letter bodies.

    Every room, at every trust level (#672, S-3): nothing is private between
    desks in an office, and the Wall shows humans every room.
    """

    aff = roster_ids
    if aff is None and want:
        aff = _floor()._v1_aff_ids(cn, want)
    names = {int(r["id"]): str(r.get("name") or "") for r in _floor().rec_name.select(cn, include_deleted=True)}
    rows = _floor().rec_tree.mail_room_root_rows(cn, aff)
    enriched: list[dict] = []
    for raw in rows:
        rid = int(raw.get("id") or 0)
        try:
            aff_id = int(raw.get("roster_id") or 0)
        except (TypeError, ValueError):
            aff_id = 0
        aff_s = _floor()._nm(str(names.get(aff_id) or ""))
        lft = int(raw.get("lft") or 0)
        rgt = int(raw.get("rgt") or 0)
        enriched.append(
            {
                "tree": str(raw.get("tree") or ""),
                "type": "mail",
                "id": rid,
                "lft": lft,
                "rgt": rgt,
                # card 958: size = letter count on a mail-only tree
                "size": ((rgt - lft + 1) // 2) if rgt >= lft else 0,
                "roster_id": aff_s,
                "title": "",
                "status": "mail",
                "who": "",
            }
        )
    return _floor().rec_tree.pack_trees(enriched)
