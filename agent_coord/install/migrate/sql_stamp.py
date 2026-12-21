"""The pack's SQL stamp (#614) and routines stamp (#818): the SQL digest, the routines
fingerprint, reading the book's SQL state, and `mill install sql` with its plan
(cards 1528, 1529).

Split out of agent_coord/install/migrate.py with no behavior change.
"""
from __future__ import annotations

import functools
import hashlib
import re
from pathlib import Path
from typing import Any

_OWNER_DICT: dict | None = None


class _OwnerView:
    """Attribute access to the migrate package's namespace dict."""

    __slots__ = ("_ns",)

    def __init__(self, ns: dict) -> None:
        object.__setattr__(self, "_ns", ns)

    def __getattr__(self, name: str):
        try:
            return self._ns[name]
        except KeyError:
            raise AttributeError(name) from None


def _migrate():
    """The migrate package these names belong to, looked up per call.

    Every name that lived at the top of the former migrate.py is read through
    it, so a test or caller that patches or replaces
    agent_coord.install.migrate.<name> is seen here exactly as when the code
    lived in migrate.py.
    """
    ns = _OWNER_DICT
    if ns is None:
        import sys

        ns = sys.modules["agent_coord.install.migrate"].__dict__
    return _OwnerView(ns)


SQL_FIX = "mill install sql --apply"
_STAMP_FN = "MILL_SQL_STAMP"


@functools.lru_cache(maxsize=1)
def sql_digest() -> str:
    """sha256 of this pack's SQL: every apply_order file but wipe.sql, then this
    module (its ensure steps). Line endings do not count (#614)."""
    h = hashlib.sha256()
    parts = [p for p in _migrate().sql_apply_order() if p.name != "wipe.sql"] + _migrate()._package_files()
    for path in parts:
        h.update(path.name.encode("utf-8") + b"\0")
        h.update(path.read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return h.hexdigest()


def _stamp_sql(cn, digest: str) -> None:
    """Record in the book which pack's SQL it holds: a function, no table (#614)."""
    if not re.fullmatch(r"[0-9a-f]{64}", digest or ""):
        raise ValueError("sql stamp is 64 hex")
    cur = cn.cursor()
    try:
        cur.execute(f"DROP FUNCTION IF EXISTS {_migrate()._STAMP_FN}")
        cur.execute(
            f"CREATE FUNCTION {_migrate()._STAMP_FN}() RETURNS CHAR(64) CHARSET ascii"
            f" DETERMINISTIC NO SQL RETURN '{digest}'"
        )
        cn.commit()
    finally:
        cur.close()


_ROUTINES_FN = "MILL_ROUTINES_STAMP"
_ROUTINE_RE = re.compile(r"^\s*CREATE\s+(?:DEFINER\s*=\s*\S+\s+)?(PROCEDURE|FUNCTION)\s+`?([A-Za-z0-9_]+)`?", re.I)


@functools.lru_cache(maxsize=1)
def shipped_routines() -> frozenset[tuple[str, str]]:
    """(PROCEDURE|FUNCTION, lower name) for every routine the fn_/sp_ files create."""
    out: set[tuple[str, str]] = set()
    for path in _migrate().sql_apply_order():
        if not (path.stem.startswith("fn_") or path.stem.startswith("sp_")):
            continue
        for stmt in _migrate().split_script(path.read_text(encoding="utf-8-sig")):
            m = _migrate()._ROUTINE_RE.match(stmt)
            if m:
                out.add((m.group(1).upper(), m.group(2).lower()))
    return frozenset(out)


def _routine_rows(cur) -> list[tuple[str, str, str]]:
    cur.execute(
        "SELECT ROUTINE_TYPE, ROUTINE_NAME, SHA2(IFNULL(ROUTINE_DEFINITION, ''), 256)"
        " FROM information_schema.ROUTINES WHERE ROUTINE_SCHEMA = DATABASE()"
        " AND ROUTINE_NAME NOT IN (%s, %s) AND ROUTINE_NAME NOT LIKE 'mill\\_migrate\\_%%'",
        (_migrate()._STAMP_FN, _migrate()._ROUTINES_FN),
    )
    rows = []
    for r in cur.fetchall():
        rows.append(tuple(x.decode("utf-8") if isinstance(x, (bytes, bytearray)) else str(x) for x in r))
    return sorted(rows, key=lambda r: (r[0], r[1].lower()))


def routines_fingerprint(cn) -> str:
    """sha256 over (type, name, body hash) of every routine in the book but the stamps (#818)."""
    cur = cn.cursor()
    try:
        rows = _migrate()._routine_rows(cur)
    finally:
        cur.close()
    h = hashlib.sha256()
    for t, n, d in rows:
        h.update(f"{t}:{n.lower()}:{d}\n".encode("ascii"))
    return h.hexdigest()


def _stamp_routines(cn) -> None:
    """Record the routines' fingerprint after a run that finished (#818)."""
    digest = _migrate().routines_fingerprint(cn)
    cur = cn.cursor()
    try:
        cur.execute(f"DROP FUNCTION IF EXISTS {_migrate()._ROUTINES_FN}")
        cur.execute(
            f"CREATE FUNCTION {_migrate()._ROUTINES_FN}() RETURNS CHAR(64) CHARSET ascii"
            f" DETERMINISTIC NO SQL RETURN '{digest}'"
        )
        cn.commit()
    finally:
        cur.close()


def _read_stamp(cur, fn: str) -> str:
    try:
        cur.execute(f"SELECT {fn}()")
        row = cur.fetchone()
        return str((row or [""])[0] or "")
    except Exception as e:
        # 1305: no such function, a book from before the stamp. 1449: its definer
        # is not a user here (a dump restored on another server). Either way the
        # routines are not known to be this pack's: unstamped, so ensure reloads them.
        if getattr(e, "errno", None) not in (1305, 1449):
            raise
        return ""


def sql_state(cn) -> dict[str, Any]:
    """Does the book hold this pack's SQL? Read only. ok, pack and book (12 hex each), fix.

    #818: also the routines. Every routine the pack ships must be there, and
    the routines must be the ones the last finished ensure left (their
    fingerprint equals the stamp it wrote). A run killed mid-reload, or a
    routine changed or dropped by hand, is not ok."""
    pack = _migrate().sql_digest()
    cur = cn.cursor()
    try:
        book = _migrate()._read_stamp(cur, _migrate()._STAMP_FN)
        stamped = _migrate()._read_stamp(cur, _migrate()._ROUTINES_FN)
        rows = _migrate()._routine_rows(cur)
    finally:
        cur.close()
    have = {(t.upper(), n.lower()) for t, n, _ in rows}
    missing = sorted(n for _, n in _migrate().shipped_routines() - have)
    h = hashlib.sha256()
    for t, n, d in rows:
        h.update(f"{t}:{n.lower()}:{d}\n".encode("ascii"))
    routines_ok = not missing and bool(stamped) and stamped == h.hexdigest()
    out = {"ok": book == pack and routines_ok, "pack": pack[:12], "book": book[:12], "fix": _migrate().SQL_FIX}
    if not routines_ok:
        out["routines"] = "missing " + ",".join(missing[:5]) if missing else "changed since the last ensure"
    return out


_PLAN_STEP = re.compile(r"applied\.extend\(\s*([A-Za-z_][A-Za-z0-9_]*)\(")


def ensure_plan(cn) -> list[str]:
    """Card 1528: the steps `ensure` runs on this book, in order, without running any.

    Read from the source of _ensure_steps, so the list cannot drift from what runs. A step that finds nothing to
    do changes nothing. The two stamps come last.
    """
    import inspect

    cur = cn.cursor()
    try:
        fresh = not _migrate()._table_exists(cur, "activity")
    finally:
        cur.close()
    if fresh:
        return ["apply_records (every file of the pack's SQL, on an empty book)", "stamp_sql", "stamp_routines"]
    names = _migrate()._PLAN_STEP.findall(inspect.getsource(_migrate()._ensure_steps))
    return [n.lstrip("_") for n in names] + ["stamp_sql", "stamp_routines"]


def install_sql(cn, *, apply: bool, dry_run: bool = False) -> dict[str, Any]:
    """mill install sql: without apply, report; with apply, ensure then verify (#614).
    mill update only reports (#616); applying stays this deliberate step.

    dry_run (card 1528) lists the steps apply would run and changes nothing. A book that already holds this
    pack's SQL needs none: apply then changes nothing and says so (card 1529)."""
    before = _migrate().sql_state(cn)
    if dry_run:
        plan = [] if before["ok"] else _migrate().ensure_plan(cn)
        return {**before, "applied": False, "dry_run": True, "changed": False, "would_run": plan,
                "note": ("the book already holds this pack's SQL; apply would change nothing" if before["ok"]
                         else "mill install sql --apply would run these steps, in order")}
    if not apply:
        return {**before, "applied": False}
    if before["ok"]:
        return {**before, "applied": False, "changed": False, "steps": 0,
                "note": "the book already holds this pack's SQL; nothing changed"}
    res = _migrate().ensure(cn)
    after = _migrate().sql_state(cn)
    return {**after, "applied": True, "changed": True, "was": before["book"],
            "steps": len(res.get("applied") or [])}
