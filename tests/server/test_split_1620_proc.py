# -*- coding: utf-8 -*-
"""Regression checks for card 1620 Batch 1 package split: client/tw/proc."""
from __future__ import annotations

import ast
from pathlib import Path

from agent_coord.client.tw import proc

ROOT = Path(__file__).resolve().parents[2]
PKG_NAME = "agent_coord.client.tw.proc"
PKG_DIR = ROOT / "agent_coord/client/tw/proc"
BANNED_NAMES = {"utils.py", "helpers.py", "common.py", "manager.py"}


def test_proc_package_exports_and_bounds() -> None:
    assert not PKG_DIR.with_suffix(".py").exists()
    assert PKG_DIR.is_dir()
    files = sorted(PKG_DIR.glob("*.py"))
    assert files
    for p in files:
        assert p.name not in BANNED_NAMES
        assert len(p.read_text(encoding="utf-8").splitlines()) <= 450, p.name
    assert hasattr(proc, "shutil")
    assert hasattr(proc, "open_session")
    missing = [n for n in proc.__all__ if not hasattr(proc, n)]
    assert missing == []
    for name in proc.__all__:
        obj = getattr(proc, name)
        mod = getattr(obj, "__module__", "")
        if callable(obj) and mod.startswith(PKG_NAME):
            assert mod != PKG_NAME, f"{PKG_NAME}.{name} defined in __init__.py"


def test_proc_acyclic_sibling_imports() -> None:
    graph: dict[str, set[str]] = {}
    for p in sorted(PKG_DIR.glob("*.py")):
        if p.stem == "__init__":
            continue
        tree = ast.parse(p.read_text(encoding="utf-8"))
        graph[p.stem] = {
            n.module
            for n in ast.walk(tree)
            if isinstance(n, ast.ImportFrom) and n.level == 1 and n.module
        }
    seen: set[str] = set()

    def visit(node: str, trail: tuple[str, ...]) -> None:
        assert node not in trail, f"{PKG_NAME} import cycle: {trail + (node,)}"
        if node in seen:
            return
        for nxt in graph.get(node, ()):
            visit(nxt, trail + (node,))
        seen.add(node)

    for stem in graph:
        visit(stem, ())


def test_proc_monkeypatch_reaches_submodules(monkeypatch) -> None:
    calls: list[int] = []
    monkeypatch.setattr(proc, "_alive", lambda pid: calls.append(pid) or False)
    assert proc._still_tw(999999) is False
    assert calls == [999999]
