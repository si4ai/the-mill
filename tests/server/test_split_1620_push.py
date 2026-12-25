"""Card 1620 Batch 2: agent_coord.server.push package split regressions."""
from __future__ import annotations

import ast
from pathlib import Path

from agent_coord.server import push

ROOT = Path(__file__).resolve().parents[2]
PKG_NAME = "agent_coord.server.push"
PKG_DIR = ROOT / "agent_coord" / "server" / "push"
BANNED_STEMS = {"utils", "helpers", "common", "manager"}


def test_push_package_layout_and_exports() -> None:
    assert not PKG_DIR.with_suffix(".py").exists()
    assert (PKG_DIR / "__init__.py").is_file()
    for p in sorted(PKG_DIR.glob("*.py")):
        assert p.stem not in BANNED_STEMS, f"banned module name: {p.name}"
        line_count = len(p.read_text(encoding="utf-8").splitlines())
        assert line_count <= 450, f"{p.name} has {line_count} lines (> 450)"
    assert hasattr(push, "redact_secrets")
    for name in push.__all__:
        assert hasattr(push, name), f"{PKG_NAME} missing {name}"
        obj = getattr(push, name)
        mod = getattr(obj, "__module__", "")
        if callable(obj) and mod.startswith(PKG_NAME):
            assert mod != PKG_NAME, f"{PKG_NAME}.{name} defined in __init__.py"


def test_push_acyclic_sibling_imports() -> None:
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


def test_push_monkeypatch_reaches_submodules(monkeypatch) -> None:
    monkeypatch.setattr(push, "_desk_room_keys", lambda _desk: ["custom-room"])
    monkeypatch.setattr(push.HUB, "rooms", {"custom-room": {object()}})
    assert push.desk_sitting("builder") is True
