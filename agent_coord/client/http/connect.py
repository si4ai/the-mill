# -*- coding: utf-8 -*-
"""websocket sit, project check, tw link, and mill connect over HTTP."""
from __future__ import annotations

import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from agent_coord.config import mill_home, settings
from agent_coord.helpers.errors import CoordError
from agent_coord.helpers.ident import slug
from agent_coord.client.tokens import (
    read_session_token,
    resolve_desk_owner,
    write_active_desk,
    write_session_token,
)

import agent_coord.client.http as _http


def seat_then_focus(who: str, project: str, stop: Any, outcome: dict) -> None:
    """Project check, then, still seated, the desk's focus line (#374).

    The focus line is one JSON row after the ready and sync lines, only when
    the desk has a focus card it can work on. A failed focus read prints one
    stderr line naming the cause (#536); focus never fails or stops a connect.
    """
    _http.check_project_on_socket(who, project, stop, outcome)
    if stop.is_set() or outcome.get("exit"):
        return
    from agent_coord.client import ws as _ws
    from agent_coord.client.focus import connect_block

    def call(body: dict) -> Any:
        return _ws.own_bridge_call(who, body, timeout_s=20.0)

    try:
        block = connect_block(call, who)
    except Exception as e:
        # #536: never fail or stop the connect, but say why the focus line is missing.
        if not stop.is_set():
            why = " ".join(str(e).split()) or type(e).__name__
            print("connect: focus not shown: " + why[:300], file=sys.stderr, flush=True)
        return
    if block and not stop.is_set():
        print(json.dumps(block, default=str), flush=True)

def check_project_on_socket(who: str, project: str, stop: Any, outcome: dict) -> None:
    """Ask the server, over this connect's own /ws, whether project is live (#237).

    Refused: print the reason, set exit 1, stop the socket. The held sync line
    is dropped, so a refused connect never reports a sync.
    An older server without the check: say so and keep sitting.
    """
    import time as _time

    from agent_coord.client.ws import drop_sync_lines, own_bridge_call, release_sync_lines

    body = {"verb": "project", "project": project, "for": "connect"}
    reply: dict | None = None
    while not stop.is_set():
        try:
            reply = own_bridge_call(who, body)
            break
        except CoordError as e:
            if str(e) == "socket not ready":
                _time.sleep(0.1)
                continue
            reason = str(e)
        except OSError as e:
            reason = "socket error: %s" % (e,)
        print("connect: could not check project %s: %s" % (project or "(empty)", reason), file=sys.stderr, flush=True)
        drop_sync_lines()
        outcome["exit"] = 1
        stop.set()
        return
    if reply is None:
        drop_sync_lines()
        return
    if reply.get("ok") is True:
        release_sync_lines()
        return
    err = str(reply.get("error") or "project check failed")
    if err.startswith("unknown mill command"):
        print(
            "connect: this office does not check projects yet; project %s not checked" % (project or "(empty)"),
            file=sys.stderr,
            flush=True,
        )
        release_sync_lines()
        return
    if not err.startswith("connect:"):
        err = "connect: could not check project %s: %s" % (project or "(empty)", err)
    print(err, file=sys.stderr, flush=True)
    drop_sync_lines()
    outcome["exit"] = 1
    stop.set()

_link_before_sit = False

def link_before_sit() -> bool:
    """true while connect has opened the tw link and the sit bridge is not up yet."""
    return _link_before_sit

def _open_tw_link(desk: str):
    """Local tw socket for this sit. A bind failure leaves the sit up."""
    try:
        from agent_coord.client.tw.link import serve

        return serve(desk)
    except OSError:
        return None

def _sit_mill_here(
    *,
    foreground: bool,
    who: str,
    tok: str,
    parent: int,
    refuse: bool,
    args: Any,
    parent_gone,
) -> int:
    import threading

    if foreground:
        # Foreground: this process waits for ONE work HINT, prints it, exits.
        # No HintBuf drain / mill route spawn. Break-out = KeyboardInterrupt.
        from agent_coord.client.ws import wait_one_hint

        try:
            # Card 1030: first sync ends only on push_queue work; mailbox resurfacing holds.
            got = wait_one_hint(
                who, tok, skip_ping=True, timeout_s=None, parent_pid=parent, hold_empty_sync=True,
                refuse=refuse, skip_first_sync=True,
            )
        except KeyboardInterrupt:
            print(
                json.dumps(
                    {"ok": False, "mode": "foreground", "error": "interrupted", "desk": who},
                    default=str,
                ),
                flush=True,
            )
            return 130
        from agent_coord.client.older import attach_older_once

        if isinstance(got, dict):
            got = attach_older_once(got)
        print(json.dumps(got, default=str), flush=True)
        if got.get("ok"):
            return 0
        return int(got["exit"]) if "exit" in got else 1  # busy exits 0 (card 834)
    # Unknown, retired, or empty project: the server refuses on this socket and
    # connect exits 1 before any sync line (#237).
    project = str(getattr(args, "project", "") or "").strip()
    from agent_coord.client.seat import hold

    return hold(
        who,
        tok,
        parent=parent,
        refuse=refuse,
        parent_gone=parent_gone,
        project=project,
        run=list(getattr(args, "run", None) or []) or None,
    )

def mill_here_over_http(args: Any) -> int:
    """Sit on /ws until Ctrl+C. Does not POST join.

    mill join writes the seat, token hash, memberships, and lan_ip.
    This process only presents that token on the socket. Hub PING is keep-alive.
    """
    if getattr(args, "run", None) and not getattr(args, "foreground", False):
        from agent_coord.client.seat.session import keep_stdout_for_run

        keep_stdout_for_run()
    try:
        from agent_coord.client import ws as _ws

        _ws.READY_ROSTER["roster"] = str(getattr(args, "project", "") or "")
    except Exception:
        pass

    from agent_coord.client.tokens import read_session_token
    from agent_coord.helpers.ident import desk_name

    # Positional desk only. Do not publish or read host active as the sender.
    desk = str(
        getattr(args, "desk", "")
        or getattr(args, "owner", "")
        or getattr(args, "owner_pos", "")
        or ""
    ).strip()
    who = desk_name(desk)
    if not who:
        print(
            json.dumps(
                {"ok": False, "error": "mill connect: desk required", "desk": ""},
                default=str,
            ),
            flush=True,
        )
        return 1
    tok = read_session_token(who).strip()
    if not tok:
        from agent_coord.client.offices import current_office

        err = (
            "no seat token for this desk here; mill join --link-file PATH first"
            if current_office()
            else "no session token; mill join first"
        )
        print(
            json.dumps(
                {"ok": False, "error": err, "desk": who},
                default=str,
            ),
            flush=True,
        )
        try:
            from agent_coord.client.ws import write_connect_fail

            write_connect_fail(who, err)
        except Exception:
            pass
        return 1
    try:
        _http.write_active_desk(who)
    except (OSError, ValueError):
        pass
    foreground = bool(getattr(args, "foreground", False))
    # Card 1030: connect-wait stdout is only the final result JSON line.
    if not foreground:
        print(json.dumps({"desk": who, "mode": "ws"}, default=str), flush=True)
    vendor = str(getattr(args, "vendor", "") or os.environ.get("AGENT_COORD_VENDOR") or "").strip()
    if vendor:
        os.environ["AGENT_COORD_VENDOR"] = vendor
        if not foreground:
            print(json.dumps({"vendor": vendor, "desk": who}, default=str), flush=True)
    sid = str(getattr(args, "session", "") or os.environ.get("AGENT_COORD_GROK_SESSION") or "").strip()
    if sid:
        os.environ["AGENT_COORD_GROK_SESSION"] = sid
        try:
            from agent_coord.client.connectors.grok_build import bind_session

            bind_session(who, sid)
            if not foreground:
                print(json.dumps({"grok_session": sid, "desk": who}, default=str), flush=True)
        except Exception:
            pass
    from agent_coord.client.ws import _shell_ppid
    from agent_coord.lib.proc import parent_gone

    parent = _shell_ppid()
    refuse = bool(getattr(args, "refuse", False))
    global _link_before_sit
    _link_before_sit = True
    tw_link = None
    try:
        tw_link = _http._open_tw_link(who)
        return _http._sit_mill_here(
            foreground=foreground,
            who=who,
            tok=tok,
            parent=parent,
            refuse=refuse,
            args=args,
            parent_gone=parent_gone,
        )
    finally:
        if tw_link is not None:
            tw_link.close()
        _link_before_sit = False
