"""WebSocket desk RPC dispatch and in-flight cap."""

from __future__ import annotations

import json
import time
from typing import Any

from agent_coord.server.redact import err_text

import agent_coord.server.asgi as _asgi


# Card 1448: RPC frames in flight at once on one desk socket.
WS_RPC_INFLIGHT = 64

WS_RPC_OVER_CAP = "ws rpc: over cap (%d calls in flight on this desk's socket); retry" % WS_RPC_INFLIGHT

def _is_rpc_text(raw: Any) -> bool:
    """A client frame that is an RPC (has a verb or cmd). Anything else keeps arrival order."""
    try:
        msg = json.loads(raw) if raw else None
    except (TypeError, ValueError):
        return False
    return isinstance(msg, dict) and bool(msg.get("verb") or msg.get("cmd"))

def _over_cap(raw: Any) -> dict[str, Any]:
    from agent_coord.server.mill_json import stamp_mill

    try:
        rid = json.loads(raw).get("id")
    except (TypeError, ValueError, AttributeError):
        rid = None
    return stamp_mill({"id": rid, "ok": False, "error": WS_RPC_OVER_CAP, "sync": []})

async def _serve_desk_socket(desk: str, websocket: Any) -> None:
    """Read one desk socket's client frames until it closes (card 1448)."""
    import asyncio

    from agent_coord.server.redact import redact_format

    # Card 1448: one desk socket carries every process of that desk (the connect,
    # its children and paired shells). RPC frames run concurrently, at most
    # _asgi.WS_RPC_INFLIGHT at once; replies carry their id and the client matches by id.
    # Other frames (drop and exit notes) stay in arrival order on this loop.
    tail = asyncio.Lock()
    slots = asyncio.Semaphore(_asgi.WS_RPC_INFLIGHT)
    running: set = set()
    closed = {"v": False}

    async def _answer(raw_text: str, acquired: bool) -> None:
        acks: list = []
        gate = {"lock": tail, "held": False}
        try:
            if acquired:
                try:
                    reply = await _asgi._ws_handle_client_text(desk, websocket, raw_text, acks, gate)
                except Exception as e:
                    _asgi._log.warning("%s", redact_format("ws rpc fail desk=%s err=%s", desk, e))
                    reply = None
            else:
                reply = _asgi._over_cap(raw_text)
            if reply is None or closed["v"]:
                return
            if not gate["held"]:
                await tail.acquire()
                gate["held"] = True
            try:
                from agent_coord.server.stamp_zone import with_zone

                await websocket.send_text(json.dumps(with_zone(reply), default=str))
            except Exception:
                closed["v"] = True  # #831: not sent, so its sync rows stay queued
                return
            if acks:
                await asyncio.get_running_loop().run_in_executor(None, _asgi._ack_rows, desk, acks)
        finally:
            if gate["held"]:
                tail.release()
            if acquired:
                slots.release()

    try:
        while not closed["v"]:
            try:
                raw = await websocket.receive_text()
            except Exception:
                break
            if not _asgi._is_rpc_text(raw):
                # Notes and bad shapes: in arrival order, answered like before.
                acks0: list = []
                gate0 = {"lock": tail, "held": False}
                try:
                    reply0 = await _asgi._ws_handle_client_text(desk, websocket, raw, acks0, gate0)
                    if reply0 is not None:
                        if not gate0["held"]:
                            await tail.acquire()
                            gate0["held"] = True
                        from agent_coord.server.stamp_zone import with_zone

                        await websocket.send_text(json.dumps(with_zone(reply0), default=str))
                        if acks0:
                            await asyncio.get_running_loop().run_in_executor(None, _asgi._ack_rows, desk, acks0)
                except Exception as e:
                    _asgi._log.warning("%s", redact_format("ws note fail desk=%s err=%s", desk, e))
                finally:
                    if gate0["held"]:
                        tail.release()
                continue
            acquired = not slots.locked()
            if acquired:
                await slots.acquire()
            task = asyncio.create_task(_answer(raw, acquired))
            running.add(task)
            task.add_done_callback(running.discard)
    finally:
        closed["v"] = True
        for task in list(running):
            task.cancel()

async def _ws_handle_client_text(
    desk: str, websocket: Any, raw: str, acks: list | None = None, gate: dict | None = None
) -> dict[str, Any] | None:
    """Parse client text. Valid RPC -> reply dict. Non-RPC -> None (ignore). Bad RPC shape -> error reply.

    gate (card 1448): {"lock": asyncio.Lock, "held": bool}. RPCs on one socket run
    concurrently; the sync rows a reply carries are read, sent and acked under this
    lock, taken here before the read and released by the caller after the ack, so two
    replies never carry the same queued row.
    """
    import asyncio

    async def _gated(fn: Any) -> Any:
        if gate is not None and not gate.get("held"):
            await gate["lock"].acquire()
            gate["held"] = True
        return await asyncio.get_running_loop().run_in_executor(None, fn)

    from agent_coord.helpers.errors import CoordError
    from agent_coord.helpers.ident import desk_name
    from agent_coord.server.api.mill.rpc import dispatch_ws
    from agent_coord.server.book import Book
    from agent_coord.server.mill_json import stamp_mill
    from agent_coord.server.push import socket_seated
    from agent_coord.client.session_errors import SESSION_WS_REQUIRED

    text = raw if isinstance(raw, str) else str(raw or "")

    def _held(items: list) -> list:
        # #831: with acks, the reply's queue rows are deleted only after it is sent.
        if acks is not None:
            from agent_coord.server.push import sync_ids

            acks.extend(sync_ids(items))
        return items

    def _sync_now(who: str) -> list:
        from agent_coord.server.push import take_sync

        try:
            with Book() as c:
                return _held(take_sync(c._cn, who, hold=acks is not None))
        except Exception:
            return []

    async def _fail(fail_id: Any, error: str) -> dict[str, Any]:
        sync = await _gated(lambda: _sync_now(desk_name(desk)))
        return stamp_mill({"id": fail_id, "ok": False, "error": error, "sync": sync})

    try:
        msg = json.loads(text) if text else None
    except json.JSONDecodeError:
        return None
    if not isinstance(msg, dict):
        return None
    if (
        msg.get("drop") == 1
        and isinstance(msg.get("frame"), dict)
        and not (msg.get("verb") or msg.get("cmd"))
    ):
        frame = dict(msg["frame"])

        def _note() -> None:
            from agent_coord.server.book import Book
            from agent_coord.server.records.push import note_drop

            with Book() as c:
                note_drop(c._cn, desk_name(desk), frame)

        try:
            await asyncio.get_running_loop().run_in_executor(None, _note)
        except Exception:
            pass
        return None
    if msg.get("session_note") in ("open", "end") and not (msg.get("verb") or msg.get("cmd")):
        # Card 1448: a paired shell's pass was redeemed, or its parent ended it.
        from agent_coord.server import desk_sessions

        desk_sessions.note(websocket, str(msg["session_note"]), msg.get("session"))
        return None
    if (
        msg.get("exit") == 1
        and isinstance(msg.get("frame"), dict)
        and not (msg.get("verb") or msg.get("cmd"))
    ):
        frame = dict(msg["frame"])

        def _exit_line() -> None:
            from agent_coord.server.book import Book
            from agent_coord.server.records.push import note_route_exit

            with Book() as c:
                note_route_exit(c._cn, desk_name(desk), frame)

        try:
            await asyncio.get_running_loop().run_in_executor(None, _exit_line)
        except Exception:
            pass
        return None

    has_id = "id" in msg
    has_command = "verb" in msg or "cmd" in msg
    # Existing server pushes use type/hint; never treat as client RPC.
    if str(msg.get("hint") or "") and not has_command:
        return None
    if str(msg.get("type") or "") in ("heartbeat", "session") and not has_command:
        return None
    # Non-RPC client text: ignore.
    if not has_id and not has_command:
        return None
    # Looks like RPC but bad shape.
    req_id = msg.get("id")
    command = str(msg.get("verb") or msg.get("cmd") or "").strip()
    args = msg.get("args", {})
    if not has_id or req_id is None or req_id == "":
        return await _fail(req_id if has_id else None, "ws rpc: id required")
    if not command:
        return await _fail(req_id, "ws rpc: command required")
    if args is None:
        args = {}
    if not isinstance(args, dict):
        return await _fail(req_id, "ws rpc: args must be an object")
    client_mill = " ".join(str(msg.get("mill") or "").split())[:64]
    borrowed = msg.get("borrow") == 1  # card 1242: a one-command --desk seat borrow
    if msg.get("session") is not None:
        # Card 1448: a call from a paired shell, stamped by the connect's bridge.
        from agent_coord.server import desk_sessions

        desk_sessions.call(websocket, msg.get("session"), command)
    if command == "tw.event" and isinstance(args, dict):
        # Card 1596: a tw run names the paired session it rides (start hop, or the end record).
        from agent_coord.server import desk_sessions

        rec = args.get("record")
        rode = args.get("session_name") or (rec.get("session") if isinstance(rec, dict) else None)
        if rode:
            desk_sessions.tw_run(websocket, rode, args.get("watch_id"))

    who = desk_name(desk)
    if not socket_seated(who, websocket) and not socket_seated(desk, websocket):
        return await _fail(req_id, SESSION_WS_REQUIRED)

    t0 = time.perf_counter()
    from agent_coord.server import perf

    cmd = perf.begin(command, who or desk)  # None when perf is off (F171)

    # The transport peer decides the office-host (loopback) Admin marker, never
    # the client args. A forwarded request (reverse proxy) is not treated as
    # loopback so a proxy hop cannot masquerade as the office host.
    ws_peer = ""
    ws_forwarded = False
    try:
        client = getattr(websocket, "client", None)
        ws_peer = str(getattr(client, "host", "") or "")
        hdrs = getattr(websocket, "headers", None)
        if hdrs is not None:
            ws_forwarded = bool((hdrs.get("x-forwarded-for") or "").strip())
    except Exception:
        ws_peer = ""
        ws_forwarded = False

    def _dispatch(c: Any) -> Any:
        return dispatch_ws(
            c, who, command, args, req_id=str(req_id),
            peer=ws_peer, forwarded=ws_forwarded, client_mill=client_mill,
        )

    def _run() -> Any:
        if cmd is None:
            with Book() as c:
                return _dispatch(c)
        perf.phase(cmd, "q", (time.perf_counter() - t_q) * 1000.0)  # waiting for a worker thread
        return perf.in_book(cmd, Book, _dispatch)

    def _sync() -> list:
        from agent_coord.server.push import take_sync

        with Book() as c:
            items = _held(take_sync(c._cn, who, hold=acks is not None))
            if borrowed:
                _asgi._presence(c, who, items)
            return items

    t_q = time.perf_counter()
    try:
        result = await asyncio.get_running_loop().run_in_executor(None, _run)
    except Exception as e:
        ms = (time.perf_counter() - t0) * 1000.0
        # A refusal keeps its short text; any other error only its class (no stack, no detail).
        err = " ".join(str(e).split())[:160] if isinstance(e, CoordError) else type(e).__name__

        def _command_err() -> None:
            perf.finish(cmd, ms, ok=0, err=err, req_b=len(text.encode("utf-8")))

        if cmd is not None:
            try:
                await asyncio.get_running_loop().run_in_executor(None, _command_err)
            except Exception:
                pass
        sync = await _gated(_sync)
        if isinstance(e, CoordError):
            return stamp_mill({"id": req_id, "ok": False, "error": str(e), "sync": sync})
        return stamp_mill({"id": req_id, "ok": False, "error": err_text(e), "sync": sync})

    # Kick/supersede during handler: do not complete RPC on a dead seat.
    if not socket_seated(who, websocket) and not socket_seated(desk, websocket):
        sync = await _gated(_sync)
        return stamp_mill({"id": req_id, "ok": False, "error": SESSION_WS_REQUIRED, "sync": sync})
    t_s = time.perf_counter()
    sync = await _gated(_sync)
    t_e = time.perf_counter()
    perf.phase(cmd, "sync", (t_e - t_s) * 1000.0)
    # A refused hold or drop keeps result.ok false. The envelope ok must match (#207, #227).
    env_ok = _asgi.hold_envelope_ok(command, result)
    reply = stamp_mill({"id": req_id, "ok": env_ok, "result": result, "sync": sync})
    resp_b = 0
    try:
        from agent_coord.server.mill_json import with_bytes

        reply, resp_b = with_bytes(reply)
    except Exception:
        pass
    # ms ends after the reply is encoded (F171), so the phases add up to it.
    t_end = time.perf_counter()
    ms = (t_end - t0) * 1000.0
    perf.phase(cmd, "enc", (t_end - t_e) * 1000.0)
    try:
        req_b = len(text.encode("utf-8"))

        def _note() -> None:
            perf.finish(cmd, ms, ok=1 if env_ok else 0, req_b=req_b, resp_b=resp_b)

        # The score write goes to the flusher and the log line to a worker; the
        # reply does not wait for either (F24). It used to await mill_score_event.
        from agent_coord.server.score_system import enqueue_command

        enqueue_command(who or desk, command, req_b=req_b, resp_b=resp_b, ms=ms)
        asyncio.get_running_loop().run_in_executor(None, _note)
    except Exception:
        pass
    return reply
