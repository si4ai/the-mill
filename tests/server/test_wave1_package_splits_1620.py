"""Card 1620 Wave 1 package splits: backward-compatible re-exports and late binding.

Verifies that the four split packages (rpc/mail, rpc/cards, client/http,
records/doing) expose every name in __all__ from their domain submodules,
keep sibling imports acyclic, and honor monkeypatches on the package namespace.
No database.
"""
from __future__ import annotations

import ast
from pathlib import Path

from agent_coord.client import http as client_http
from agent_coord.server.api.mill.rpc import cards as rpc_cards
from agent_coord.server.api.mill.rpc import mail as rpc_mail
from agent_coord.server.records import doing as rec_doing

ROOT = Path(__file__).resolve().parents[2]

PACKAGES = [
    ("agent_coord.server.api.mill.rpc.mail", rpc_mail, ROOT / "agent_coord/server/api/mill/rpc/mail"),
    ("agent_coord.server.api.mill.rpc.cards", rpc_cards, ROOT / "agent_coord/server/api/mill/rpc/cards"),
    ("agent_coord.client.http", client_http, ROOT / "agent_coord/client/http"),
    ("agent_coord.server.records.doing", rec_doing, ROOT / "agent_coord/server/records/doing"),
]


def test_wave1_packages_reexport_all_from_domain_submodules() -> None:
    for pkg_name, pkg, pkg_dir in PACKAGES:
        assert (pkg_dir / "__init__.py").is_file()
        assert not pkg_dir.with_suffix(".py").exists()
        missing = [n for n in pkg.__all__ if not hasattr(pkg, n)]
        assert missing == [], f"{pkg_name} missing: {missing}"
        for name in pkg.__all__:
            obj = getattr(pkg, name)
            mod = getattr(obj, "__module__", "")
            if callable(obj) and mod.startswith(pkg_name):
                assert mod != pkg_name, f"{pkg_name}.{name} defined in __init__.py"


def test_wave1_packages_have_acyclic_sibling_imports() -> None:
    for pkg_name, _pkg, pkg_dir in PACKAGES:
        graph: dict[str, set[str]] = {}
        for p in sorted(pkg_dir.glob("*.py")):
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
            assert node not in trail, f"{pkg_name} import cycle: {trail + (node,)}"
            if node in seen:
                return
            for nxt in graph.get(node, ()):
                visit(nxt, trail + (node,))
            seen.add(node)

        for stem in graph:
            visit(stem, ())


def test_client_http_monkeypatch_reaches_submodules(monkeypatch) -> None:
    calls: list[dict] = []
    monkeypatch.setattr(client_http, "mill_http_call", lambda body: calls.append(body) or {"cards": []})
    args = type("A", (), {"all_rosters": False, "roster": "", "mine": False, "find": ""})()
    out = client_http._todo_call(args, {"command": "todo"})
    assert out == {"cards": []}
    assert len(calls) == 1


def test_records_doing_monkeypatch_reaches_submodules(monkeypatch) -> None:
    monkeypatch.setattr(rec_doing, "TASK_CAP", 3)
    monkeypatch.setattr(rec_doing, "STALE_AFTER_S", 7200)
    msg = rec_doing.cap_msg([("w1", 120)])
    assert "3" in msg
