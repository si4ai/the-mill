"""HTTP request dispatch, capped body reading, and stdlib Handler bridge."""

from __future__ import annotations

import asyncio
import time
from http.client import HTTPMessage
from io import BytesIO
from pathlib import Path
from typing import Any

from starlette.requests import Request
from starlette.responses import Response

import agent_coord.server.asgi as _asgi


class _FakeServer:
    def __init__(self, host: str, port: int) -> None:
        self.server_address = (host, port)

async def _dispatch(
    request: Request,
    *,
    Handler: Any,
    log_path: Path | None,
    host: str,
    port: int,
) -> Response:
    t0 = time.perf_counter()
    path = request.url.path
    try:
        return await _dispatch_inner(
            request, t0, Handler=Handler, log_path=log_path, host=host, port=port
        )
    except Exception as e:
        from agent_coord.server.middleware import SECURITY_HEADERS, error_id

        eid = error_id(e, f"{request.method} {path} dispatch")
        try:
            from agent_coord.server.push import mill_admin_alert
            from agent_coord.server.middleware import _office

            with _office() as c:
                mill_admin_alert(c._cn, f"asgi {request.method} {path} error_id={eid}: {e}", command="asgi")
        except Exception:
            pass
        from agent_coord.server.mill_json import dumps_mill_bytes

        return Response(
            content=dumps_mill_bytes({"error": "mill API error", "error_id": eid}),
            status_code=500,
            media_type="application/json; charset=utf-8",
            headers={"Cache-Control": "no-store", **dict(SECURITY_HEADERS)},
        )

def _body_refusal(code: int, text: str) -> Response:
    from agent_coord.server.mill_json import dumps_mill_bytes

    return Response(
        content=dumps_mill_bytes({"error": text}),
        status_code=code,
        media_type="application/json; charset=utf-8",
        headers={"Connection": "close"},
    )

async def _read_body_capped(request: Request) -> bytes | Response:
    """The request body, or a 413/400 refusal; never more than BODY_MAX_BYTES (#747).

    A declared Content-Length over the cap is refused before one byte is
    read. Any body, declared or chunked, is read through the stream with a
    running count, so a wrong header cannot get more than the cap past it.
    """
    cap = _asgi.BODY_MAX_BYTES
    too_big = "request body too large: the most is %d bytes (413)" % cap
    declared = request.headers.get("content-length")
    if declared is not None:
        d = declared.strip()
        # ASCII digits only; cap length so int() cannot raise (#783).
        if not d or len(d) > 10 or not d.isascii() or not d.isdigit():
            return _body_refusal(400, "bad Content-Length")
        if int(d) > cap:
            return _body_refusal(413, too_big)
    parts: list[bytes] = []
    got = 0
    async for chunk in request.stream():
        if not chunk:
            continue
        got += len(chunk)
        if got > cap:
            return _body_refusal(413, too_big)
        parts.append(chunk)
    body = b"".join(parts)
    request._body = body  # later readers see the same bytes
    return body

async def _dispatch_inner(
    request: Request,
    t0: float,
    *,
    Handler: Any,
    log_path: Path | None,
    host: str,
    port: int,
) -> Response:
    path = request.url.path
    from ..allow import allowed, door_client, is_mill_command

    peer = request.client.host if request.client else "127.0.0.1"
    fwd = request.headers.get("x-forwarded-for") or ""
    from agent_coord.server.admin.door import mode as door_mode

    if door_mode() == "ip":
        # Forwarded only from a trusted proxy; a forwarded loopback is not
        # this machine (#651).
        ip, via_proxy = door_client(peer, fwd)
        if not allowed(ip, empty_open=False, forwarded=via_proxy):
            return Response(
                content=b"mill-wall: door=ip; add this address to wall-allow.txt\n",
                status_code=403,
                media_type="text/plain; charset=utf-8",
            )
    elif not is_mill_command(path):
        # Same trusted-proxy read as door=ip (#731).
        ip, via_proxy = door_client(peer, fwd)
        if not allowed(ip, forwarded=via_proxy):
            return Response(
                content=b"mill-wall: IP not on wall-allow (human Wall ACL)\n",
                status_code=403,
                media_type="text/plain; charset=utf-8",
            )
    body = await _read_body_capped(request)
    if isinstance(body, Response):
        return body
    if request.url.query:
        path = path + "?" + request.url.query
    handler = Handler.__new__(Handler)
    handler.command = request.method
    handler.path = path
    handler.request_version = "HTTP/1.1"
    handler.requestline = f"{request.method} {path} HTTP/1.1"
    handler.close_connection = True
    handler.rfile = BytesIO(body)
    handler.wfile = BytesIO()
    msg = HTTPMessage()
    for key, val in request.headers.items():
        msg[key] = val
    if "Content-Length" not in msg:
        msg["Content-Length"] = str(len(body))
    handler.headers = msg
    client = request.client
    handler.client_address = (
        client.host if client else "127.0.0.1",
        client.port if client else 0,
    )
    handler.server = _asgi._FakeServer(host, port)
    handler.request = None
    handler.connection = None
    handler.raw_requestline = handler.requestline.encode("latin-1", "replace")
    status = [200]
    resp_headers: list[tuple[str, str]] = []

    def send_response(code: int, message: str | None = None) -> None:
        status[0] = int(code)

    def send_header(key: str, val: str) -> None:
        resp_headers.append((str(key), str(val)))

    def end_headers() -> None:
        return None

    handler.send_response = send_response  # type: ignore[method-assign]  # capture status in ASGI bridge
    handler.send_header = send_header  # type: ignore[method-assign]  # capture headers in ASGI bridge
    handler.end_headers = end_headers  # type: ignore[method-assign]  # no-op terminator in ASGI bridge
    handler.log_request = lambda *a, **k: None  # type: ignore[method-assign]  # suppress stdlib log in ASGI bridge
    method = (request.method or "GET").upper()

    def _run_handler() -> None:
        if method == "POST":
            handler.do_POST()
        else:
            handler.do_GET()

    await asyncio.get_running_loop().run_in_executor(None, _run_handler)
    raw = handler.wfile.getvalue()
    cookies: list[tuple[str, str]] = []
    hdrs: dict[str, str] = {}
    for key, val in resp_headers:
        if key.lower() == "content-length":
            continue
        if key.lower() == "set-cookie":
            cookies.append((key, val))
            continue
        hdrs[key] = val
    media = hdrs.pop("Content-Type", None) or hdrs.pop("content-type", None)
    ms = (time.perf_counter() - t0) * 1000.0
    _asgi._note_ms(ms)
    _asgi.record_access(
        log_path,
        request.method,
        path,
        status[0],
        ms,
        len(raw),
        req_b=len(body),
    )
    hdrs["X-Mill-Duration-Ms"] = f"{ms:.1f}"
    response = Response(
        content=raw,
        status_code=status[0],
        media_type=media,
        headers=hdrs,
    )
    for key, val in cookies:
        response.headers.append(key, val)
    return response
