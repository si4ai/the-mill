# -*- coding: utf-8 -*-
"""Regression checks for card 1620 Batch 1 package split: client/tw/run_ipc."""
from __future__ import annotations

import ast
from pathlib import Path

from agent_coord.client.tw import run_ipc

ROOT = Path(__file__).resolve().parents[2]
PKG_NAME = "agent_coord.client.tw.run_ipc"
PKG_DIR = ROOT / "agent_coord/client/tw/run_ipc"
BANNED_NAMES = {"utils.py", "helpers.py", "common.py", "manager.py"}


def test_run_ipc_package_exports_and_bounds() -> None:
    assert not PKG_DIR.with_suffix(".py").exists()
    assert PKG_DIR.is_dir()
    files = sorted(PKG_DIR.glob("*.py"))
    assert files
    for p in files:
        assert p.name not in BANNED_NAMES
        assert len(p.read_text(encoding="utf-8").splitlines()) <= 450, p.name
    missing = [n for n in run_ipc.__all__ if not hasattr(run_ipc, n)]
    assert missing == []
    for name in run_ipc.__all__:
        obj = getattr(run_ipc, name)
        mod = getattr(obj, "__module__", "")
        if callable(obj) and mod.startswith(PKG_NAME):
            assert mod != PKG_NAME, f"{PKG_NAME}.{name} defined in __init__.py"


def test_run_ipc_acyclic_sibling_imports() -> None:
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


def test_run_ipc_monkeypatch_reaches_submodules(monkeypatch) -> None:
    monkeypatch.setattr(run_ipc, "lookup_parent", lambda *a, **k: None)
    assert run_ipc.try_forward({"command": "todo"}) is None
