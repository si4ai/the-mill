"""Progressive tree paging: ?depth=, ?parent_id= and ?window= for tree-mail and tree-todo.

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


TREE_DEPTH_DEFAULT = 1

def parse_tree_depth(
    qs: dict[str, list[str]] | None = None,
    *,
    depth: int | None = None,
) -> int:
    """Resolve ?depth= for progressive trees (default 1). Invalid -> 1. Min 0."""
    val = depth
    if qs is not None and val is None:
        raw = (qs.get("depth") or [""])[0]
        if str(raw).strip():
            try:
                val = int(str(raw).strip())
            except (TypeError, ValueError):
                val = _floor().TREE_DEPTH_DEFAULT
        else:
            val = _floor().TREE_DEPTH_DEFAULT
    if val is None:
        val = _floor().TREE_DEPTH_DEFAULT
    try:
        val = int(val)
    except (TypeError, ValueError):
        val = _floor().TREE_DEPTH_DEFAULT
    if val < 0:
        val = 0
    return val

def parse_tree_parent_id(
    qs: dict[str, list[str]] | None = None,
    *,
    parent_id: str | None = None,
) -> str | None:
    """Resolve ?parent_id= as opaque type:id (e.g. mail:101). Empty -> None."""
    val = parent_id
    if qs is not None and val is None:
        raw = (qs.get("parent_id") or [""])[0]
        val = str(raw).strip() or None
    if val is None:
        return None
    s = str(val).strip()
    return s or None

TREE_WINDOW_DURATIONS = {
    "1d": _floor().timedelta(days=1),
    "1w": _floor().timedelta(days=7),
    "7d": _floor().timedelta(days=7),  # card 1193: the shared Wall window name for 1w
    "30d": _floor().timedelta(days=30),
}

def parse_tree_window(
    qs: dict[str, list[str]] | None = None,
    *,
    window: str | None = None,
    now: datetime | None = None,
) -> datetime | None:
    """Resolve ?window=1d|1w|30d for tree-mail/todo. Omit/empty = All (None).

    Invalid non-empty value raises ValueError (middleware maps to HTTP 400).
    Returns cutoff datetime (keep forests with last_activity >= cutoff).
    """
    val = window
    if qs is not None and val is None:
        raw = (qs.get("window") or [""])[0]
        val = str(raw).strip() if raw is not None else ""
    if val is None:
        return None
    key = str(val).strip().lower()
    if not key:
        return None
    if key not in _floor().TREE_WINDOW_DURATIONS:
        raise ValueError(
            "invalid window; use window=1d|7d|30d (1w = 7d) or omit for All"
        )
    n = now if now is not None else _floor().datetime.now()
    return n - _floor().TREE_WINDOW_DURATIONS[key]

def filter_trees_by_window(
    trees: list[dict],
    since: datetime | None,
    last_by_name: dict[str, object] | None,
) -> list[dict]:
    """Keep forests whose last TREE activity is >= since. since=None => All."""
    if since is None:
        return list(trees or [])
    last = last_by_name or {}
    out: list[dict] = []
    for tree in trees or []:
        name = str(tree.get("name") or "")
        act = last.get(name)
        if act is None:
            continue
        if act >= since:
            out.append(tree)
    return out

def filter_trees_by_desks(trees: list[dict], scope: WallScope) -> list[dict]:
    """Card 1193: keep forests with a node whose desk (who) is a selected desk."""
    if scope.desks is None:
        return list(trees or [])
    return [t for t in trees or [] if any(scope.desk_hit(n.get("who")) for n in t.get("nodes") or [])]

def _parse_parent_type_id(parent_id: str | None) -> tuple[str, int] | None:
    if not parent_id:
        return None
    s = str(parent_id).strip()
    if ":" not in s:
        return None
    typ, _, rest = s.partition(":")
    typ = typ.strip().lower()
    rest = rest.strip()
    if not typ or not rest:
        return None
    try:
        return typ, int(rest)
    except (TypeError, ValueError):
        return None

def _tree_stream_cursor_key(row: dict | None) -> str:
    """Opaque forest|type:id|lft for progressive tree paging."""
    r = row or {}
    forest = str(r.get("_forest") or "")
    typ = str(r.get("type") or "")
    return f"{forest}|{typ}:{r.get('id')}|{r.get('lft')}"

def _ensure_node_has_children(node: dict) -> dict:
    n = dict(node)
    if "has_children" not in n:
        lft = int(n.get("lft") or 0)
        rgt = int(n.get("rgt") or 0)
        n["has_children"] = rgt > lft + 1
    return n

def _flatten_trees_stream(
    trees: list[dict],
    *,
    depth: int,
    parent_id: str | None,
) -> list[dict]:
    """Forest-order nest-set stream: depth-capped roots, or direct children of parent_id."""
    stream: list[dict] = []
    if parent_id is not None:
        parsed = _floor()._parse_parent_type_id(parent_id)
        if parsed is None:
            return []
        ptyp, pid = parsed
        for tree in trees or []:
            fname = str(tree.get("name") or "")
            hidden = bool(tree.get("hidden"))
            nodes = list(tree.get("nodes") or [])
            parent = None
            for n in nodes:
                if str(n.get("type") or "") == ptyp and int(n.get("id") or 0) == pid:
                    parent = n
                    break
            if parent is None:
                continue
            plft = int(parent.get("lft") or 0)
            prgt = int(parent.get("rgt") or 0)
            pdepth = int(parent.get("depth") or 0)
            for n in nodes:
                nlft = int(n.get("lft") or 0)
                nrgt = int(n.get("rgt") or 0)
                ndepth = int(n.get("depth") or 0)
                if not (plft < nlft and nrgt < prgt):
                    continue
                if ndepth != pdepth + 1:
                    continue
                item = _floor()._ensure_node_has_children(n)
                item["_forest"] = fname
                item["_hidden"] = hidden
                stream.append(item)
        return stream

    cap = int(depth) if depth is not None else _floor().TREE_DEPTH_DEFAULT
    for tree in trees or []:
        fname = str(tree.get("name") or "")
        hidden = bool(tree.get("hidden"))
        for n in tree.get("nodes") or []:
            if int(n.get("depth") or 0) <= cap:
                item = _floor()._ensure_node_has_children(n)
                item["_forest"] = fname
                item["_hidden"] = hidden
                stream.append(item)
    return stream

def _repack_trees_page(page: list[dict]) -> list[dict]:
    """Rebuild trees[] forest shape from flat progressive page rows."""
    groups: dict[str, list[dict]] = {}
    order: list[str] = []
    hidden: dict[str, bool] = {}
    for row in page or []:
        fname = str(row.get("_forest") or "")
        if fname not in groups:
            groups[fname] = []
            order.append(fname)
            hidden[fname] = bool(row.get("_hidden"))
        node = {k: v for k, v in row.items() if not str(k).startswith("_")}
        groups[fname].append(node)
    return [
        {"name": name, "hidden": hidden.get(name, False), "nodes": groups[name]}
        for name in order
    ]

def page_trees_progressive(
    trees: list[dict],
    limit: int,
    cursor: str | None,
    *,
    depth: int | None = None,
    parent_id: str | None = None,
) -> tuple[list[dict], str | None]:
    """Page nest-set stream; return (trees subset, next|None)."""
    cap = _floor().TREE_DEPTH_DEFAULT if depth is None else int(depth)
    stream = _floor()._flatten_trees_stream(trees or [], depth=cap, parent_id=parent_id)
    page, nxt = _floor().page_by_cursor(
        stream, limit, cursor, get_key=_floor()._tree_stream_cursor_key
    )
    return _floor()._repack_trees_page(page), nxt
