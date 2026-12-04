"""Card 999: a frame over 1 MiB must not close the sitting socket.

The websockets default max_size is 1 MiB. A bigger frame closed the socket with
1009 and every call in flight ended 'ws rpc: sitting socket closed'.
"""
from __future__ import annotations

import asyncio

import pytest

websockets = pytest.importorskip("websockets")

from agent_coord.client.seat.open import WS_MAX_FRAME_BYTES, connect_websocket
from agent_coord.client.ws import bridge_close_error

BIG = 2 * 1024 * 1024


async def _serve_big(ws):
    await ws.send("x" * BIG)
    try:
        await ws.recv()
    except Exception:
        pass


def test_connect_websocket_reads_a_frame_over_one_mib():
    async def go():
        async with websockets.serve(_serve_big, "127.0.0.1", 0, max_size=None) as srv:
            port = srv.sockets[0].getsockname()[1]
            async with connect_websocket(f"ws://127.0.0.1:{port}") as ws:
                return len(await ws.recv())

    assert asyncio.run(go()) == BIG
    assert WS_MAX_FRAME_BYTES > 1024 * 1024


def test_a_frame_over_the_limit_names_the_size_limit_not_a_dropped_socket():
    async def go():
        async with websockets.serve(_serve_big, "127.0.0.1", 0, max_size=None) as srv:
            port = srv.sockets[0].getsockname()[1]
            async with websockets.connect(f"ws://127.0.0.1:{port}", max_size=1024 * 1024) as ws:
                try:
                    await ws.recv()
                except Exception as e:
                    return e

    exc = asyncio.run(go())
    assert exc is not None
    text = bridge_close_error(exc)
    assert "1009" in text and "--room --page 1" in text
    assert text != "ws rpc: sitting socket closed"


def test_other_closes_keep_the_old_wording():
    assert bridge_close_error(None) == "ws rpc: sitting socket closed"
