"""the rpc package: tests patch names on it, so every domain module must look them up there.

Tests (and a few callers) do `monkeypatch.setattr(rpc, "_poke", ...)`. A domain
module that called `_poke` through its own namespace would never see the patch.
No database.
"""
from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace

from agent_coord.server.api.mill import rpc

PKG = Path(__file__).resolve().parents[2] / "agent_coord" / "server" / "api" / "mill" / "rpc"

# Names that tests patch on the package (monkeypatch.setattr(rpc, NAME, ...)).
PATCHED = frozenset(
    {
        "LABEL_LIST_MAX_BYTES",
        "_body_editor",
        "_branch_since",
        "_card_hit",
        "_card_sp",
        "_check_roster",
        "_desk_slug",
        "_doing_history",
        "_h_here",
        "_h_send",
        "_h_session",
        "_mail_reader",
        "_mail_thread_pick",
        "_mark_shown",
        "_note_doing",
        "_occupant_type",
        "_poke",
        "_poke_freed_holds",
        "_require_live_project",
        "_require_live_ws",
        "_seat_roster",
        "_todo_roster_name",
        "_with_doing_errors",
        "desk_name",
        "dispatch",
        "dispatch_ws",
        "slug",
    }
)


def _modules() -> dict[str, ast.Module]:
    out: dict[str, ast.Module] = {}
    for p in sorted(PKG.rglob("*.py")):
        rel = p.relative_to(PKG).with_suffix("")
        key = ".".join(rel.parts)
        out[key] = ast.parse(p.read_text(encoding="utf-8"))
    return out


def _local_names(fn: ast.AST) -> set[str]:
    out: set[str] = set()
    for n in ast.walk(fn):
        if isinstance(n, ast.arg):
            out.add(n.arg)
        elif isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
            out.add(n.id)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            out.update((a.asname or a.name).split(".")[0] for a in n.names)
    return out


def test_patched_names_are_read_through_the_package_inside_functions() -> None:
    bad: list[str] = []
    for stem, tree in _modules().items():
        if stem == "__init__" or stem.endswith(".__init__"):
            continue
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            local = _local_names(fn)
            for n in ast.walk(fn):
                if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
                    if n.id in PATCHED and n.id not in local:
                        bad.append(f"{stem}.py:{n.lineno} {fn.name} reads {n.id} bare")
    assert not bad, bad


def test_every_patched_name_is_on_the_package() -> None:
    assert [n for n in sorted(PATCHED) if not hasattr(rpc, n)] == []


def test_every_name_in_all_is_on_the_package_and_functions_live_in_a_domain_module() -> None:
    assert [n for n in rpc.__all__ if not hasattr(rpc, n)] == []
    for name in rpc.__all__:
        obj = getattr(rpc, name)
        mod = getattr(obj, "__module__", "")
        if callable(obj) and mod.startswith("agent_coord.server.api.mill.rpc"):
            assert mod != "agent_coord.server.api.mill.rpc", name


def test_sibling_imports_are_acyclic_and_rosters_is_the_leaf() -> None:
    graph: dict[str, set[str]] = {}
    for stem, tree in _modules().items():
        if "." in stem:
            continue
        graph[stem] = {
            n.module
            for n in ast.walk(tree)
            if isinstance(n, ast.ImportFrom) and n.level == 1 and n.module
        }
    assert graph["rosters"] == set()
    seen: set[str] = set()

    def visit(node: str, trail: tuple[str, ...]) -> None:
        assert node not in trail, trail + (node,)
        if node in seen:
            return
        for nxt in graph.get(node, ()):
            visit(nxt, trail + (node,))
        seen.add(node)

    for stem in graph:
        visit(stem, ())


def test_a_poke_patched_on_the_package_reaches_the_holds_module(monkeypatch) -> None:
    seen: list[tuple] = []
    monkeypatch.setattr(rpc, "_poke", lambda *a, **k: seen.append((a[1:], k)))
    rpc._poke_freed_holds(SimpleNamespace(), [7, 0, 9], owner="desk-a")
    assert seen == [
        (("hold", 7, "drop"), {"owner": "desk-a"}),
        (("hold", 9, "drop"), {"owner": "desk-a"}),
    ]
