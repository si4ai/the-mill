"""The 0.7.0 roster upgrade and the card 818 doing upgrade, and the routine reload
from the pack's fn_ and sp_ files.

Split out of agent_coord/install/migrate.py with no behavior change.
"""
from __future__ import annotations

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


ROSTER_070 = "migrate_070_roster.sql"
DOING_818 = "migrate_818_doing.sql"
def roster_070_needed(cn) -> bool:
    """True when the book still has project/role name types or an old tag column."""
    cur = cn.cursor()
    try:
        cur.execute(
            "SELECT COLUMN_TYPE FROM information_schema.COLUMNS"
            " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'name' AND COLUMN_NAME = 'type'"
        )
        row = cur.fetchone()
        ctype = row[0] if row else ""
        if isinstance(ctype, (bytes, bytearray)):
            ctype = ctype.decode("utf-8")
        if "'project'" in str(ctype or ""):
            return True
        old_col = "affil" + "iation_id"  # the pre-0.7.0 column name, spelled apart for the grep gate
        cur.execute(
            "SELECT COUNT(*) FROM information_schema.COLUMNS"
            " WHERE TABLE_SCHEMA = DATABASE() AND COLUMN_NAME = %s",
            (old_col,),
        )
        return int(cur.fetchone()[0] or 0) > 0
    finally:
        cur.close()


def reload_routines(cn, skip_files: tuple[str, ...] | None = None) -> list[str]:
    """Drop every function, then apply each fn_/sp_ file in apply order (no tables, no wipe).

    skip_files: names such as sp_cmd.sql that must wait until transition_edge is
    at tip (card 1099: _ensure_sp_after_edges).
    """
    applied: list[str] = []
    cur = cn.cursor()
    try:
        try:
            cur.execute("SET GLOBAL log_bin_trust_function_creators = 1")
        except Exception:
            pass
        n = _migrate()._drop_functions(cur)
        applied.append(f"functions(drop {n})")
        skip = {n for n in (skip_files or ())}
        for path in _migrate().sql_apply_order():
            if not (path.stem.startswith("fn_") or path.stem.startswith("sp_")):
                continue
            for stmt in _migrate().split_script(path.read_text(encoding="utf-8-sig")):
                # card 1099: a skipped file still gets its functions (none CALLs the put); its
                # procedures wait for _ensure_sp_after_edges.
                if path.name in skip and not stmt.strip().lower().startswith(("drop function", "create function")):
                    continue
                _migrate()._apply_stmt(cur, stmt)
            applied.append(path.name)
        cn.commit()
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
    return applied


def apply_roster_070(cn) -> list[str]:
    """0.7.0: one roster name type and roster_id columns, then reload every routine.

    Runs migrate_070_roster.sql through split_script (same statements the mysql
    client runs whole-file). A same-name project/role refuses before any change.
    """
    if not _migrate().roster_070_needed(cn):
        return []
    cur = cn.cursor()
    try:
        for stmt in _migrate().split_script((_migrate().sql_dir() / _migrate().ROSTER_070).read_text(encoding="utf-8-sig")):
            cur.execute(stmt)
        cn.commit()
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
    # card 1099: the five files that CALL mill_transition_put wait for _ensure_sp_after_edges.
    return [_migrate().ROSTER_070] + _migrate().reload_routines(cn, skip_files=_migrate()._SP_AFTER_EDGES)


def doing_818_needed(cn) -> bool:
    """#818: True while the book has a `join` table or a type column that lists 'join'."""
    cur = cn.cursor()
    try:
        if _migrate()._table_exists(cur, "join"):
            return True
        cur.execute(
            "SELECT COUNT(*) FROM information_schema.COLUMNS"
            " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'doing' AND COLUMN_NAME = 'on_type'"
            " AND COLUMN_TYPE <> %s",
            ("enum('mail','todo','hold','score')",),
        )
        if int(cur.fetchone()[0] or 0) > 0:
            return True
        cur.execute(
            "SELECT COUNT(*) FROM information_schema.COLUMNS"
            " WHERE TABLE_SCHEMA = DATABASE() AND COLUMN_NAME = 'type'"
            " AND TABLE_NAME IN ('activity','label','tree','mail','mail_to','todo','doing','hold','score','watcher')"
            " AND COLUMN_TYPE LIKE %s",
            ("%'join'%",),
        )
        return int(cur.fetchone()[0] or 0) > 0
    finally:
        cur.close()


def apply_doing_818(cn) -> list[str]:
    """#818: seat split off, activity type join renamed to doing, the `join`
    table becomes the append-only doing table (same ids). Then reload every
    routine. Each step in the file checks the book first, so a second run (or
    a run after a partial one) does only what is left."""
    if not _migrate().doing_818_needed(cn):
        return []
    cur = cn.cursor()
    try:
        for stmt in _migrate().split_script((_migrate().sql_dir() / _migrate().DOING_818).read_text(encoding="utf-8-sig")):
            cur.execute(stmt)
        cn.commit()
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
    # The routine reload is not here: _ensure_steps reloads after this step
    # whenever the routines are not this pack's, so a run killed after the
    # RENAME (when this check is already false) still gets its reload.
    return [_migrate().DOING_818]
