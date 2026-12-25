# -*- coding: utf-8 -*-
"""wall URL, TLS/CA context, session auth key, and HTTP POST transport."""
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


def mill_url() -> str:
    from agent_coord.client.offices import office_mill_url

    try:
        office = office_mill_url()
    except ValueError as exc:
        raise CoordError(str(exc)) from exc
    if office:
        return office
    s = _http.settings()
    u = str(s.get("mill_url") or os.environ.get("AGENT_COORD_MILL_URL") or "").strip().rstrip("/")
    if u:
        return u
    bind = str(s.get("dashboard_bind") or "127.0.0.1")
    if bind in ("0.0.0.0", "::", "*"):
        bind = "127.0.0.1"
    port = int(s.get("dashboard_port") or 8765)
    return f"http://{bind}:{port}"

def mill_ca_file() -> Path:
    from agent_coord.client.offices import office_ca_file

    try:
        office = office_ca_file()
    except ValueError as exc:
        raise CoordError(str(exc)) from exc
    if office is not None:
        return office
    return Path.home() / ".mill" / "ssl" / "ca.crt"

def mill_ssl_context() -> ssl.SSLContext:
    ca = _http.mill_ca_file()
    if ca.is_file():
        return ssl.create_default_context(cafile=str(ca))
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx

REDIRECT_REFUSED = (
    "redirect refused: the mill client never follows a 3xx while it carries a "
    "credential; join the wall's final https URL"
)

def _open(req, *, context: ssl.SSLContext, timeout: float):
    """Command call and CA fetch: one request, never a redirect (#654)."""
    from agent_coord.helpers.nofollow import open_no_redirect

    return open_no_redirect(req, timeout=timeout, context=context)

def mill_api_key(owner: str = "") -> str:
    """Bearer for the sitting desk only. Never AGENT_COORD_TOKEN (shared env).

    The sitting desk is the connect bridge that shares this process parent pid.
    A hint for any other desk is refused so a command cannot load that token.
    The secret is never in env.
    """
    from agent_coord.helpers.ident import desk as desk_stem

    sitting = (_http.resolve_desk_owner("") or "").strip()
    if not sitting:
        return ""
    hint = (owner or "").strip()
    if hint and desk_stem(hint) != desk_stem(sitting):
        return ""
    try:
        return (_http.read_session_token(sitting) or "").strip()
    except ValueError:
        return ""

def mill_http_call(body: dict[str, Any]) -> Any:
    url = _http.mill_url()
    if not url:
        raise CoordError("mill_url unset; mill join https://wall/")
    command = slug(str(body.get("verb") or body.get("cmd") or ""))
    if not command:
        raise CoordError("mill command required")
    owner = str(body.get("owner") or "")
    from agent_coord.install.packver import package_version

    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "X-Mill-Client": package_version(),
    }
    from agent_coord.client.offices import read_office_invite

    saved_invite = read_office_invite()
    if saved_invite:
        headers["X-Mill-Invite"] = saved_invite
    payload = dict(body)
    from agent_coord.client.outbound import canonical_command

    command_s = canonical_command(str(payload.get("verb") or payload.get("cmd") or command))
    if command_s == "join":
        # Reconnect only with THIS owner's session file. Never inject AGENT_COORD_TOKEN
        # from another desk into join (Scout #391).
        own = ""
        if owner:
            try:
                own = (_http.read_session_token(owner) or "").strip()
            except ValueError:
                own = ""
        # Caller-supplied token on a join is the seat from a welcome link
        # (offices.join_office). It is not read from AGENT_COORD_TOKEN here.
        explicit = str(payload.get("token") or "").strip()
        if own:
            # Reconnect: this owner's stored session token.
            payload["token"] = own
            key = own
        elif explicit:
            # Cold join: present the seat so the office door can authorize it.
            payload["token"] = explicit
            key = explicit
        else:
            # Open-house (door=path) mint with no credential.
            payload.pop("token", None)
            key = ""
    else:
        payload.pop("token", None)
        # a sit for this process carries the command. --desk is only for no sit.
        from agent_coord.client.session_errors import (
            SESSION_TOKEN_REQUIRED,
            desk_flag_unnecessary,
        )
        from agent_coord.client.ws import mill_ws_call, wait_for_sitting_desk

        asked = str(payload.pop("sender_desk", "") or "").strip()
        # Sitting miss: one short wait, or up to 10s while this parent's connect
        # is still in the handshake (#121, #210).
        who = (_http.resolve_desk_owner("") or "").strip()
        if not who:
            from agent_coord.client.tw.run_ipc import try_forward

            forwarded = try_forward(payload)
            if forwarded is not None:
                return forwarded
            who = (wait_for_sitting_desk() or "").strip()
        if who:
            if asked:
                raise CoordError(desk_flag_unnecessary(who))
        else:
            # no sit: borrow the named desk. never the active-desk file.
            if asked:
                payload["sender_desk"] = asked
            from agent_coord.client.seat import command

            return command(payload)
        from agent_coord.client.seat.sock import env_endpoint

        inherited = env_endpoint()
        if inherited is not None and not inherited.get("ended"):
            # Card 1448: an inherited or paired session needs no bearer; the secret is the pass.
            return mill_ws_call(payload, token="", desk=who)
        key = _http.mill_api_key(who)
        if not key:
            raise CoordError(SESSION_TOKEN_REQUIRED)
        return mill_ws_call(payload, token=key, desk=who)
    if key:
        headers["Authorization"] = "Bearer " + key
    data = json.dumps(payload).encode("utf-8")
    from agent_coord.client.outbound import command_path

    path = command_path(command)
    try:
        from agent_coord.config import mill_debug

        if mill_debug():
            print({"DEBUG": "http", "path": path, "verb": command_s}, flush=True)
    except Exception:
        pass
    req = urllib.request.Request(
        url + path,
        data=data,
        method="POST",
        headers=headers,
    )
    try:
        with _http._open(req, context=_http.mill_ssl_context(), timeout=5) as resp:
            raw = resp.read().decode("utf-8")
            if command_s == "join":
                hdrs = getattr(resp, "headers", None)
                _http.warn_wall_version(hdrs.get("X-Mill-Version") if hdrs else "")
            try:
                from agent_coord.config import mill_debug

                if mill_debug():
                    print({"DEBUG": "http", "path": path, "status": getattr(resp, "status", 200)}, flush=True)
            except Exception:
                pass
    except urllib.error.HTTPError as e:
        err = e.read().decode("utf-8", "replace")[:400]
        try:
            from agent_coord.config import mill_debug

            if mill_debug():
                print({"DEBUG": "http", "path": path, "status": e.code, "error": err[:160]}, flush=True)
        except Exception:
            pass
        if 300 <= int(e.code or 0) < 400:
            raise CoordError(f"mill-wall {e.code}: {_http.REDIRECT_REFUSED}") from e
        low = err.lower()
        if owner and key and ("spoof" in low or "bad token" in low or "desk live" in low):
            raise CoordError(f"token/desk mismatch for {owner}") from e
        raise CoordError(f"mill-wall {e.code}: {err}") from e
    except urllib.error.URLError as e:
        raise CoordError(f"mill-wall unreachable: {e}") from e
    try:
        row = json.loads(raw)
    except json.JSONDecodeError as e:
        raise CoordError("mill-wall bad json") from e
    if canonical_command(command) == "join" and isinstance(row, dict):
        tok = str(row.get("token") or "")
        who = slug(str(row.get("owner") or owner))
        if tok and who:
            try:
                _http.write_session_token(who, tok, desk_id=row.get("desk_id"))
                _http.write_active_desk(who)
            except (OSError, ValueError):
                pass
    return row

def warn_wall_version(server: str) -> None:
    """Join keeps going. stderr only, so the JSON reply stays machine-readable."""
    from agent_coord.install.packver import package_version

    wall = (server or "").strip()
    client = package_version()
    if wall and wall != client:
        print(f"warning: mill client {client} != wall {wall}", file=sys.stderr, flush=True)
