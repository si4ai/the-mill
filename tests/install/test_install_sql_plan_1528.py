"""Cards 1528 and 1529: `mill install sql --dry-run` lists the steps; --apply on a matching book is a no-op."""
from __future__ import annotations

import ast
import inspect
import textwrap
from types import SimpleNamespace

import pytest

from agent_coord.install import migrate

FIX = "mill install sql --apply"


def _book(table_exists=True):
    cur = SimpleNamespace(
        execute=lambda *a, **k: None,
        fetchone=lambda: (1,) if table_exists else None,
        close=lambda: None,
    )
    return SimpleNamespace(cursor=lambda: cur)


def _called_steps():
    tree = ast.parse(textwrap.dedent(inspect.getsource(migrate._ensure_steps)))
    out = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "extend"
                and isinstance(node.func.value, ast.Name) and node.func.value.id == "applied"
                and node.args and isinstance(node.args[0], ast.Call) and isinstance(node.args[0].func, ast.Name)):
            out.append((node.lineno, node.args[0].func.id))
    return [name for _, name in sorted(out)]


def test_the_plan_is_every_step_ensure_runs_in_order_then_the_stamps():
    plan = migrate.ensure_plan(_book())
    steps = _called_steps()
    assert len(steps) > 30
    assert plan == [n.lstrip("_") for n in steps] + ["stamp_sql", "stamp_routines"]
    for name in steps:
        assert callable(getattr(migrate, name)), name


def test_the_plan_for_an_empty_book_is_the_whole_pack():
    plan = migrate.ensure_plan(_book(table_exists=False))
    assert plan[0].startswith("apply_records") and plan[-2:] == ["stamp_sql", "stamp_routines"]


def _no_ensure(monkeypatch):
    monkeypatch.setattr(migrate, "ensure", lambda cn: (_ for _ in ()).throw(AssertionError("ensure ran")))


def test_dry_run_lists_the_steps_and_changes_nothing(monkeypatch):
    monkeypatch.setattr(migrate, "sql_state", lambda cn: {"ok": False, "book": "old", "pack": "new", "fix": FIX})
    _no_ensure(monkeypatch)
    row = migrate.install_sql(_book(), apply=False, dry_run=True)
    assert row["dry_run"] is True and row["applied"] is False and row["changed"] is False
    assert row["would_run"] == migrate.ensure_plan(_book()) and "apply_roster_070" in row["would_run"]
    # --dry-run wins over --apply: it never mutates.
    assert migrate.install_sql(_book(), apply=True, dry_run=True)["applied"] is False


def test_dry_run_on_a_matching_book_says_nothing_would_run(monkeypatch):
    monkeypatch.setattr(migrate, "sql_state", lambda cn: {"ok": True, "book": "p", "pack": "p", "fix": FIX})
    _no_ensure(monkeypatch)
    row = migrate.install_sql(_book(), apply=False, dry_run=True)
    assert row["would_run"] == [] and "would change nothing" in row["note"]


def test_apply_on_a_matching_book_is_reported_as_the_no_op_it_is(monkeypatch):
    monkeypatch.setattr(migrate, "sql_state", lambda cn: {"ok": True, "book": "p", "pack": "p", "fix": FIX})
    _no_ensure(monkeypatch)
    row = migrate.install_sql("cn", apply=True)
    assert row["applied"] is False and row["changed"] is False and row["steps"] == 0 and row["ok"] is True
    assert "nothing changed" in row["note"]


def test_a_real_apply_reports_changed(monkeypatch):
    states = iter([{"ok": False, "book": "", "pack": "p", "fix": FIX}, {"ok": True, "book": "p", "pack": "p", "fix": FIX}])
    monkeypatch.setattr(migrate, "sql_state", lambda cn: next(states))
    monkeypatch.setattr(migrate, "ensure", lambda cn: {"applied": ["a", "b"]})
    row = migrate.install_sql("cn", apply=True)
    assert row["applied"] is True and row["changed"] is True and row["steps"] == 2 and row["was"] == ""
