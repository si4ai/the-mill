"""The pack's SQL files and how they are applied: sql/ paths and apply order, splitting a
script into statements, applying every file on a fresh book, and the statement and
existence checks (table, column, index, foreign key) the ensure steps share.

Split out of agent_coord/install/migrate.py with no behavior change.
"""
from __future__ import annotations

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


_IDENT = re.compile(r"^[A-Za-z0-9_]{1,64}$")

_ALTER_TABLE = re.compile(
    r"^ALTER\s+TABLE\s+(`?[A-Za-z0-9_]+`?)\s+(.+)$",
    re.IGNORECASE | re.DOTALL,
)
_ADD_COLUMN = re.compile(
    r"ADD\s+COLUMN\s+(`?[A-Za-z0-9_]+`?)\s+(.+?)(?=,\s*ADD\s+|\s*$)",
    re.IGNORECASE | re.DOTALL,
)
_ADD_KEY = re.compile(
    r"ADD\s+(?:CONSTRAINT\s+`?[A-Za-z0-9_]+`?\s+)?"
    r"(?:UNIQUE\s+)?(?:KEY|INDEX)\s+(`?[A-Za-z0-9_]+`?)\s*\(([^)]+)\)",
    re.IGNORECASE,
)


def _split_sql(blob: str) -> list[str]:
    cleaned: list[str] = []
    for line in blob.splitlines():
        s = line.strip()
        if s.startswith("--"):
            continue
        if "--" in line:
            line = line[: line.index("--")]
        cleaned.append(line)
    out: list[str] = []
    for stmt in "\n".join(cleaned).split(";"):
        stmt = stmt.strip()
        if stmt:
            out.append(stmt)
    return out


def schema_path() -> Path:
    """0.4 book is sql/tables.sql (v1 schema.sql is gone)."""
    return _migrate().sql_dir() / "tables.sql"


def sql_dir() -> Path:
    return Path(__file__).resolve().parent.parent.parent / "server" / "sql"


def sql_apply_order() -> list[Path]:
    """Files in sql/apply_order.txt. Missing names skipped."""
    root = _migrate().sql_dir()
    order = root / "apply_order.txt"
    names: list[str] = []
    if order.is_file():
        for line in order.read_text(encoding="utf-8-sig").splitlines():
            s = line.strip()
            if s and not s.startswith("#"):
                names.append(s)
    else:
        names = sorted(p.name for p in root.glob("*.sql"))
    out: list[Path] = []
    for name in names:
        p = root / name
        if p.is_file():
            out.append(p)
    return out


def split_script(blob: str) -> list[str]:
    """Split SQL; honor DELIMITER (client-only, not sent to the server)."""
    delim = ";"
    buf: list[str] = []
    stmts: list[str] = []
    for raw in blob.splitlines():
        line = raw
        stripped = line.strip()
        if stripped.upper().startswith("DELIMITER "):
            chunk = "".join(buf).strip()
            if chunk:
                stmts.append(chunk if not chunk.endswith(delim) else chunk[: -len(delim)].strip())
            buf = []
            delim = stripped.split(None, 1)[1].strip() or ";"
            continue
        if stripped.startswith("--"):
            continue
        buf.append(line)
        buf.append("\n")
        joined = "".join(buf)
        if delim and joined.rstrip().endswith(delim):
            stmt = joined.rstrip()[: -len(delim)].strip()
            if stmt:
                stmts.append(stmt)
            buf = []
    tail = "".join(buf).strip()
    if tail:
        stmts.append(tail)
    return stmts


def apply_records(cn, *, wipe: bool = False) -> dict[str, Any]:
    """Apply agent_coord/server/sql/. wipe=True runs wipe.sql first (drops v1 mill-loop tables)."""
    cur = cn.cursor()
    applied: list[str] = []
    try:
        try:
            cur.execute("SET GLOBAL log_bin_trust_function_creators = 1")
        except Exception:
            pass
        dropped_functions = False
        for path in _migrate().sql_apply_order():
            if path.name == "wipe.sql" and not wipe:
                continue
            # MySQL stores the CREATE spelling. Drop every function, then the
            # fn_ files create them again (ALL CAPS). The clock is absent until
            # fn_now.sql runs.
            if not wipe and not dropped_functions and path.stem.startswith("fn_"):
                n = _migrate()._drop_functions(cur)
                applied.append(f"functions(drop {n})")
                dropped_functions = True
            blob = path.read_text(encoding="utf-8-sig")
            for stmt in _migrate().split_script(blob):
                _migrate()._apply_stmt(cur, stmt)
            applied.append(path.name)
        cn.commit()
        return {"applied": applied}
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()


def _drop_functions(cur) -> int:
    cur.execute(
        "SELECT ROUTINE_NAME FROM information_schema.ROUTINES "
        "WHERE ROUTINE_SCHEMA = DATABASE() AND ROUTINE_TYPE = 'FUNCTION'"
    )
    names = [row[0] for row in cur.fetchall() if row and row[0]]
    for name in names:
        cur.execute(f"DROP FUNCTION IF EXISTS `{_migrate()._ident(str(name))}`")
    return len(names)


def _ident(name: str) -> str:
    name = name.strip().strip("`")
    if not _migrate()._IDENT.match(name):
        raise ValueError(f"bad SQL identifier: {name!r}")
    return name


def _table_exists(cur, table: str) -> bool:
    cur.execute(
        "SELECT 1 FROM information_schema.TABLES "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME=%s LIMIT 1",
        (table,),
    )
    return cur.fetchone() is not None


def _column_exists(cur, table: str, col: str) -> bool:
    cur.execute(
        "SELECT 1 FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME=%s AND COLUMN_NAME=%s "
        "LIMIT 1",
        (table, col),
    )
    return cur.fetchone() is not None


def _index_exists(cur, table: str, name: str) -> bool:
    cur.execute(
        "SELECT 1 FROM information_schema.STATISTICS "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME=%s AND INDEX_NAME=%s "
        "LIMIT 1",
        (table, name),
    )
    return cur.fetchone() is not None


def _apply_stmt(cur, stmt: str) -> None:
    """Execute one SQL statement; skip ADD COLUMN / ADD KEY that already exist.

    MySQL DDL often auto-commits, so a multi-statement apply can leave columns
    applied while agent_schema_meta.version stays behind - re-run must not 1060.
    """
    def _run(sql: str) -> None:
        cur.execute(sql)
        # PREPARE/EXECUTE of SELECT 1 and similar leave a result set; drain it.
        while True:
            if getattr(cur, "with_rows", False):
                cur.fetchall()
            if not hasattr(cur, "nextset") or not cur.nextset():
                break

    m = _migrate()._ALTER_TABLE.match(stmt.strip())
    if not m:
        _run(stmt)
        return
    table = _migrate()._ident(m.group(1))
    clause_blob = m.group(2).strip()
    if not re.match(r"^ADD\s+", clause_blob, re.IGNORECASE):
        cur.execute(stmt)
        return

    cols = list(_migrate()._ADD_COLUMN.finditer(clause_blob))
    keys = list(_migrate()._ADD_KEY.finditer(clause_blob))
    if not cols and not keys:
        _run(stmt)
        return

    new_clauses: list[str] = []
    for am in cols:
        col = _migrate()._ident(am.group(1))
        if _migrate()._column_exists(cur, table, col):
            continue
        spec = am.group(2).strip().rstrip(",").strip()
        new_clauses.append(f"ADD COLUMN `{col}` {spec}")
    for km in keys:
        name = _migrate()._ident(km.group(1))
        if _migrate()._index_exists(cur, table, name):
            continue
        col_list = km.group(2).strip()
        new_clauses.append(f"ADD KEY `{name}` ({col_list})")

    if not new_clauses:
        return
    cur.execute(f"ALTER TABLE `{table}` " + ", ".join(new_clauses))
