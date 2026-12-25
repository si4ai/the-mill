"""Card 1620 Batch 2: agent_coord.client.tw.link package split regressions."""
from __future__ import annotations

import ast
from pathlib import Path

from agent_coord.client.tw import link as tw_link

ROOT = Path(__file__).resolve().parents[2]
PKG_NAME = "agent_coord.client.tw.link"
PKG_DIR = ROOT / "agent_coord" / "client" / "tw" / "link"
BANNED_STEMS = {"utils", "helpers", "common", "manager"}


def test_tw_link_package_layout_and_exports() -> None:
    assert not PKG_DIR.with_suffix(".py").exists()
    assert (PKG_DIR / "__init__.py").is_file()
    for p in sorted(PKG_DIR.glob("*.py")):
        assert p.stem not in BANNED_STEMS, f"banned module name: {p.name}"
        line_count = len(p.read_text(encoding="utf-8").splitlines())
        assert line_count <= 450, f"{p.name} has {line_count} lines (> 450)"
    assert hasattr(tw_link, "add_route")
    for name in tw_link.__all__:
        assert hasattr(tw_link, name), f"{PKG_NAME} missing {name}"
        obj = getattr(tw_link, name)
        mod = getattr(obj, "__module__", "")
        if callable(obj) and mod.startswith(PKG_NAME):
            assert mod != PKG_NAME, f"{PKG_NAME}.{name} defined in __init__.py"


def test_tw_link_acyclic_sibling_imports() -> None:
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


def test_tw_link_monkeypatch_reaches_submodules(monkeypatch) -> None:
    calls: list[tuple] = []
    monkeypatch.setattr(tw_link, "add_route", lambda *a, **kw: calls.append((a, kw)))
    inst = tw_link.Link("builder")
    out = inst._register({"key": "tw:1", "argv": ["tw", "run", "--card", "1"]})
    assert out["ok"] is True
    assert len(calls) == 1
