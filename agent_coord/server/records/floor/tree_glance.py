"""Floor glance pieces: glance trees and node labels, watchers, the glance summary, the timeline, the name catalog.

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


def _nm(value: Any) -> str:
    return str(value or "").strip()

def _gid(r: dict[str, Any]):
    """SQL group_id (tables.sql) or leftover project_id alias."""
    return r.get("roster_id") or r.get("group_id") or r.get("project_id")

def window_bucket(window: str) -> tuple[datetime, str]:
    """15m->min, 1h->5min, 24h|1d->hour, 7d|1w->day, 30d->day."""
    w = (window or "24h").strip().lower()
    now = _floor().datetime.now()
    if w in ("15m", "15min"):
        return now - _floor().timedelta(minutes=15), "min"
    if w in ("1h", "hour"):
        return now - _floor().timedelta(hours=1), "5min"
    if w in ("7d", "week", "1w"):
        return now - _floor().timedelta(days=7), "day"
    if w == "30d":  # card 1193: the Wall's longest window
        return now - _floor().timedelta(days=30), "day"
    return now - _floor().timedelta(hours=24), "hour"  # 24h, and 1d (card 1193)

def _name_catalog(rows_in: list[dict]) -> list[dict]:
    """Every name, grouped for the glossary. Deleted stays in its group.

    name is the bare name and name_type is the kind. Both come from SQL.
    """
    import re
    rows: list[dict] = []
    unnamed = 0
    ordered = sorted(rows_in, key=lambda r: str(r.get("name") or "").lower())
    for rec in ordered:
        shown = str(rec.get("name") or "")
        if not shown:
            continue
        item = _floor().MillName(str(rec.get("name_type") or ""), shown)
        gone = rec.get("deleted") is not None or rec.get("trashed") is not None  # card 1255
        if item.type == _floor().CONST_TREE and re.fullmatch(r"[0-9a-f]{10}", item.str, re.I):
            unnamed += 1
            continue
        rows.append({"kind": item.type, "name": item.str, "deleted": gone})
    if unnamed:
        rows.append({"kind": "tree", "name": "", "n": unnamed, "hidden": True})
    return rows

def _clip(text: str, n: int = 80) -> str:
    s = " ".join(str(text or "").split())
    if len(s) <= n:
        return s
    return s[: n - 1] + "..."

def _meta_for(typ: str, iid: int, todos: dict, mails: dict, names: dict) -> dict[str, str]:
    if typ == _floor().CONST_TODO:
        row = todos.get(iid) or {}
        if not row:
            return {}
        return {
            "title": _floor()._clip(row.get("detail") or row.get("need_id")),
            "status": str(row.get("status") or ""),
            "who": str(row.get("volunteer") or row.get("asker") or ""),
        }
    if typ == _floor().CONST_MAIL:
        row = mails.get(iid) or {}
        if not row:
            return {}
        sender = row.get("sender") or row.get("src") or ""
        if isinstance(sender, dict):
            who = str(sender.get("deskId") or sender.get("desk") or "")
        else:
            who = str(sender)
        return {
            "title": _floor()._clip(row.get("body")),
            "status": "mail",
            "who": who,
        }
    return {}

def _filter_tree_nodes(nodes: list[dict], want: set[str] | None) -> list[dict]:
    if not want:
        return nodes
    hit = [i for i, node in enumerate(nodes) if _floor()._keep(node, want)]
    if not hit:
        return []
    keep: set[int] = set(hit)
    for i in hit:
        lft = int(nodes[i].get("lft") or 0)
        rgt = int(nodes[i].get("rgt") or 0)
        for j, anc in enumerate(nodes):
            if int(anc.get("lft") or 0) < lft and int(anc.get("rgt") or 0) > rgt:
                keep.add(j)
    kept = [nodes[i] for i in range(len(nodes)) if i in keep]
    for node in kept:
        lft = int(node.get("lft") or 0)
        rgt = int(node.get("rgt") or 0)
        node["depth"] = sum(
            1 for other in kept if int(other.get("lft") or 0) < lft and int(other.get("rgt") or 0) > rgt
        )
    return kept

def _tree_face(typ: str, raw: dict, meta: dict) -> tuple[str, str, str]:
    """Label a tree node. tree.type is an activity: mail todo doing hold score."""
    title = str(meta.get("title") or "")
    status = str(meta.get("status") or "")
    who = str(meta.get("who") or "")
    iid = raw.get("id")
    if typ == _floor().CONST_DOING:
        desk = _floor()._nm(str(raw.get("join_desk") or ""))
        doing = _floor()._clip(str(raw.get("join_doing") or ""))
        label = desk or title or f"doing {iid}"
        if doing:
            label = f"{label} | {doing}" if desk else doing
        return label, "doing", ""
    if typ == _floor().CONST_HOLD:
        res = _floor()._nm(str(raw.get("hold_resource") or ""))
        desk = _floor()._nm(str(raw.get("hold_desk") or ""))
        return res or title or f"hold {iid}", "hold", desk
    if typ == _floor().CONST_SCORE:
        kpi = _floor()._nm(str(raw.get("score_kpi") or ""))
        desk = _floor()._nm(str(raw.get("score_desk") or ""))
        return kpi or title or f"score {iid}", "score", desk
    if typ == _floor().CONST_TODO and raw.get("todo_body") is not None:
        fields = _floor().rec_todo.unpack(str(raw.get("todo_body") or ""), iid)
        label = _floor()._clip(fields.get("detail") or fields.get("need_id")) or title
        return label, str(raw.get("todo_status") or status or "todo"), who
    if typ == _floor().CONST_MAIL and raw.get("mail_body") is not None:
        src = _floor()._nm(str(raw.get("mail_src") or "")) or who
        return _floor()._clip(str(raw.get("mail_body") or "")) or title, "mail", src
    return title, status, who

def _floor_trees(
    cn,
    want: set[str] | None,
    todos: dict,
    mails: dict,
    names: dict,
    roster_ids: list[int] | None = None,
    *,
    rows: list[dict] | None = None,
    mail: bool = False,
    keep_all_nodes: bool = False,
) -> list[dict]:
    enriched = []
    if rows is not None:
        raw_rows = rows
    elif mail:
        raw_rows = _floor().rec_tree.mail_forest_rows(cn, roster_ids)
    else:
        raw_rows = _floor().rec_tree.glance_rows(cn, roster_ids)
    for raw in raw_rows:
        typ = str(raw.get("type") or "")
        iid = int(raw.get("id") or 0)
        aff = _floor()._nm(str(names.get(int(raw.get("roster_id") or 0)) or ""))
        meta = _floor()._meta_for(typ, iid, todos, mails, names)
        title, status, who = _floor()._tree_face(typ, raw, meta)
        enriched.append(
            {
                "tree": str(raw.get("tree") or ""),
                "type": typ,
                "id": iid,
                "lft": int(raw.get("lft") or 0),
                "rgt": int(raw.get("rgt") or 0),
                "roster_id": aff,
                "title": title,
                "status": status,
                "who": who,
            }
        )
    trees = []
    for tree in _floor().rec_tree.pack_trees(enriched):
        nodes = list(tree.get("nodes") or [])
        if not keep_all_nodes:
            nodes = _floor()._filter_tree_nodes(nodes, want)
        if want and not nodes:
            continue
        trees.append({**tree, "nodes": nodes})
    return trees

def build_watchers(
    cn,
    mail_ps: list[str],
    want: set[str] | None = None,
    *,
    todos: dict | None = None,
    mails: dict | None = None,
    names: dict | None = None,
    roster_ids: list[int] | None = None,
) -> list[dict]:
    """Watchers isolate: glance_rows + pack/group; title/status from todos/mails/names."""
    del mail_ps  # scope via roster_ids / want (holds-like call shape)
    todos = todos if todos is not None else {}
    mails = mails if mails is not None else {}
    if names is None:
        names = {int(r["id"]): str(r.get("name") or "") for r in _floor().rec_name.select(cn, include_deleted=True)}
    if roster_ids is None and want:
        roster_ids = [
            i for i, nm in names.items() if nm in want or _floor()._nm(nm) in want
        ]
    enriched = []
    for raw in _floor().rec_watcher.glance_rows(cn, roster_ids):
        typ = str(raw.get("type") or "")
        iid = int(raw.get("id") or 0)
        aff = _floor()._nm(str(names.get(int(raw.get("roster_id") or 0)) or ""))
        meta = _floor()._meta_for(typ, iid, todos, mails, names)
        title = str(meta.get("title") or "")
        status = str(meta.get("status") or "")
        if typ == _floor().CONST_SCORE:
            title = _floor()._nm(str(raw.get("kpi") or "")) or title
            status = "score"
        enriched.append(
            {
                "type": typ,
                "id": iid,
                "desk": _floor()._nm(str(raw.get("desk") or "")),
                "custom": raw.get("custom"),
                "roster_id": aff,
                "title": title,
                "status": status,
            }
        )
    rows = _floor().rec_watcher.group_watchers(_floor().rec_watcher.pack_watchers(enriched))
    if not want:
        return rows
    return [row for row in rows if _floor()._keep(row, want)]

def _keep(row: dict[str, Any], want: set[str] | None) -> bool:
    if not want:
        return True
    pid = str(
        row.get("roster_id")
        or row.get("roster")
        or row.get("group_id")
        or row.get("project_id")
        or ""
    )
    if pid in want:
        return True
    sender = row.get("sender")
    if isinstance(sender, dict):
        saff = str(sender.get("roster") or "")
        if saff and saff in want:
            return True
    for t in row.get("mail_tos") or []:
        aff = str((t or {}).get("roster") or "")
        if aff and aff in want:
            return True
    return False

def _glance(agents: list[dict], mailbox: list[dict], needs: list[dict], window: str = "24h") -> dict[str, Any]:
    desks = []
    seen: set[str] = set()
    for a in agents:
        owner = str(a.get("owner") or "")
        if not owner or owner in seen:
            continue
        seen.add(owner)
        alive = bool(a.get("alive"))
        stale = bool(a.get("stale")) if "stale" in a else (not alive)
        desks.append(
            {
                "owner": owner,
                "group_id": a.get("group_id") or a.get("project_id") or "",
                "role": a.get("role") or "",
                "doing_n": int(a.get("doing_n") or 0),  # card 1207: live doings (tw runs)
                "alive": alive,
                "stale": stale,
                "unread": 0,
                "human_required": 0,
                "needs_attention": False,
                "tokens": 0,
                "usd": 0,
                "jobs_done": 0,
                "owner_host": "",
            }
        )
    counts: dict[tuple[str, str], int] = {}
    for m in mailbox:
        sender = m.get("sender") or m.get("src") or ""
        if isinstance(sender, dict):
            src = str(sender.get("deskId") or sender.get("desk") or "")
        else:
            src = str(sender)
        if not src:
            continue
        dests = m.get("mail_tos") or []
        if dests:
            for t in dests:
                dst = str((t or {}).get("deskId") or (t or {}).get("desk") or "")
                if not dst or dst == "*":
                    continue
                key = (src, dst)
                counts[key] = counts.get(key, 0) + 1
        else:
            dst = str(m.get("dst") or "")
            if not dst or dst == "*":
                continue
            key = (src, dst)
            counts[key] = counts.get(key, 0) + 1
    edges = [
        {"src": a, "dst": b, "n": n}
        for (a, b), n in sorted(counts.items(), key=lambda kv: -kv[1])[:200]
    ]
    stale = sum(1 for n in needs if n.get("status") == "claimed" and n.get("stale"))
    return {"window": window, "desks": desks, "edges": edges, "stale_claims": stale}

def _timeline(cn, project: str, window: str = "24h") -> list[dict[str, Any]]:
    since, buck = _floor().window_bucket(window)
    out = []
    for r in _floor().rec_activity.bucket(cn, project, 0, "", since, buck):
        row = {
            "updated": _floor().iso6(r.get("updated") or r.get("lastUpdate") or r.get("lastUpdated")),
            "type": r.get("type"),
            "desk_id": r.get("desk_id"),
            "owner": _floor()._nm(r.get("desk")),
            "roster_id": _floor()._nm(r.get("roster")),
            "n": int(r.get("n") or 0),
        }
        row["id"] = _floor()._activity_row_id(row)
        out.append(row)
    return out
