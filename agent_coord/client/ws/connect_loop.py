"""The mill connect /ws URL, the recv thread loop (run_ws_loop) that opens /ws,
sits through _sit_session and reconnects on drop, and start_ws_thread, which
starts the recv and hint drain threads.

Split out of agent_coord/client/ws.py with no behavior change.
"""
from __future__ import annotations

import asyncio
import json
import os
import socket
import sys
import threading
import time
import uuid
from collections.abc import Collection
from pathlib import Path
from typing import Any

from agent_coord.client.fsreplace import replace_file
from agent_coord.helpers.ident import desk as slug_desk


_OWNER_DICT: dict | None = None


class _OwnerView:
    """Attribute access to one ws module's namespace dict."""

    __slots__ = ("_ns",)

    def __init__(self, ns: dict) -> None:
        object.__setattr__(self, "_ns", ns)

    def __getattr__(self, name: str):
        try:
            return self._ns[name]
        except KeyError:
            raise AttributeError(name) from None


def _ws():
    """The ws module these names belong to, looked up per call.

    Every name that lived at the top of the former ws.py is read through it,
    so a test or caller that patches or replaces agent_coord.client.ws.<name>
    is seen here exactly as when the code lived in ws.py. The namespace dict
    is used, so a copy of the package __init__ loaded from __file__ under
    another module name (not in sys.modules) still resolves to its own state.
    """
    ns = _OWNER_DICT
    if ns is None:
        import sys

        ns = sys.modules["agent_coord.client.ws"].__dict__
    return _OwnerView(ns)


def refuse_url(url: str, refuse: bool) -> str:
    """mill connect -r asks the office not to take a held seat (#332)."""
    return url + "?refuse=1" if refuse else url


def mill_ws_url(desk: str) -> str:
    from agent_coord.config import settings
    from agent_coord.client.http import mill_url

    who = _ws().slug_desk(desk)
    base = (mill_url() or "").rstrip("/")
    if base.startswith("https://"):
        return "wss://" + base[len("https://") :] + "/ws/" + who
    if base.startswith("http://"):
        return "ws://" + base[len("http://") :] + "/ws/" + who
    s = settings()
    bind = str(s.get("dashboard_bind") or "127.0.0.1")
    port = int(s.get("dashboard_port") or 8765)
    return f"ws://{bind}:{port}/ws/{who}"


def run_ws_loop(
    desk: str,
    token: str,
    stop: threading.Event,
    buf: HintBuf | None = None,
    outcome: dict | None = None,
    refuse: bool = False,
) -> None:
    """Recv thread: sit /ws, serve localhost RPC bridge, enqueue HINTs. Reconnect on drop."""
    try:
        import websockets
    except ImportError:
        # Every desk command and tw ride this socket; a connect without it is no
        # connect. Fail loudly and nonzero, and leave the reason for sibling commands.
        from agent_coord.client.session_errors import CONNECT_NO_WEBSOCKETS

        print(_ws()._json_line({"ok": False, "error": CONNECT_NO_WEBSOCKETS, "desk": desk}), flush=True)
        try:
            _ws().write_connect_fail(desk, CONNECT_NO_WEBSOCKETS)
        except (OSError, ValueError):
            pass
        if outcome is not None:
            outcome["exit"] = 1
            outcome["error"] = CONNECT_NO_WEBSOCKETS
        stop.set()
        return
    import asyncio

    url = _ws().refuse_url(_ws().mill_ws_url(desk), refuse)
    hdrs = {}
    if token:
        hdrs["Authorization"] = "Bearer " + token

    async def _once() -> None:
        ssl_ctx = None
        if url.startswith("wss://"):
            try:
                from agent_coord.client.http import mill_ssl_context

                ssl_ctx = mill_ssl_context()
            except Exception as e:
                print(_ws()._json_line({"backchannel": "ssl", "error": type(e).__name__}), flush=True)
                raise

        def _connect() -> _ws().Any:
            from agent_coord.client.seat.open import connect_websocket

            return connect_websocket(url, headers=hdrs, ssl_context=ssl_ctx)

        extras: list[_ws().Any] = []

        async def _reopen() -> _ws().Any:
            ctx = _connect()
            sock = await ctx.__aenter__()
            extras.append(ctx)
            who_re = _ws().slug_desk(desk)
            again = url.split("?")[0]
            print(_ws()._json_line({"backchannel": "ws", "url": again, "desk": who_re}), flush=True)
            _ws()._bc_log(f"ws recv sit desk={who_re} url={again}")
            return sock

        conn = _connect()
        async with conn as ws:
            who = _ws().slug_desk(desk)
            sit_url = url.split("?")[0]
            # connect -r: the office sends the sync only once the seat is ours, so
            # read it before publishing a bridge; a refusal (4409) raises here and
            # never touches the holder's bridge file on this computer (#332).
            # Card 1506: the backchannel line says the seat is held, so a refused connect
            # must not print it (a busy seat looked like a live one to a retry loop).
            first = await ws.recv() if refuse else None
            print(_ws()._json_line({"backchannel": "ws", "url": sit_url, "desk": who}), flush=True)
            _ws()._bc_log(f"ws recv sit desk={who} url={sit_url}")
            try:
                await _ws()._sit_session(
                    ws, who, stop, buf, reconnect=_reopen, outcome=outcome, first_frame=first
                )
            finally:
                for ctx in extras:
                    try:
                        await ctx.__aexit__(None, None, None)
                    except Exception:
                        pass

    _ws().write_connect_starting(desk, pid=_ws().os.getpid(), parent_pid=_ws()._shell_ppid())
    attempt = 0
    first_open = True
    settle = list(_ws().BUSY_SETTLE_S) if refuse else []
    try:
        while not stop.is_set():
            try:
                asyncio.run(_once())
            except Exception as e:
                code = _ws().close_code_of(e)
                if first_open and code == _ws().WS_IN_USE_CLOSE and settle:
                    # Card 834: the holder may be a per-call connect the office has
                    # not dropped yet. Look again before calling the seat busy.
                    stop.wait(settle.pop(0))
                    continue
                if first_open:
                    _ws().clear_connect_starting(desk, pid=_ws().os.getpid())
                first_open = False
                if stop.is_set():
                    return
                if _ws().reconnect_stopped(code, outcome):
                    if code in _ws()._CLOSE_ERROR:
                        line = _ws().close_line(code, e, _ws().slug_desk(desk))
                        print(_ws().json.dumps(line), flush=True)
                        if line.get("busy"):
                            _ws().write_connect_busy(desk, line["next"])
                    stop.set()
                    return
                print(_ws().open_retry_notice(_ws().ws_host(url), e), flush=True)
                _ws()._bc_log(
                    f"ws recv leave desk={_ws().slug_desk(desk)} reconnect err={type(e).__name__}"
                )
                _ws().perf_log("ws.reconnect", 0.0, desk=_ws().slug_desk(desk), err=type(e).__name__)
                delay = _ws().reconnect_delay_s(attempt)
                attempt += 1
                stop.wait(delay)
            else:
                first_open = False
                if _ws().reconnect_stopped(None, outcome):
                    stop.set()
                    return
                attempt = 0
    finally:
        _ws().clear_connect_starting(desk, pid=_ws().os.getpid())


def start_ws_thread(
    desk: str,
    token: str,
    stop: threading.Event,
    outcome: dict | None = None,
    refuse: bool = False,
) -> threading.Thread:
    buf = _ws().HintBuf(desk)
    who = _ws().slug_desk(desk)
    drain = _ws().threading.Thread(
        target=_ws().drain_loop,
        args=(buf, stop, outcome),
        name=f"mill-hint-drain-{who}",
        daemon=True,
    )
    drain.start()
    t = _ws().threading.Thread(
        target=_ws().run_ws_loop,
        args=(desk, token, stop, buf, outcome, refuse),
        name=f"mill-ws-{who}",
        daemon=True,
    )
    t.start()
    return t
