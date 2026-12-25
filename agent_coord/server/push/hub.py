"""Live WebSocket room hub, seat tracking, and superseded-socket eviction."""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import agent_coord.server.push as _push


# Close code when a newer mill connect takes the same desk /ws seat.
WS_REPLACED = 4000


# Frame pushed to the older socket before close (not a HINT activity).
WS_REPLACED_REASON = "superseded: new connect same tokenHash"


# Close code for mill connect -r/--refuse when another live /ws holds the seat (#332).
WS_IN_USE = 4409


class Hub:
    def __init__(self) -> None:
        self.rooms: dict[str, set[Any]] = {}
        self.loop: asyncio.AbstractEventLoop | None = None

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop = loop

    async def add(self, desk: str, ws: Any, *, refuse: bool = False) -> dict[str, str] | None:
        """Sit desk on /ws. The room key is the desk name.

        refuse (mill connect -r): when another live socket holds the seat, do not
        sit and do not kick; return {desk, since} for the refusal. The check and
        the sit run with no await between them, so two connects cannot both pass.
        """
        from agent_coord.helpers.ident import desk as room_stem
        from agent_coord.helpers.ident import desk_name

        try:
            room_key = room_stem(desk)
            stored = desk_name(desk)
            if not room_key:
                return None
            room = self.rooms.setdefault(room_key, set())
            replaced_exited = False
            if refuse:
                # A peer close frame already received does not hold the seat.
                # Drop it here, not via discard, so this is not a leave and
                # does not ring a wake. A kill that sends no close frame leaves
                # the socket up until the office sees the connection drop.
                for prev in [p for p in room if p is not ws and _push._ws_gone(p)]:
                    room.discard(prev)
                    replaced_exited = True
                live = [p for p in room if p is not ws]
                if live:
                    since = min(float(getattr(p, "_mill_sat_at", 0) or 0) for p in live)
                    _push._bc_log(f"ws refuse desk={stored} reason=in-use")
                    return {"desk": stored, "since": _push._utc_iso(since)}
            old = [prev for prev in list(room) if prev is not ws]
            # replacing our own exited connect is not a new sit, so it does not mark
            # the seat up again.
            first = not room and not replaced_exited
            room.add(ws)
            try:
                ws._mill_sat_at = time.time()
            except Exception:
                pass
            if old:
                # Card 1453: the child-session list moves with the seat, then
                # the old sit is logged superseded (not a normal disconnect).
                from agent_coord.server import desk_sessions as _desk_sessions

                _desk_sessions.take_over(ws, old)
                if any(not _push._ws_gone(p) for p in old):
                    _push._emit_superseded(stored)
            for prev in old:
                await _push._kick_replaced(room_key, prev)
                room.discard(prev)
            if first:
                _push._mark_join_socket(stored, up=True)
            _push._bc_log(f"ws sit desk={stored} n={len(self.rooms.get(room_key) or ())}")
        except Exception as e:
            _push._bc_log(f"ws sit fail desk={desk} err={e}")
        return None

    def discard(self, desk: str, ws: Any) -> None:
        from agent_coord.helpers.ident import desk as room_stem
        from agent_coord.helpers.ident import desk_name

        try:
            room_key = room_stem(desk)
            stored = desk_name(desk)
            room = self.rooms.get(room_key)
            if not room:
                return
            room.discard(ws)
            last = not room
            if last:
                self.rooms.pop(room_key, None)
                _push._mark_join_socket(stored, up=False)
                # #832: the last socket left; rows it never got live ring an armed desk.
                _push._off_loop(_push._ring_after, stored, "leave")
            _push._bc_log(f"ws leave desk={stored} n={len(self.rooms.get(room_key) or ())}")
        except Exception as e:
            _push._bc_log(f"ws leave fail desk={desk} err={e}")

    async def _broadcast(self, desk: str, payload: dict[str, Any], row: tuple | None = None) -> None:
        try:
            room = list(self.rooms.get(desk) or ())
            dead = []
            from agent_coord.server.mill_json import stamp_mill

            stamped = stamp_mill(payload if isinstance(payload, dict) else {"payload": payload})
            text = json.dumps(stamped, default=str)
            hint = str((stamped or {}).get("hint") or "")
            n_ok = 0
            for ws in room:
                try:
                    await ws.send_text(text)
                    n_ok += 1
                except Exception as e:
                    _push._bc_log(f"ws send fail desk={desk} hint={hint} err={e}")
                    dead.append(ws)
            for ws in dead:
                try:
                    self.discard(desk, ws)
                except Exception:
                    pass
            _push._bc_log(f"ws push desk={desk} hint={hint} ok={n_ok} dead={len(dead)} frame_b={len(text.encode('utf-8'))}")
            if row and row[1]:
                # #832: a frame that reached a socket marks its row sent; one that found
                # no socket (the desk left after the sitting read) leaves it missed and rings.
                _push._off_loop(_push._settle_row, row[0], int(row[1]), n_ok > 0)
        except Exception as e:
            _push._bc_log(f"ws broadcast fail desk={desk} err={e}")

    def notify(self, desk: str, payload: dict[str, Any], row: tuple | None = None) -> None:
        """Thread-safe: mill RPC is sync inside uvicorn.

        row (#832): (desk, push_queue id) of the row this frame stands for; the
        broadcast marks it sent when a socket took the frame.
        """
        try:
            loop = self.loop
            if loop is None or not loop.is_running():
                _push._bc_log(f"ws skip no-loop desk={desk} hint={(payload or {}).get('hint')}")
                return
            asyncio.run_coroutine_threadsafe(self._broadcast(desk, payload, row), loop)
        except Exception as e:
            _push._bc_log(f"ws notify fail desk={desk} err={e}")


def _ws_gone(ws: Any) -> bool:
    """True when the socket state already says disconnected (no I/O)."""
    for attr in ("client_state", "application_state"):
        state = getattr(ws, attr, None)
        if getattr(state, "name", "") == "DISCONNECTED":
            return True
    return False


def _utc_iso(ts: float) -> str:
    if not ts:
        return ""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


async def _kick_replaced(desk: str, ws: Any) -> None:
    """Tell the older /ws why it is going away, then close it."""
    from agent_coord.server.mill_json import stamp_mill

    payload = stamp_mill({
        "type": "session",
        "id": 0,
        "hint": "DISCONNECTED",
        "detail": _push.WS_REPLACED_REASON,
        "reason": _push.WS_REPLACED_REASON,
    })
    try:
        send = getattr(ws, "send_text", None)
        if send is not None:
            await send(json.dumps(payload, default=str))
    except Exception as e:
        _push._bc_log(f"ws kick push fail desk={desk} err={e}")
    try:
        close = getattr(ws, "close", None)
        if close is not None:
            await close(code=_push.WS_REPLACED)
    except Exception as e:
        _push._bc_log(f"ws kick close fail desk={desk} err={e}")
    _push._bc_log(f"ws kick desk={desk} reason=replaced")


def _emit_superseded(desk: str) -> None:
    """Log connected -> seated / superseded for the sit ended by --take. Best-effort."""
    try:
        from agent_coord.server.book import Book
        from agent_coord.server import connect_activity as ca

        with Book() as c:
            did = ca.desk_id_for(c._cn, desk)
            if did:
                ca.emit_superseded(c._cn, desk_id=did)
    except Exception:
        pass


def _mark_join_socket(desk: str, *, up: bool) -> None:
    try:
        from agent_coord.server.records import join as rec_join
        from agent_coord.server.book import Book

        with Book() as c:
            rec_join.mark_socket(c._cn, desk, up=up)
    except Exception as e:
        _push._bc_log(f"ws join time desk={desk} up={int(up)} err={e}")
    # A1: wake clock on first /ws; clear on last socket down.
    try:
        from agent_coord.server import wake_first

        if up:
            wake_first.mark_wake(desk)
        else:
            wake_first.clear_wake(desk)
    except Exception:
        pass


HUB = Hub()


def desk_sitting(desk: str) -> bool:
    """True when Hub has at least one live /ws socket for this desk seat."""
    keys = _push._desk_room_keys(desk)
    if not keys:
        return False
    rooms = _push.HUB.rooms or {}
    return any(bool(rooms.get(k)) for k in keys)


def socket_seated(desk: str, ws: Any) -> bool:
    """True when this exact websocket is still in the Hub room for desk."""
    if ws is None:
        return False
    keys = _push._desk_room_keys(desk)
    if not keys:
        return False
    rooms = _push.HUB.rooms or {}
    for k in keys:
        room = rooms.get(k)
        if room and ws in room:
            return True
    return False


def _desk_room_keys(desk: str) -> list[str]:
    """Hub room is the desk name. mill connect sits /ws/<name>."""
    d = str(desk or "").strip()
    if not d:
        return []
    from agent_coord.helpers.ident import desk as slug_desk

    room = slug_desk(d)
    return [room] if room else []
