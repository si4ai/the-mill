"""The 0.8.0 schema migration of a main book (migrate_080.sql): its preflight and
refusal, step timing and the ordered steps.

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


MIGRATE_080 = "migrate_080.sql"
# Steps in order. Each checks the book first, so a run after a kill at any point does only what is left.
STEPS_080: tuple[str, ...] = (
    "seat", "watcher", "desk_null", "score_key", "keys_kinds", "columns", "acts", "moves", "doing_id", "drop_cols", "fks",
    "triggers",
)
# Preflight checks that refuse the run, with what they mean. Nothing in the book changes before the refusal.
_REFUSE_080: dict[str, str] = {
    "desk_seat": "seat.desk_id holds a name that is not a desk",
    "desk_member": "member.desk_id holds a name that is not a desk",
    "desk_mail": "mail.desk_id holds a name that is not a desk",
    "desk_mail_to": "mail_to.desk_id holds a name that is not a desk",
    "desk_tree_read": "tree_read.desk_id holds a name that is not a desk",
    "desk_todo": "todo.updated_id, creator_id or assigned_id holds a name that is not a desk",
    "desk_doing": "doing.desk_id holds a name that is not a desk",
    "desk_hold": "hold.desk_id holds a name that is not a desk",
    "desk_score_point": "score_point.desk_id holds a name that is not a desk",
    "desk_human_desk": "human_desk.desk_id holds a name that is not a desk",
    "desk_wake": "wake.desk_id holds a name that is not a desk",
    "desk_watcher": "watcher.desk_id holds a label, tree or res name",
    "kind_member": "member.name_id holds a name that is not a roster",
    "kind_activity": "activity.roster_id holds a name that is not a roster",
    "kind_label": "label.name_id holds a name that is not a label",
    "kind_tree": "tree.name_id holds a name that is not a tree",
    "kind_mail": "mail.roster_id holds a name that is not a roster",
    "kind_tree_read": "tree_read.tree_id holds a name that is not a tree",
    "kind_todo": "todo.roster_id holds a name that is not a roster",
    "kind_doing": "doing.roster_id holds a name that is not a roster",
    "kind_hold": "hold.resource_id holds a name that is not a res",
    "kind_score": "score.roster_id holds a name that is not a roster",
    "kind_human_member": "human_member.name_id holds a name that is not a roster",
    "score_collapse": "two scores of one roster and kpi would both become the office's (desk NULL); retire or rename one",
    "todo_evidence_long": (
        "a card's evidence is longer than 2000 characters (doing.evidence / EVIDENCE_MAX); nothing is cut"
    ),
}


class Migrate080Refused(RuntimeError):
    """The preflight found data no step can fix. The book is unchanged."""

    def __init__(self, refuse: dict[str, int]):
        self.refuse = dict(refuse)
        lines = "; ".join(f"{k}={n} ({_migrate()._REFUSE_080.get(k, k)})" for k, n in sorted(self.refuse.items()))
        super().__init__(
            f"migrate to the 0.8.0 schema refused, nothing was changed: {lines}. "
            f"Fix those rows, then run {_migrate().SQL_FIX} again."
        )


def _perf_on() -> bool:
    """mill-perf lines for this migration. MILL_PERF=0 (or off/false/no) turns them off."""
    import os

    return (os.environ.get("MILL_PERF") or "").strip().lower() not in ("0", "off", "false", "no")


def _lock_status(cur) -> tuple[int, int]:
    cur.execute("SHOW GLOBAL STATUS WHERE Variable_name IN ('Innodb_row_lock_waits', 'Innodb_row_lock_time')")
    got = {str(k): int(v or 0) for k, v in cur.fetchall()}
    return got.get("Innodb_row_lock_waits", 0), got.get("Innodb_row_lock_time", 0)


def _timed_080(cn, op: str, fn, timings: dict | None):
    """Run fn(cur) -> rows. With perf on: one mill-perf line (ms, rows, lock waits, outcome); off: no reads, no line."""
    import time

    on = _migrate()._perf_on()
    cur = cn.cursor()
    try:
        w0 = _migrate()._lock_status(cur) if on else (0, 0)
        t0 = time.perf_counter()
        try:
            rows = fn(cur)
        except Exception as e:
            if on:
                from agent_coord.server.push import perf_log

                perf_log(f"migrate.080.{op}", (time.perf_counter() - t0) * 1000.0, ok=0, err=str(e)[:160])
            raise
        ms = (time.perf_counter() - t0) * 1000.0
        if timings is not None:
            timings[op] = ms
        if on:
            from agent_coord.server.push import perf_log

            w1 = _migrate()._lock_status(cur)
            perf_log(f"migrate.080.{op}", ms, rows=rows, lock_waits=w1[0] - w0[0], lock_ms=w1[1] - w0[1], ok=1)
        return rows
    finally:
        cur.close()


def _helpers_080(cn, *, create: bool) -> None:
    """Create (or drop) the mill_migrate_080_* routines. They never stay in a finished book."""
    stmts = _migrate().split_script((_migrate().sql_dir() / _migrate().MIGRATE_080).read_text(encoding="utf-8-sig"))
    cur = cn.cursor()
    try:
        for stmt in stmts:
            if create or stmt.lstrip().upper().startswith("DROP "):
                cur.execute(stmt)
        cn.commit()
    finally:
        cur.close()


def _preflight_rows(cur) -> list[tuple[str, str, int]]:
    cur.execute("CALL mill_migrate_080_preflight()")
    rows = [(str(c), str(a), int(n)) for c, a, n in cur.fetchall()]
    while cur.nextset():
        if cur.with_rows:
            cur.fetchall()
    return rows


def _report_080(rows: list[tuple[str, str, int]]) -> dict[str, Any]:
    refuse = {c: n for c, a, n in rows if a == "refuse" and n}
    fix = {c: n for c, a, n in rows if a == "fix"}
    schema = {c: n for c, a, n in rows if a == "schema" and n}
    pending = bool(schema) or any(fix.values())
    return {"pending": pending, "refuse": refuse, "fix": fix, "schema": schema}


def _is_main_book(cn) -> bool:
    cur = cn.cursor()
    try:
        return _migrate()._table_exists(cur, "activity") and _migrate()._table_exists(cur, "name")
    finally:
        cur.close()


def preflight_080(cn) -> dict[str, Any]:
    """Read only: what the 0.8.0 migration would change (fix), still has to build (schema) and refuses on
    (refuse). The helper routines are dropped again, so the book is as it was."""
    if not _migrate()._is_main_book(cn):
        return {"pending": False, "refuse": {}, "fix": {}, "schema": {}}
    _migrate()._helpers_080(cn, create=True)
    try:
        holder: dict[str, list] = {}

        def run(cur) -> int:
            holder["rows"] = _migrate()._preflight_rows(cur)
            return len(holder["rows"])

        _migrate()._timed_080(cn, "preflight", run, None)
        return _migrate()._report_080(holder["rows"])
    finally:
        _migrate()._helpers_080(cn, create=False)


def _triggers_080(cur) -> int:
    """The triggers of tables.sql (drop, then create), as a fresh book has them."""
    n = 0
    for stmt in _migrate().split_script(_migrate().schema_path().read_text(encoding="utf-8-sig")):
        low = stmt.lstrip().lower()
        if low.startswith("drop trigger") or low.startswith("create trigger"):
            cur.execute(stmt)
            n += low.startswith("create trigger")
    return n


def _book_is_1163(cn) -> bool:
    """Card 1163 shape: one unique name string, and the kind columns are gone."""
    cur = cn.cursor()
    try:
        return _migrate()._index_exists(cur, "name", "idx_name") and not _migrate()._column_exists(cur, "member", "name_kind")
    finally:
        cur.close()


def apply_080(cn, *, stop_after: str | None = None, timings: dict | None = None) -> list[str]:
    """0.8.0 schema on a main book (migrate_080.sql). Preflight first: refuse (Migrate080Refused) before any
    change; nothing pending is a no-op ([]). stop_after ends the run after that step, as a kill would (tests).
    A book already on the card 1163 shape is left alone: migrate_080.sql is not rewritten, and its preflight
    would otherwise treat the dropped kind columns as work still to do.
    Card 1214 removes score.roster_id. migrate_080.sql would rebuild idx_score_who on that column, so a book
    that already took 1214 is left alone too."""
    if _migrate()._book_is_1163(cn):
        return []
    cur = cn.cursor()
    try:
        if _migrate()._table_exists(cur, "score") and not _migrate()._column_exists(cur, "score", "roster_id"):
            return []
    finally:
        cur.close()
    if stop_after is not None and stop_after not in _migrate().STEPS_080:
        raise ValueError(f"unknown 0.8.0 step: {stop_after}")
    if not _migrate()._is_main_book(cn):
        return []
    _migrate()._helpers_080(cn, create=True)
    holder: dict[str, list] = {}

    def pre(cur) -> int:
        holder["rows"] = _migrate()._preflight_rows(cur)
        return len(holder["rows"])

    try:
        _migrate()._timed_080(cn, "preflight", pre, timings)
        rep = _migrate()._report_080(holder["rows"])
    except Exception:
        _migrate()._helpers_080(cn, create=False)
        raise
    if rep["refuse"]:
        _migrate()._helpers_080(cn, create=False)
        raise _migrate().Migrate080Refused(rep["refuse"])
    if not rep["pending"]:
        _migrate()._helpers_080(cn, create=False)
        return []
    applied: list[str] = []
    for step in _migrate().STEPS_080:
        if step == "triggers":
            _migrate()._helpers_080(cn, create=False)

            def _triggers_1163(cur) -> int:
                # The focus trigger reads seat.focus_label_id. The column is not in migrate_080.sql.
                _migrate()._ensure_focus_label_column(cur)
                return _migrate()._triggers_080(cur)

            n = _migrate()._timed_080(cn, step, _triggers_1163, timings)
            cn.commit()
        else:
            def run(cur, step=step) -> int:
                cur.execute("CALL mill_migrate_080_step(%s)", (step,))
                while cur.nextset():
                    if cur.with_rows:
                        cur.fetchall()
                cur.execute("SELECT @m080_rows")
                return int((cur.fetchone() or (0,))[0] or 0)

            n = _migrate()._timed_080(cn, step, run, timings)
            cn.commit()
        applied.append(f"migrate_080:{step}({n})")
        if step == stop_after:
            break
    return applied
