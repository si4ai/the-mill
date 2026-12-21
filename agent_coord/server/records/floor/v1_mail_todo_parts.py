"""/api/v1 isolates for rooms, mailbox, mail trees, todo trees and todos.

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


def v1_rooms(
    cn,
    project: str | None = None,
    projects: list[str] | None = None,
    *,
    desk: str | None = None,
    scope: str | None = None,
    wall: WallScope = SCOPE_ALL,
) -> dict[str, Any]:
    """Rooms isolate. Stamp trust. Every room at every trust level (#672, S-3).

    ?desk= and ?scope=membership are still accepted (older Wall glass sends them
    under limited trust) but no longer filter: nothing is private between desks
    in an office, and the Wall shows humans every room.

    Card 1193: ?desks= keeps rooms a selected desk wrote in or was sent a letter in;
    ?window= keeps rooms whose newest letter is inside the window.
    """
    _mail_ps, want = _floor()._v1_project_scope(project, projects)
    out = _floor()._v1_envelope(["rooms"])
    trees = _floor().build_rooms(cn, want)
    if wall.active and trees:
        facts = _floor().rec_tree.room_scope_facts(cn, [str(t.get("name") or "") for t in trees])
        trees = [
            t for t in trees
            if wall.desk_hit(sorted((facts.get(str(t.get("name") or "")) or {}).get("desks") or ()))
            and wall.in_window((facts.get(str(t.get("name") or "")) or {}).get("last_at"))
        ]
    out["trees"] = trees
    if desk:
        out["desk"] = desk
    return out

def v1_mailbox(
    cn,
    project: str | None = None,
    projects: list[str] | None = None,
    client_fps: dict[str, str] | None = None,
    *,
    limit: int | None = None,
    cursor: str | None = None,
    scope: WallScope = SCOPE_ALL,
) -> dict[str, Any]:
    """Mailbox isolate. ?fp=mail:hex empty-on-match (body skip; fp echoed).
    Lean list page: ?limit= (default 50) + ?cursor=; response next cursor or null.
    Pages in Python after mill_mail_list (SP LIMIT 500). desk_unread from full set.
    Card 1193: ?desks= is the sender or a recipient; ?window= cuts on created.
    A scoped read skips the fp empty-on-match (a window moves with the clock).
    """
    mail_ps, want = _floor()._v1_project_scope(project, projects)
    out = _floor()._v1_envelope(["mail"])
    page_lim, page_cur = _floor().parse_list_page(limit=limit, cursor=cursor)
    client_fps = {str(k).lower(): str(v).lower() for k, v in (client_fps or {}).items() if k and v}
    mail_fp = _floor()._projects_part_fp(cn, mail_ps, "mail") if mail_ps else ""
    if mail_fp:
        out["fp"] = {"mail": mail_fp}
    if mail_fp and not scope.active and client_fps.get("mail") == mail_fp:
        out["mailbox"] = []
        out["desk_unread"] = {}
        out["next"] = None
        return out
    mailbox, desk_unread = _floor().build_mailbox(cn, mail_ps, want)
    if scope.active:
        mailbox = [
            m for m in mailbox
            if scope.desk_hit(m.get("from"), m.get("to") or []) and scope.in_window(m.get("created"))
        ]
        desk_unread = _floor()._desk_unread(mailbox)
    page, nxt = _floor().page_by_cursor(mailbox, page_lim, page_cur)
    out["mailbox"] = page
    out["desk_unread"] = desk_unread
    out["next"] = nxt
    return out

def v1_tree_mail(
    cn,
    project: str | None = None,
    projects: list[str] | None = None,
    *,
    limit: int | None = None,
    cursor: str | None = None,
    depth: int | None = None,
    parent_id: str | None = None,
    window: str | None = None,
    scope: WallScope = SCOPE_ALL,
) -> dict[str, Any]:
    """Mail trees progressive + optional ?window=1d|7d|30d (1w = 7d; omit=All).

    Card 1193: ?desks= keeps forests with a node by a selected desk.
    """
    _mail_ps, want = _floor()._v1_project_scope(project, projects)
    out = _floor()._v1_envelope(["trees"])
    aff = _floor()._v1_aff_ids(cn, want)
    page_lim, page_cur = _floor().parse_list_page(limit=limit, cursor=cursor)
    depth_cap = _floor().parse_tree_depth(depth=depth)
    pid = _floor().parse_tree_parent_id(parent_id=parent_id)
    since = _floor().parse_tree_window(window=window)
    full = _floor().build_trees_typed(cn, want, "mail", aff)
    if since is not None:
        last = _floor().rec_tree.forest_last_activity(cn, aff)
        full = _floor().filter_trees_by_window(full, since, last)
    full = _floor().filter_trees_by_desks(full, scope)
    trees, nxt = _floor().page_trees_progressive(
        full, page_lim, page_cur, depth=depth_cap, parent_id=pid
    )
    out["trees"] = trees
    out["next"] = nxt
    return out

def v1_tree_todo(
    cn,
    project: str | None = None,
    projects: list[str] | None = None,
    *,
    limit: int | None = None,
    cursor: str | None = None,
    depth: int | None = None,
    parent_id: str | None = None,
    window: str | None = None,
    scope: WallScope = SCOPE_ALL,
) -> dict[str, Any]:
    """Todo trees progressive + optional ?window=1d|7d|30d (1w = 7d; omit=All).

    Card 1193: ?desks= keeps forests with a node by a selected desk.
    """
    _mail_ps, want = _floor()._v1_project_scope(project, projects)
    out = _floor()._v1_envelope(["trees"])
    aff = _floor()._v1_aff_ids(cn, want)
    page_lim, page_cur = _floor().parse_list_page(limit=limit, cursor=cursor)
    depth_cap = _floor().parse_tree_depth(depth=depth)
    pid = _floor().parse_tree_parent_id(parent_id=parent_id)
    since = _floor().parse_tree_window(window=window)
    full = _floor().build_trees_typed(cn, want, "todo", aff)
    if since is not None:
        last = _floor().rec_tree.forest_last_activity(cn, aff)
        full = _floor().filter_trees_by_window(full, since, last)
    full = _floor().filter_trees_by_desks(full, scope)
    trees, nxt = _floor().page_trees_progressive(
        full, page_lim, page_cur, depth=depth_cap, parent_id=pid
    )
    out["trees"] = trees
    out["next"] = nxt
    return out

def v1_todos(
    cn,
    project: str | None = None,
    projects: list[str] | None = None,
    client_fps: dict[str, str] | None = None,
    *,
    limit: int | None = None,
    cursor: str | None = None,
    scope: WallScope = SCOPE_ALL,
) -> dict[str, Any]:
    """Todos isolate. ?fp=todos:hex empty-on-match (body skip; fp echoed).
    Card 1193: ?desks= is the volunteer or asker; ?window= cuts on card updated,
    so a card done inside the window stays listed.
    Lean list page: ?limit= (default 50) + ?cursor=; response next cursor or null.
    Stream order: needs then issues; page split back into those keys.
    """
    mail_ps, want = _floor()._v1_project_scope(project, projects)
    out = _floor()._v1_envelope(["todos"])
    page_lim, page_cur = _floor().parse_list_page(limit=limit, cursor=cursor)
    client_fps = {str(k).lower(): str(v).lower() for k, v in (client_fps or {}).items() if k and v}
    todos_fp = _floor()._projects_part_fp(cn, mail_ps, "todos") if mail_ps else ""
    if todos_fp:
        out["fp"] = {"todos": todos_fp}
    if todos_fp and not scope.active and client_fps.get("todos") == todos_fp:
        out["needs"] = []
        out["issues"] = []
        out["next"] = None
        return out
    needs, issues = _floor().build_todos(cn, mail_ps, want, scope=scope)
    need_ids = {int(c.get("id") or 0) for c in needs}
    stream = list(needs) + list(issues)
    page, nxt = _floor().page_by_cursor(stream, page_lim, page_cur)
    out["needs"] = [c for c in page if int(c.get("id") or 0) in need_ids]
    out["issues"] = [c for c in page if int(c.get("id") or 0) not in need_ids]
    out["next"] = nxt
    return out
