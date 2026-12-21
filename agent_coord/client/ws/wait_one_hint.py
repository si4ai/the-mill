"""wait_one_hint: block on /ws until one work frame (mill connect-wait,
mill-hold), then return it.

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


def _undelivered(item: Any) -> bool:
    """A sync item not already handed to a live socket of this desk (#328)."""
    return not (isinstance(item, dict) and str(item.get("outcome") or "") == "sent")


def _push_queued(item: Any) -> bool:
    """True when the item came from push_queue (has time). Card 949 mailbox
    resurfacing omits time so connect-wait can tell it apart (card 1030)."""
    return isinstance(item, dict) and item.get("time") not in (None, "")


def wait_one_hint(
    desk: str,
    token: str,
    *,
    skip_ping: bool = True,
    timeout_s: float | None = None,
    skip_kinds: Collection[str] | None = None,
    hold_empty_sync: bool = False,
    parent_pid: int | None = None,
    refuse: bool = False,
    skip_first_sync: bool = False,
) -> dict[str, Any]:
    """Block on /ws until one work frame, then return.

    Does not spawn mill route / drain. Caller prints JSON and exits.
    timeout_s None = wait until a frame or interrupt (KeyboardInterrupt).
    Does not publish the RPC bridge (one-shot wait, then exit).

    skip_ping drops hub PING. skip_kinds drops those top-level kinds.
    kind sync is not in the default skip set: it is the push queue.
    A missed DOING inside that list is a queue item, not a frame to ignore.

    hold_empty_sync defaults false: an empty sync list returns. mill
    connect-wait and mill-hold pass true: an empty list keeps the socket
    until the next hint or a non-empty list (card #278). A list whose items
    were all sent live already counts as empty (card #328).

    skip_first_sync (card 1030 / connect-wait): on the first kind=sync, end the
    wait only for undelivered push_queue items (they carry time). Card 949
    mailbox resurfacing omits time and does not end it; outcome sent never
    does. Later syncs and live HINTs behave as usual. mill-hold leaves this
    false (a non-empty first sync still ends that wait).
    """
    try:
        import websockets
    except ImportError:
        return {"ok": False, "error": "websockets not installed"}
    import asyncio

    from agent_coord.client.inbound import ignore

    url = _ws().refuse_url(_ws().mill_ws_url(desk), refuse)
    who = _ws().slug_desk(desk)
    hdrs: dict[str, str] = {}
    if token:
        hdrs["Authorization"] = "Bearer " + token

    async def _go() -> dict[str, _ws().Any]:
        ssl_ctx = None
        if url.startswith("wss://"):
            try:
                from agent_coord.client.http import mill_ssl_context

                ssl_ctx = mill_ssl_context()
            except Exception as e:
                return {"ok": False, "error": f"ssl: {e}", "desk": who}
        from agent_coord.client.seat.open import connect_websocket

        conn = connect_websocket(url, headers=hdrs, ssl_context=ssl_ctx)
        async with conn as wsock:
            sit_url = url.split("?")[0]
            mode = "hold" if hold_empty_sync else "foreground"
            skipped = {
                str(kind).strip().lower()
                for kind in (skip_kinds or ())
                if str(kind).strip()
            }
            # Card 1030: connect-wait keeps stdout to one final result line.
            if not skip_first_sync:
                print(
                    _ws().json.dumps(
                        {"backchannel": "ws", "mode": mode, "url": sit_url, "desk": who},
                        default=str,
                    ),
                    flush=True,
                )
            _ws()._bc_log(f"ws {mode} sit desk={who} url={sit_url}")
            first_sync_seen = False
            deadline = None
            if timeout_s is not None and float(timeout_s) > 0:
                deadline = asyncio.get_event_loop().time() + float(timeout_s)
            while True:
                wait = 2.0
                if deadline is not None:
                    left = deadline - asyncio.get_event_loop().time()
                    if left <= 0:
                        return {"ok": False, "error": "timeout", "desk": who, "url": sit_url}
                    wait = min(2.0, left)
                try:
                    raw = await asyncio.wait_for(wsock.recv(), timeout=wait)
                except asyncio.TimeoutError:
                    if parent_pid:
                        from agent_coord.lib.proc import parent_gone

                        if parent_gone(int(parent_pid)):
                            from agent_coord.client.session_errors import parent_exited_notice

                            out = parent_exited_notice(who, url=sit_url)
                            out["mode"] = mode
                            return out
                    continue
                try:
                    msg = _ws().json.loads(raw)
                except _ws().json.JSONDecodeError:
                    print(_ws()._json_line(_ws().bad_frame_notice(raw)), flush=True)
                    continue
                if not isinstance(msg, dict):
                    print(_ws()._json_line(_ws().bad_frame_notice(raw)), flush=True)
                    continue
                kind = str(msg.get("kind") or "").strip().lower()
                if kind and kind in skipped:
                    continue
                if kind == "sync":
                    items = msg.get("sync")
                    queued = items if isinstance(items, list) else []
                    # Card 1030: on the first sync, only genuine push_queue work
                    # (undelivered + time) ends the wait. Mailbox-only resurfacing
                    # from card 949 has no time and must not; hold for a live HINT.
                    if skip_first_sync and not first_sync_seen:
                        first_sync_seen = True
                        if not any(
                            _ws()._undelivered(it) and _ws()._push_queued(it) for it in queued
                        ):
                            continue
                    # Whole list is the queue. Do not drop a missed DOING inside it.
                    # An item a sitting connect of this desk already got (outcome
                    # sent) does not end the wait; an undelivered one does (#328).
                    if hold_empty_sync and not any(_ws()._undelivered(it) for it in queued):
                        continue
                    return {
                        "ok": True,
                        "mode": mode,
                        "hint": msg,
                        "desk": who,
                        "url": sit_url,
                    }
                if skip_ping and ignore(msg):
                    continue
                hint = str(msg.get("hint") or "")
                if skip_ping and hint.upper() == "PING":
                    continue
                return {
                    "ok": True,
                    "mode": mode,
                    "hint": msg,
                    "desk": who,
                    "url": sit_url,
                }

    settle = list(_ws().BUSY_SETTLE_S) if refuse else []
    while True:
        try:
            return asyncio.run(_go())
        except KeyboardInterrupt:
            raise
        except Exception as exc:
            if _ws().close_code_of(exc) == _ws().WS_IN_USE_CLOSE and settle:
                _ws().time.sleep(settle.pop(0))  # card 834: a holder that just closed is not busy
                continue
            closed = _ws().foreground_close_result(exc, who)
            if closed is not None:
                return closed
            raise
