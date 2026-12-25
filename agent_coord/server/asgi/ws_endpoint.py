"""WebSocket /ws/{desk} endpoint: auth, seat handoff, initial sync, and loop."""

from __future__ import annotations

import asyncio
import json

from starlette.websockets import WebSocket as StarWS

from ..push import HUB, WS_IN_USE
import agent_coord.server.asgi as _asgi


async def ws_endpoint(websocket: StarWS) -> None:
    from agent_coord.server.redact import redact_format

    desk = str(websocket.path_params.get("desk") or "")
    # mill connect -r: do not take a seat another live socket holds (#332).
    refuse = str(websocket.query_params.get("refuse") or "") == "1"
    try:
        await websocket.accept()
    except Exception as e:
        _asgi._log.warning("%s", redact_format("ws accept fail desk=%s err=%s", desk, e))
        return
    auth = (websocket.headers.get("authorization") or "").strip()
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    if not token:
        _asgi._log.warning("ws auth missing desk=%s", desk)
        try:
            await websocket.close(code=4401)
        except Exception:
            pass
        return
    try:
        from agent_coord.client.tokens import token_hash
        from agent_coord.helpers.ident import desk_name
        from agent_coord.server.book import Book
        from agent_coord.server.records import join as rec_join

        digest = token_hash(token)
        want = desk_name(desk)
        ok = False
        with Book() as c:
            if rec_join.token_matches(c._cn, want, digest):
                ok = True
                if not refuse:
                    _asgi._note_connect(c, want)
        if not ok:
            _asgi._log.warning("ws auth bad token desk=%s", desk)
            try:
                await websocket.close(code=4401)
            except Exception:
                pass
            return
    except Exception as e:
        _asgi._log.warning("%s", redact_format("ws auth fail desk=%s err=%s", desk, e))
        code, reason = _asgi.ws_auth_close(e)
        try:
            if reason:
                await websocket.close(code=code, reason=reason)
            else:
                await websocket.close(code=code)
        except Exception:
            pass
        return
    held = None
    try:
        held = await HUB.add(desk, websocket, refuse=refuse)
    except Exception as e:
        _asgi._log.warning("%s", redact_format("ws add fail desk=%s err=%s", desk, e))
    if held:
        since = f" since {held['since']}" if held.get("since") else ""
        # A close reason is at most 123 UTF-8 bytes.
        reason = f"seat in use: {held['desk']}{since}".encode("utf-8")[:123].decode("utf-8", "ignore")
        try:
            from agent_coord.helpers.ident import desk_name
            from agent_coord.server.book import Book
            from agent_coord.server import connect_activity as ca

            with Book() as c:
                did = ca.desk_id_for(c._cn, desk_name(desk))
                if did:
                    ca.emit_busy(c._cn, desk_id=did, since=held.get("since"))
        except Exception as e:
            err = type(e).__name__
            _asgi._log.warning("ws connect busy activity err=%s", err)
        try:
            await websocket.close(code=WS_IN_USE, reason=reason)
        except Exception:
            pass
        return
    if refuse:
        try:
            from agent_coord.helpers.ident import desk_name
            from agent_coord.server.book import Book

            with Book() as c:
                _asgi._note_connect(c, desk_name(desk))
        except Exception as e:
            err = type(e).__name__  # the class only; no exception text reaches the log
            _asgi._log.warning("ws connect activity err=%s", err)
    # Card 985: every successful sit bumps seat.updated so the hub shows alive
    # immediately (PING refresh continues while the socket stays up).
    try:
        from agent_coord.helpers.ident import desk_name as _desk_name_touch

        _asgi.touch_sitting_desks([_desk_name_touch(desk)])
    except Exception:
        pass
    try:
        from agent_coord.helpers.ident import desk_name
        from agent_coord.server.book import Book
        from agent_coord.server.mill_json import stamp_mill
        from agent_coord.server.push import connect_sync_frame, sync_ids

        def _connect_sync() -> dict:
            with Book() as c:
                return connect_sync_frame(c._cn, desk_name(desk), hold=True)

        frame = await asyncio.get_running_loop().run_in_executor(None, _connect_sync)
        # #831: the rows are deleted only after send_text returns. A socket kicked
        # or closed before then leaves them queued for the next sync.
        sent_ids = sync_ids(frame.get("sync"))
        from agent_coord.server.stamp_zone import with_zone

        await websocket.send_text(json.dumps(with_zone(stamp_mill(frame)), default=str))
        if sent_ids:
            await asyncio.get_running_loop().run_in_executor(None, _asgi._ack_rows, desk, sent_ids)
    except Exception as e:
        _asgi._log.warning("%s", redact_format("ws sync fail desk=%s err=%s", desk, e))
    try:
        await _asgi._serve_desk_socket(desk, websocket)
    finally:
        try:
            HUB.discard(desk, websocket)
        except Exception:
            pass
