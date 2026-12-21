"""Part fingerprints for the floor: parse ?fp=, mill_floor_fp per part, and name state.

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


_FP_PARTS = frozenset({"mail", "trees", "todos", "agents", "scores", "holds", "events"})

def parse_floor_fps(qs: dict[str, list[str]] | None) -> dict[str, str]:
    """Parse ?fp=mail:hex,trees:hex and/or fp_<part>=hex into a part->fp map."""
    out: dict[str, str] = {}
    if not qs:
        return out
    def _ok(hexv: str) -> bool:
        h = (hexv or "").strip().lower()
        return len(h) == 16 and all(c in "0123456789abcdef" for c in h)
    raw = ""
    for v in qs.get("fp") or []:
        if v:
            raw = str(v)
            break
    for piece in raw.split(","):
        piece = piece.strip()
        if not piece or ":" not in piece:
            continue
        part, hexv = piece.split(":", 1)
        part = part.strip().lower()
        hexv = hexv.strip().lower()
        if part in _floor()._FP_PARTS and _ok(hexv):
            out[part] = hexv
    for key, vals in qs.items():
        if not key.startswith("fp_") or key == "fp_":
            continue
        part = key[3:].strip().lower()
        hexv = ((vals or [""])[0] or "").strip().lower()
        if part in _floor()._FP_PARTS and _ok(hexv):
            out[part] = hexv
    return out

def _part_fp(cn, kind: str, ident: str, part: str) -> str:
    from ..db import call
    rows = call(cn, "mill_floor_fp", [kind, ident, part])
    if not rows:
        return ""
    return str(rows[0].get("fp") or "")

def _projects_part_fp(cn, projects: list[str], part: str) -> str:
    """Fingerprint one part across one or more project names (MySQL mill_fp owns hash).

    Card 1255: rows carry deleted_names, so a retire, trash or restore of any name
    moves every part's fingerprint (_name_state), and a client holding the old one re-reads.
    """
    from ..db import scalar
    slugs = [p for p in projects if p]
    if not slugs:
        fps = [_floor()._part_fp(cn, "project", "", part)]
    else:
        fps = [_floor()._part_fp(cn, "project", s, part) for s in slugs]
    if not any(fps):
        return ""
    return str(scalar(cn, "SELECT mill_fp(%s)", (":".join(fps + [_floor()._name_state(cn)]),)) or "")

def _name_state(cn) -> str:
    """How many names are retired or trashed and when the latest was: one small read of name."""
    cur = cn.cursor()
    try:
        cur.execute("SELECT COUNT(deleted), MAX(deleted), COUNT(trashed), MAX(trashed) FROM name")
        row = cur.fetchone() or ()
    finally:
        cur.close()
    return "|".join(str(v) for v in row)
