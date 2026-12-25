"""ASGI Starlette application factory."""

from __future__ import annotations

from pathlib import Path

from agent_coord.lib.observe import parse_roots
from agent_coord.server.middleware import make_handler

import agent_coord.server.asgi as _asgi
from .http_dispatch import _dispatch
from .lifespan import lifespan
from .ws_endpoint import ws_endpoint


def make_asgi_app(
    roots: dict[str, Path] | None = None,
    *,
    api_only: bool = False,
    host: str = "127.0.0.1",
    port: int = 8765,
):
    """ASGI app: FastAPI catch-all that drives middleware.make_handler."""
    from starlette.applications import Starlette
    from starlette.middleware.gzip import GZipMiddleware
    from starlette.requests import Request
    from starlette.responses import Response
    from starlette.routing import Route, WebSocketRoute

    Handler = make_handler(roots or parse_roots(), api_only=api_only)
    log_path = _asgi._access_log_path()
    _http = ["GET", "POST", "HEAD", "PUT", "PATCH", "DELETE", "OPTIONS"]

    async def http_endpoint(request: Request) -> Response:
        return await _dispatch(
            request,
            Handler=Handler,
            log_path=log_path,
            host=host,
            port=port,
        )

    app = Starlette(
        routes=[
            WebSocketRoute("/ws/{desk}", ws_endpoint),
            Route("/", http_endpoint, methods=_http),
            Route("/{path:path}", http_endpoint, methods=_http),
        ],
        lifespan=lifespan,
    )
    app.add_middleware(GZipMiddleware, minimum_size=1000)
    return app
