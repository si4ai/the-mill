# -*- coding: utf-8 -*-
"""Card 1448: the office runs one desk socket's RPC frames concurrently (at most
WS_RPC_INFLIGHT), answers over the cap at once, and keeps a desk's child sessions
on the socket for `mill connected` and GET /api/v1/doing."""
from __future__ import annotations

import asyncio
import json

from agent_coord.server import asgi, desk_sessions


class FakeSocket:
    def __init__(self, frames: list[str]) -> None:
        self.frames = list(frames)
        self.sent: list[dict] = []
        self.done = asyncio.Event()

    async def receive_text(self) -> str:
        if self.frames:
            return self.frames.pop(0)
        await self.done.wait()
        raise RuntimeError("closed")

    async def send_text(self, text: str) -> None:
        self.sent.append(json.loads(text))


def _rpc(i: int) -> str:
    return json.dumps({"id": "r%d" % i, "verb": "inbox", "args": {}})


def test_slow_calls_on_one_socket_overlap(monkeypatch):
    n = 8
    live = {"now": 0, "peak": 0}

    async def handler(desk, ws, raw, acks=None, gate=None):
        live["now"] += 1
        live["peak"] = max(live["peak"], live["now"])
        await asyncio.sleep(0.2)
        live["now"] -= 1
        return {"id": json.loads(raw)["id"], "ok": True}

    monkeypatch.setattr(asgi, "_ws_handle_client_text", handler)

    async def go() -> FakeSocket:
        ws = FakeSocket([_rpc(i) for i in range(n)])
        serve = asyncio.create_task(asgi._serve_desk_socket("d1", ws))
        for _ in range(100):
            if len(ws.sent) == n:
                break
            await asyncio.sleep(0.02)
        ws.done.set()
        await serve
        return ws

    loop = asyncio.new_event_loop()
    try:
        t0 = loop.time()
        ws = loop.run_until_complete(go())
        took = loop.time() - t0
    finally:
        loop.close()
    assert sorted(r["id"] for r in ws.sent) == sorted("r%d" % i for i in range(n))
    assert live["peak"] == n
    assert took < 0.2 * n / 2  # serial would be 1.6 s


def test_a_call_over_the_cap_is_refused_at_once(monkeypatch):
    monkeypatch.setattr(asgi, "WS_RPC_INFLIGHT", 2)
    gate = {"open": None}

    async def handler(desk, ws, raw, acks=None, gate_=None, **_):
        await gate["open"].wait()
        return {"id": json.loads(raw)["id"], "ok": True}

    monkeypatch.setattr(asgi, "_ws_handle_client_text", handler)

    async def go() -> FakeSocket:
        gate["open"] = asyncio.Event()
        ws = FakeSocket([_rpc(i) for i in range(3)])
        serve = asyncio.create_task(asgi._serve_desk_socket("d1", ws))
        for _ in range(100):
            if ws.sent:
                break
            await asyncio.sleep(0.01)
        first = list(ws.sent)
        gate["open"].set()
        for _ in range(100):
            if len(ws.sent) == 3:
                break
            await asyncio.sleep(0.01)
        ws.done.set()
        await serve
        ws.first = first
        return ws

    ws = asyncio.run(go())
    assert [r["id"] for r in ws.first] == ["r2"]
    assert ws.first[0]["ok"] is False and "over cap" in ws.first[0]["error"]
    assert sorted(r["id"] for r in ws.sent) == ["r0", "r1", "r2"]


def test_sync_rows_are_read_and_sent_one_reply_at_a_time(monkeypatch):
    """Two replies never interleave their sync read and send (#831 rows go out once)."""
    order: list[str] = []

    async def handler(desk, ws, raw, acks=None, gate=None):
        rid = json.loads(raw)["id"]
        await gate["lock"].acquire()
        gate["held"] = True
        order.append("read " + rid)
        await asyncio.sleep(0.05)
        return {"id": rid, "ok": True}

    monkeypatch.setattr(asgi, "_ws_handle_client_text", handler)

    class Sock(FakeSocket):
        async def send_text(self, text: str) -> None:
            order.append("send " + json.loads(text)["id"])

    async def go() -> None:
        ws = Sock([_rpc(0), _rpc(1)])
        serve = asyncio.create_task(asgi._serve_desk_socket("d1", ws))
        for _ in range(100):
            if len(order) == 4:
                break
            await asyncio.sleep(0.02)
        ws.done.set()
        await serve

    asyncio.run(go())
    assert order in (["read r0", "send r0", "read r1", "send r1"], ["read r1", "send r1", "read r0", "send r0"])


class Box:
    pass


def test_sessions_open_call_and_end_on_the_socket():
    ws = Box()
    desk_sessions.note(ws, "open", {"name": "tw-4812", "tw": "tw-4812", "label": "pytest card 1448"}, now=100.0)
    desk_sessions.call(ws, {"name": "tw-4812", "tw": "tw-4812"}, "inbox", now=110.0)
    desk_sessions.call(ws, {"name": "s-1"}, "member", now=111.0)
    rows = desk_sessions.listing([ws], [{"watch_id": "tw-4812", "text": "pytest card 1448"}], now=120.0)
    assert rows == [
        {"name": "s-1", "tw": "", "label": "", "doing": "", "calls": 1, "last_call": "member",
         "last_call_age_s": 9, "age_s": 9},
        {"name": "tw-4812", "tw": "tw-4812", "label": "pytest card 1448", "doing": "pytest card 1448",
         "calls": 1, "last_call": "inbox", "last_call_age_s": 10, "age_s": 20},
    ]
    desk_sessions.note(ws, "end", {"name": "s-1"})
    assert [r["name"] for r in desk_sessions.listing([ws], now=120.0)] == ["tw-4812"]
    desk_sessions.note(ws, "open", {"name": ""})
    desk_sessions.note(ws, "open", "not a dict")
    assert len(desk_sessions.listing([ws])) == 1
