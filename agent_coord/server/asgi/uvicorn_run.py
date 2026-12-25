"""Uvicorn startup, TLS config, and shutdown helpers."""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from typing import Any

from agent_coord.lib.observe import parse_roots

import agent_coord.server.asgi as _asgi


_server: Any = None

def log_startup() -> None:
    """One mill-perf line when the wall process comes up (#220), with the driver (F34)."""
    try:
        from agent_coord.install.packver import package_version
        from agent_coord.server.push import perf_log
        from agent_coord.server.records.driver import cached, warn_once

        info = warn_once(cached())
        from agent_coord.server.records.db import book_sql_state

        sql = book_sql_state()
        perf_log(
            "startup",
            0.0,
            version=package_version(),
            db_driver=info.get("path"),
            connector=info.get("version") or None,
            sql="ok" if sql.get("ok") else "stale",
        )
        if not sql.get("ok"):
            # #614: say it where the operator looks; /health is 503 until it is fixed.
            _asgi._log.error(
                "book SQL is not this pack's (book %s, pack %s); run: %s",
                sql.get("book") or "none",
                sql.get("pack") or "unknown",
                sql.get("fix"),
            )
    except Exception:
        pass

def uvicorn_config(app, host: str, port: int, *, certs: dict | None = None):
    """The mill-wall uvicorn.Config.

    proxy_headers is hard-set off (#791): uvicorn keeps the raw TCP peer in
    scope["client"] and never reads X-Forwarded-For, so FORWARDED_ALLOW_IPS or
    --forwarded-allow-ips cannot widen proxy trust. The header is read only by
    allow.door_client, from the proxies in AGENT_COORD_TRUSTED_PROXIES
    (default this host's loopback, the installed nginx edge).
    """
    import uvicorn

    kw = dict(
        app=app,
        host=host,
        port=port,
        log_level="info",
        access_log=False,
        use_colors=False,
        log_config=None,
        proxy_headers=False,
        forwarded_allow_ips="",
    )
    if certs:
        kw["ssl_certfile"] = certs["cert"]
        kw["ssl_keyfile"] = certs["key"]
    return uvicorn.Config(**kw)

def run_uvicorn(
    host: str,
    port: int,
    roots: dict[str, Path] | None = None,
    *,
    api_only: bool = False,
    dogfood: bool = False,
) -> None:
    """Block as mill-wall (replaces ThreadingHTTPServer.serve_forever)."""
    global _server
    import uvicorn

    from agent_coord.helpers.ident import this_host
    from ..netbind import assert_mill_api_bind

    roots = roots or parse_roots()
    from ..netbind import cert_paths

    certs = cert_paths()
    tls = bool(certs.get("cert_exists"))
    assert_mill_api_bind(host, api_only=api_only)
    if not api_only and not tls:
        h = (host or "").strip()
        if h in ("0.0.0.0", "::", "*") or (
            h and h not in ("127.0.0.1", "localhost", "::1") and not h.startswith("127.")
        ):
            raise SystemExit(
                "HTTPS-only: refusing cleartext wall on non-loopback. "
                "Need ~/.mill/ssl/wall.crt + wall.key (mill --http service) or nginx TLS."
            )
    if dogfood:
        print(
            "dogfood foreground wall - office wall is `mill install wall --apply`. "
            "This process is not a mill session.",
            flush=True,
        )
    scheme = "https" if tls else "http"
    print(
        f"factory board on {scheme}://{host}:{port}/  node={this_host()}  roots={list(roots)}  asgi=uvicorn",
        flush=True,
    )
    print(f"mill-wall access log {_asgi._access_log_path()}", flush=True)
    from agent_coord.server.win_wall_svc import _no_console_stdio

    _no_console_stdio()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    app = _asgi.make_asgi_app(roots, api_only=api_only, host=host, port=port)
    if sys.platform == "win32":
        import asyncio

        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    config = _asgi.uvicorn_config(app, host, port, certs=certs if tls else None)
    server = uvicorn.Server(config)
    # Windows SERVICE: signals only work on the process main thread
    # https://github.com/encode/uvicorn/issues/526
    server.install_signal_handlers = lambda: None
    _server = server
    _asgi.log_startup()
    try:
        server.run()
    except KeyboardInterrupt:
        print("\nboard stopped")
    finally:
        _server = None

def shutdown_uvicorn() -> None:
    if _server is not None:
        _server.should_exit = True
