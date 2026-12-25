"""Office app for the live tw reconcile tests (card 1636)."""
from pathlib import Path

from agent_coord.lib.observe import parse_roots
from agent_coord.server.asgi import make_asgi_app

app = make_asgi_app(parse_roots(cwd=Path(__file__).resolve().parents[2]), api_only=True)
