"""F24 doc row; the WS and HTTP command paths park the score instead of writing it."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_regression_row_f24_documented():
    doc = (ROOT / "docs" / "protocol" / "commands.md").read_text(encoding="utf-8")
    assert "Regression row F24 (reply-first)" in doc


def test_command_paths_enqueue_the_score():
    asgi_files = sorted((ROOT / "agent_coord" / "server" / "asgi").glob("*.py"))
    assert asgi_files
    sources = {"agent_coord/server/asgi/": "\n".join(p.read_text(encoding="utf-8") for p in asgi_files)}
    # The stdlib Handler lives in the agent_coord/server/middleware/ package.
    mw = sorted((ROOT / "agent_coord" / "server" / "middleware").glob("*.py"))
    assert mw
    sources["agent_coord/server/middleware/"] = "\n".join(p.read_text(encoding="utf-8") for p in mw)
    for rel, src in sources.items():
        assert "enqueue_command(" in src, rel
        assert "import note_command" not in src, rel


def test_call_uses_one_statement():
    src = (ROOT / "agent_coord" / "server" / "records" / "db.py").read_text(encoding="utf-8")
    body = src[src.index("def call(") : src.index("\ndef ", src.index("def call(") + 10)]
    assert "_run_proc(" in body and "callproc" not in body
