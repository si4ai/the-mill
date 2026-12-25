# -*- coding: utf-8 -*-
"""FastAPI/uvicorn mill-wall. Same Handler as middleware.

Wall /api and mill-command HTTP contracts stay. Request log (status + duration_ms)
plus nginx combined access/error logs at the TLS edge.
"""

from __future__ import annotations

from agent_coord.server.middleware import BODY_MAX_BYTES, make_handler

from .access_log import (
    _log,
    _samples,
    _SAMPLE_CAP,
    _n,
    _ms_max,
    latency_snapshot,
    _note_ms,
    _access_log_path,
    _line,
    record_access,
)
from .desk_touch import (
    hold_envelope_ok,
    ws_auth_close,
    _note_connect,
    touch_sitting_desks,
    _presence,
    _ack_rows,
)
from .ws_rpc import (
    WS_RPC_INFLIGHT,
    WS_RPC_OVER_CAP,
    _is_rpc_text,
    _over_cap,
    _serve_desk_socket,
    _ws_handle_client_text,
)
from .http_dispatch import (
    _FakeServer,
    _dispatch,
    _body_refusal,
    _read_body_capped,
    _dispatch_inner,
)
from .ws_endpoint import ws_endpoint
from .lifespan import lifespan
from .app import make_asgi_app
from .uvicorn_run import (
    _server,
    log_startup,
    uvicorn_config,
    run_uvicorn,
    shutdown_uvicorn,
)

__all__ = [
    "BODY_MAX_BYTES",
    "make_handler",
    "_log",
    "_samples",
    "_SAMPLE_CAP",
    "_n",
    "_ms_max",
    "latency_snapshot",
    "_note_ms",
    "_access_log_path",
    "_line",
    "record_access",
    "hold_envelope_ok",
    "ws_auth_close",
    "_note_connect",
    "touch_sitting_desks",
    "_presence",
    "_ack_rows",
    "WS_RPC_INFLIGHT",
    "WS_RPC_OVER_CAP",
    "_is_rpc_text",
    "_over_cap",
    "_serve_desk_socket",
    "_ws_handle_client_text",
    "_FakeServer",
    "_dispatch",
    "_body_refusal",
    "_read_body_capped",
    "_dispatch_inner",
    "ws_endpoint",
    "lifespan",
    "make_asgi_app",
    "_server",
    "log_startup",
    "uvicorn_config",
    "run_uvicorn",
    "shutdown_uvicorn",
]
