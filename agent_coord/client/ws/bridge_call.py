"""The keys the bridge request envelope owns (ENVELOPE_KEYS, card 1523), and
desk-acting commands over the sitting mill connect /ws through the localhost
bridge: mill_ws_call for commands in the connect's shell, and own_bridge_call
for the connect process itself.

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


# Card 1523: keys the bridge request envelope owns. A hop body must not use one for its own field: the
# bridge strips it, and the office never sees it (the tw command word rode "cmd" and was lost this way).
ENVELOPE_KEYS = ("verb", "cmd", "owner", "token")


def own_bridge_call(desk: str, body: dict[str, Any], *, timeout_s: float = 35.0) -> dict[str, Any]:
    """One RPC over this process's own sitting /ws. Returns the raw bridge reply.

    Only the connect process uses it: the bridge file must name this pid.
    Raises CoordError when the bridge is not up.
    """
    from agent_coord.helpers.errors import CoordError

    ep = _ws().read_rpc_bridge(desk)
    if not ep or int(ep.get("pid") or 0) != _ws().os.getpid():
        raise CoordError("socket not ready")
    command = str(body.get("verb") or "")
    args = {k: v for k, v in dict(body).items() if k not in _ws().ENVELOPE_KEYS}
    req_id = str(_ws().uuid.uuid4())
    from agent_coord.install.packver import package_version

    req = {
        "id": req_id,
        "verb": command,
        "args": args,
        "secret": ep["secret"],
        "mill": package_version(),
    }
    from agent_coord.client.seat.sock import call as bridge_call

    try:
        msg = bridge_call(ep, req, timeout=timeout_s)
    except (ValueError, ConnectionResetError) as e:
        raise CoordError("bad bridge reply") from e
    if "ok" not in msg:
        raise CoordError("bad bridge reply")
    return msg


def mill_ws_call(
    body: dict[str, Any], *, token: str = "", desk: str = "", via_run: bool = True,
    borrow: bool = False,
) -> Any:
    """Desk-acting command over the sitting mill connect /ws via localhost bridge.

    Requires mill connect (bridge file). Does not open a second /ws (would kick).
    token is unused for bridge auth (local secret); kept for call-site compat.
    borrow (card 1242): this call rides a one-command --desk seat borrow, so the
    frame carries borrow 1 and the office may add its presence hint.

    Success returns the full host reply object (ok/mill/id/result/sync). Failure
    raises CoordError with sync (+ envelope) so the CLI can print the same shape.

    #121 GO A: on the exact sitting-miss error, one short wait and one retry,
    then fail closed. Other errors are not retried.
    """
    from agent_coord.helpers.errors import CoordError
    from agent_coord.client.outbound import canonical_command
    from agent_coord.client.session_errors import (
        SESSION_CONNECT_DIED,
        SESSION_WS_BRIDGE_REQUIRED,
    )

    _ = token  # Bearer already authenticated the sitting connect
    _ = desk  # not the sender; the parent pid selects the bridge

    command = canonical_command(str(body.get("verb") or body.get("cmd") or ""))
    if not command:
        raise CoordError("ws rpc: command required")
    if command == "join":
        raise CoordError("join stays HTTP only; not a /ws RPC command")

    args = {k: v for k, v in dict(body).items() if k not in ("verb", "cmd", "owner", "token")}
    req_id = _ws().load_retry_id(command, args) or str(_ws().uuid.uuid4())
    repeat_of_done = command in _ws().IDEMPOTENT_COMMANDS and _ws().retry_was_done(command, args)

    def _once() -> _ws().Any:
        if via_run:
            from agent_coord.client.tw.run_ipc import try_forward

            forwarded = try_forward(dict(body))
            if forwarded is not None:
                return forwarded
        ep = _ws().bridge_for_parent()
        if not ep:
            from agent_coord.client.seat.sock import env_endpoint

            inherited = env_endpoint()
            if inherited is not None and inherited.get("ended"):
                # Card 1448: the session this shell inherited is over; say so plainly.
                from agent_coord.client.seat.sock import CONNECT_ENDED

                raise CoordError(str(inherited.get("error") or CONNECT_ENDED))
            died = _ws().dead_connect_for_parent()
            if died:
                raise CoordError(SESSION_CONNECT_DIED)
            # Card 742: prefer this shell's connect-fail note over the generic bridge miss.
            note = _ws().fail_for_parent() or _ws().busy_for_parent()
            raise CoordError(note or SESSION_WS_BRIDGE_REQUIRED)
        who = str(ep.get("desk") or "")
        if not who:
            raise CoordError(SESSION_WS_BRIDGE_REQUIRED)

        from agent_coord.install.packver import package_version

        req = {
            "id": req_id,
            "verb": command,
            "args": args,
            "secret": ep["secret"],
            "mill": package_version(),
        }
        if borrow:
            req["borrow"] = 1
        from agent_coord.client.seat.sock import CONNECT_ENDED, call as bridge_call

        try:
            msg = bridge_call(ep, req, timeout=35.0)
        except (OSError, ValueError) as e:
            # Card 1448: a failing caller never removes the bridge socket or file; the
            # connect removes its own at exit, and a dead pid's file is dropped on read.
            if ep.get("env"):
                raise CoordError(CONNECT_ENDED) from e
            if isinstance(e, ValueError):
                raise CoordError("ws rpc: bad bridge reply") from e
            raise CoordError(SESSION_WS_BRIDGE_REQUIRED) from e
        if "ok" not in msg:
            raise CoordError("ws rpc: bad bridge reply")
        if ep.get("env") and str(msg.get("error") or "") == "ws rpc: sitting socket closed":
            raise CoordError(CONNECT_ENDED)  # card 1448: the connect ended mid-call
        if msg.get("id") != req_id:
            # Prefer the bridge's error (e.g. superseded) over opaque mismatch (#66).
            erred = str(msg.get("error") or "").strip()
            if erred:
                raise CoordError(erred)
            raise CoordError(
                "ws rpc: bridge reply id mismatch; "
                "if another connect took this seat, mill connect again"
            )
        err_text = msg.get("error")
        result = msg.get("result")
        # Full reply envelope by default (ok/mill/id/result/sync). Bare arrays
        # blocked warm teach; --raw unwraps at CLI print only.
        # A refused hold is ok false, a result dict, and no error (#207).
        # An error string still raises.
        if msg.get("ok") is True or (
            msg.get("ok") is False and not err_text and isinstance(result, dict)
        ):
            out = dict(msg)
            if not isinstance(out.get("sync"), list):
                out["sync"] = list(out.get("sync") or [])
            if command in _ws().IDEMPOTENT_COMMANDS and msg.get("ok") is True:
                _ws().save_retry_id(command, args, req_id, done=True)
                if repeat_of_done:
                    print(
                        "mill: this %s was already stored a moment ago; the office returned that "
                        "letter and made no new one (change the text to send another)" % command,
                        file=_ws().sys.stderr,
                    )
            else:
                _ws().clear_retry_id(command, args)
            return out
        err = str(err_text or "ws rpc failed")
        if err.startswith("ws rpc: no reply in 30s"):
            _ws().save_retry_id(command, args, req_id)
        sync = msg.get("sync") if isinstance(msg.get("sync"), list) else list(msg.get("sync") or [])
        raise CoordError(err, sync=sync, envelope=dict(msg))

    try:
        return _once()
    except CoordError as e:
        if str(e) != SESSION_WS_BRIDGE_REQUIRED:
            raise
        parent = _ws()._shell_ppid()
        start = _ws().starting_for_parent(parent)
        pid = int((start or {}).get("pid") or 0)
        if not (start and _ws()._pid_alive(pid)):
            _ws().time.sleep(_ws().SITTING_BRIDGE_RETRY_WAIT_S)
            return _once()
        deadline = _ws().time.monotonic() + _ws().CONNECT_START_WAIT_S
        while _ws().time.monotonic() < deadline:
            if _ws().bridge_for_parent(parent):
                return _once()
            if not _ws()._pid_alive(pid):
                break
            _ws().time.sleep(_ws().CONNECT_START_POLL_S)
        return _once()
