"""Lean list paging: ?limit= and ?cursor= for floor lists, /api/activity rows, and lean list text.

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


LIST_TEXT_MAX = 256

LIST_PAGE_DEFAULT = 50

LIST_PAGE_MAX = 500  # mill_mail_list SP LIMIT

def parse_list_page(
    qs: dict[str, list[str]] | None = None,
    *,
    limit: int | None = None,
    cursor: str | None = None,
) -> tuple[int, str | None]:
    """Resolve ?limit= (default 50, max 500) and ?cursor= for lean list pages."""
    lim = limit
    cur = cursor
    if qs is not None:
        raw_lim = (qs.get("limit") or [""])[0]
        if lim is None:
            try:
                lim = int(str(raw_lim).strip()) if str(raw_lim).strip() else _floor().LIST_PAGE_DEFAULT
            except (TypeError, ValueError):
                lim = _floor().LIST_PAGE_DEFAULT
        raw_cur = (qs.get("cursor") or [""])[0]
        if cur is None:
            cur = str(raw_cur).strip() or None
    if lim is None:
        lim = _floor().LIST_PAGE_DEFAULT
    try:
        lim = int(lim)
    except (TypeError, ValueError):
        lim = _floor().LIST_PAGE_DEFAULT
    if lim < 1:
        lim = 1
    if lim > _floor().LIST_PAGE_MAX:
        lim = _floor().LIST_PAGE_MAX
    if cur is not None:
        cur = str(cur).strip() or None
    return lim, cur

def page_by_cursor(
    rows: list[dict],
    limit: int,
    cursor: str | None,
    *,
    key: str = "id",
    get_key=None,
) -> tuple[list[dict], str | None]:
    """Slice rows in display order after cursor; return (page, next|None).
    Cursor is the opaque string of the last row key from the prior page
    (default key=id). Unknown cursor => empty page, next null (client resets).
    Optional get_key(row)->str overrides key lookup (e.g. type:id for events).
    """
    lim = int(limit) if limit else _floor().LIST_PAGE_DEFAULT
    if lim < 1:
        lim = 1
    def _k(row: dict | None) -> str:
        if get_key is not None:
            return str(get_key(row) or "")
        return str((row or {}).get(key) or "")
    start = 0
    if cursor:
        cur = str(cursor).strip()
        found = False
        for i, row in enumerate(rows or []):
            if _k(row) == cur:
                start = i + 1
                found = True
                break
        if not found:
            return [], None
    seq = list(rows or [])
    page = seq[start : start + lim]
    nxt: str | None = None
    if page and (start + lim) < len(seq):
        nxt = _k(page[-1]) or None
    return page, nxt

_FLOOR_PAGE_ORDER = (
    "mail",
    "todos",
    "agents",
    "scores",
    "holds",
    "watchers",
    "events",
)

def _floor_primary_page_part(partset: set[str] | None) -> str | None:
    """Which dense part owns ?cursor= / response next. Trees PARK."""
    if partset is None:
        return "mail"
    for name in _floor()._FLOOR_PAGE_ORDER:
        if name in partset:
            return name
    return None

def _events_cursor_key(row: dict | None) -> str:
    r = row or {}
    typ = str(r.get("type") or r.get("kind") or "")
    return f"{typ}:{r.get('id')}"

def _names_cursor_key(row: dict | None) -> str:
    r = row or {}
    return f"{r.get('kind') or ''}:{r.get('name') or ''}"

def _activity_row_id(row: dict) -> str:
    if row.get("id") not in (None, ""):
        return str(row.get("id"))
    return "|".join(
        str(row.get(k) or "")
        for k in ("updated", "type", "desk_id", "owner", "roster_id")
    )

def apply_floor_list_page(
    out: dict[str, Any],
    *,
    limit: int | None = None,
    cursor: str | None = None,
    partset: set[str] | None = None,
) -> dict[str, Any]:
    """Page dense floor lists (N=50 default). Trees untouched. Sets out['next'].
    desk_unread / office_glance / fp must already reflect the full pre-page sets.
    ?cursor= applies to the primary pageable part only; other dense parts get
    the first page (limit). Prefer parts=<one> for infinite scroll.

    Call AFTER board_view/snapshot (TTL + fixture drops). Paging pre-filter
    can leave next set while events/lists are empty - infinite-scroll footgun.
    """
    page_lim, page_cur = _floor().parse_list_page(limit=limit, cursor=cursor)
    primary = _floor()._floor_primary_page_part(partset)
    def wanted(name: str) -> bool:
        return partset is None or name in partset
    def cur_for(name: str) -> str | None:
        return page_cur if name == primary else None
    next_by: dict[str, str | None] = {}
    if wanted("mail"):
        page, nxt = _floor().page_by_cursor(list(out.get("mailbox") or []), page_lim, cur_for("mail"))
        out["mailbox"] = page
        next_by["mail"] = nxt
    if wanted("todos"):
        needs = list(out.get("needs") or [])
        issues = list(out.get("issues") or [])
        need_ids = {int(c.get("id") or 0) for c in needs}
        stream = needs + issues
        page, nxt = _floor().page_by_cursor(stream, page_lim, cur_for("todos"))
        out["needs"] = [c for c in page if int(c.get("id") or 0) in need_ids]
        out["issues"] = [c for c in page if int(c.get("id") or 0) not in need_ids]
        next_by["todos"] = nxt
    if wanted("agents"):
        agents = list(out.get("agents") or [])
        for a in agents:
            if a.get("id") in (None, ""):
                a["id"] = a.get("owner") or a.get("pid") or ""
        page, nxt = _floor().page_by_cursor(agents, page_lim, cur_for("agents"))
        out["agents"] = page
        next_by["agents"] = nxt
    if wanted("scores"):
        kpis = list(out.get("kpis") or [])
        for row in kpis:
            if row.get("id") in (None, ""):
                row["id"] = "|".join(
                    str(row.get(k) or "") for k in ("owner", "kpi", "roster_id")
                )
        page, nxt = _floor().page_by_cursor(kpis, page_lim, cur_for("scores"))
        out["kpis"] = page
        next_by["scores"] = nxt
    if wanted("holds"):
        locks = list(out.get("locks") or [])
        for row in locks:
            if row.get("id") in (None, ""):
                row["id"] = "|".join(
                    str(row.get(k) or "") for k in ("resource", "owner", "roster_id")
                )
        page, nxt = _floor().page_by_cursor(locks, page_lim, cur_for("holds"))
        out["locks"] = page
        next_by["holds"] = nxt
    if wanted("watchers"):
        page, nxt = _floor().page_by_cursor(
            list(out.get("watchers") or []),
            page_lim,
            cur_for("watchers"),
            get_key=_floor()._events_cursor_key,
        )
        out["watchers"] = page
        next_by["watchers"] = nxt
    if wanted("events"):
        page, nxt = _floor().page_by_cursor(
            list(out.get("events") or []),
            page_lim,
            cur_for("events"),
            get_key=_floor()._events_cursor_key,
        )
        out["events"] = page
        next_by["events"] = nxt
    nxt_out: str | None = None
    if primary and primary in next_by:
        nxt_out = next_by[primary]
    else:
        for name in _floor()._FLOOR_PAGE_ORDER:
            if name in next_by:
                nxt_out = next_by[name]
                if nxt_out is not None:
                    break
    out["next"] = nxt_out
    return out

def lean_text(text: str | None, n: int = LIST_TEXT_MAX) -> tuple[str, bool]:
    """Truncate public text for list/poll. Returns (text, truncated)."""
    s = text if isinstance(text, str) else ("" if text is None else str(text))
    limit = int(n) if n and int(n) > 0 else _floor().LIST_TEXT_MAX
    if len(s) <= limit:
        return s, False
    return s[:limit], True

def page_activity_rows(
    rows: list[dict],
    *,
    limit: int | None = None,
    cursor: str | None = None,
) -> tuple[list[dict], str | None]:
    """Page /api/activity rows; stamp opaque id when missing."""
    page_lim, page_cur = _floor().parse_list_page(limit=limit, cursor=cursor)
    stamped: list[dict] = []
    for r in rows or []:
        row = dict(r)
        row["id"] = _floor()._activity_row_id(row)
        stamped.append(row)
    return _floor().page_by_cursor(stamped, page_lim, page_cur)
