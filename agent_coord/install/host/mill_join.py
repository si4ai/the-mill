"""Mill join from a wall URL: installed skill text, join home, mill_join.

Split out of agent_coord/install/host.py with no behavior change.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import socket
import subprocess
import sys
import sysconfig
import tempfile
import time
from pathlib import Path
from typing import Any

from agent_coord.config import DEFAULTS, config_path, settings

_OWNER_DICT: dict | None = None


class _OwnerView:
    """Attribute access to one host module's namespace dict."""

    __slots__ = ("_ns",)

    def __init__(self, ns: dict) -> None:
        object.__setattr__(self, "_ns", ns)

    def __getattr__(self, name: str):
        try:
            return self._ns[name]
        except KeyError:
            raise AttributeError(name) from None


def _host():
    """The host module these names belong to, looked up per call.

    Every name that lived at the top of the former host.py is read through
    it, so a test or caller that patches or replaces agent_coord.install.host.<name>
    is seen here exactly as when the code lived in host.py. The namespace dict
    is used, so a copy of the package __init__ loaded from __file__ under
    another module name still resolves to its own state.
    """
    ns = _OWNER_DICT
    if ns is None:
        import sys

        ns = sys.modules["agent_coord.install.host"].__dict__
    return _OwnerView(ns)


def installed_skill_md() -> str:
    """Installed pack skill.md path. The file body is not returned."""
    from agent_coord.install.office import mill_root

    try:
        path = mill_root() / "docs" / "protocol" / "skill.md"
    except FileNotFoundError:
        return ""
    return str(path) if path.is_file() else ""


def _join_home(dest: Path | None) -> Path:
    path = dest or config_path()
    return path.parent if path.suffix == ".toml" else path


def mill_join(
    host: str,
    *,
    node: str | None = None,
    dest: Path | None = None,
    ca_pem: str = "",
    seat: str = "",
    desk: str = "",
) -> dict:
    """Point this machine at a Wall, trust its CA, and store a session token when possible.

    Invite validation is against the *target Wall* (not the local door/db).
    """
    from agent_coord.config import load_file, save_config
    from agent_coord.client.http import ca_fp_on_url, invite_on_url, seat_on_url

    h = _host().host_from_wall_url(host) or (host or "").strip()
    if not h:
        from agent_coord.server.netbind import preferred_office_host

        h = preferred_office_host()
    mill_url = f"https://{h}" if h and not h.startswith("http") else (h if h.startswith("http") else "")
    if mill_url.startswith("http://"):
        mill_url = "https://" + mill_url[len("http://") :]
    if h.startswith("http"):
        h = _host().host_from_wall_url(h)
    invite_tok = invite_on_url(host)
    seat_tok = (seat or "").strip() or ("" if invite_tok else seat_on_url(host))
    expect_fp = ca_fp_on_url(host)
    path = dest or config_path()
    home = _host()._join_home(path)
    ca_dest = home / "ssl" / "ca.crt"
    if (ca_pem or "").strip():
        from agent_coord.client.http import materialize_mill_ca

        # --ca is already trusted material; do not send invite over the network first.
        ca = materialize_mill_ca(ca_pem, dest=ca_dest)
        if ca is None:
            return {
                "ok": False,
                "mill_url": mill_url,
                "ca": "",
                "trust": ["mill CA PEM from the mint was not a certificate"],
                "note": "join failed: the --ca file is not a CA PEM. Next: mill join --link-file PATH",
            }
        if expect_fp:
            from agent_coord.client.http import ca_fingerprint, parse_mill_ca_pem

            pem = parse_mill_ca_pem(ca.read_text(encoding="utf-8")) or ""
            if ca_fingerprint(pem).lower() != expect_fp.lower():
                try:
                    ca.unlink()
                except OSError:
                    pass
                return {
                    "ok": False,
                    "mill_url": mill_url,
                    "ca": "",
                    "trust": ["CA fingerprint mismatch"],
                    "note": "join failed: the --ca fingerprint does not match the ca= pin on the URL. Next: mill join --link-file PATH",
                }
    else:
        from agent_coord.client.http import fetch_mill_ca

        ca = fetch_mill_ca(
            mill_url if not expect_fp else host,
            dest=ca_dest,
            invite=invite_tok or seat_tok,
            expect_fp=expect_fp,
        )
    if ca is None:
        note = (
            "join failed: the wall did not serve a valid CA PEM at /api/ca.crt or /ca.crt"
            " (or ca= fingerprint mismatched). Nothing written. Fix URL/network/TLS/pin, then retry."
            " Pass a CA PEM to the join helper, or the base64 of that PEM. Next: mill join --link-file PATH"
        )
        return {
            "ok": False,
            "mill_url": mill_url,
            "ca": "",
            "trust": ["wall unreachable or CA not trusted"],
            "note": note,
        }
    trust = ["received mill CA"]
    data = dict(load_file(path))
    data["mill_url"] = mill_url
    if node:
        data["node"] = node
    save_config(data, path)
    if invite_tok:
        from agent_coord.client.offices import write_legacy_invite

        write_legacy_invite(invite_tok, dest=home)
    who = (desk or "").strip()
    from agent_coord.client.offices import project_on_url
    from agent_coord.const import CONST_OFFICE

    seat_project = project_on_url(host)
    if seat_project == CONST_OFFICE:
        seat_project = ""
    if who and seat_tok:
        from agent_coord.client.tokens import write_session_token

        try:
            write_session_token(who, seat_tok, dest=home)
        except (OSError, ValueError) as exc:
            return {
                "ok": False,
                "mill_url": mill_url,
                "ca": str(ca),
                "trust": trust,
                "error": "seat token was not stored",
                "note": str(exc),
            }
        # Seat-form join (url, desk, seat, ca) often has no project= on the
        # URL. Ask the Wall: join with Office placeholder returns the seat project (#252).
        if not seat_project:
            try:
                from agent_coord.client.http import mill_http_call

                row = mill_http_call(
                    {
                        "verb": "join",
                        "cmd": "join",
                        "project": CONST_OFFICE,
                        "owner": who,
                        "token": seat_tok,
                    }
                )
            except Exception:
                row = None
            if isinstance(row, dict):
                gid = str(row.get("group_id") or row.get("project") or "").strip()
                if gid == CONST_OFFICE:
                    gid = ""
                if gid:
                    seat_project = gid
    elif invite_tok:
        # Invite join: mint a session token against the *remote* Wall (closes #510).
        if not who:
            next_cmd = "mill join --link-file PATH"
            return {
                "ok": False,
                "mill_url": mill_url,
                "ca": str(ca),
                "trust": trust,
                "invite": True,
                "error": "invite join needs a desk name to mint a session token",
                "next": [next_cmd],
                "note": f"CA trusted. Re-run with a seat welcome link so connect works: {next_cmd}",
            }
        try:
            from agent_coord.client.http import mill_http_call

            row = mill_http_call(
                {
                    "verb": "join",
                    "cmd": "join",
                    "project": seat_project or CONST_OFFICE,
                    "owner": who,
                }
            )
        except Exception as exc:
            next_cmd = "mill join --link-file PATH"
            return {
                "ok": False,
                "mill_url": mill_url,
                "ca": str(ca),
                "trust": trust,
                "invite": True,
                "error": f"remote Wall join failed: {exc}",
                "next": [next_cmd],
                "note": (
                    "CA trusted but session token was not minted against the Wall. "
                    f"Fix network/invite, then: {next_cmd}"
                ),
            }
        tok = ""
        if isinstance(row, dict):
            tok = str(row.get("token") or "").strip()
            gid = str(row.get("group_id") or row.get("project") or "").strip()
            if gid == CONST_OFFICE:
                gid = ""
            if gid:
                seat_project = gid
        if not tok:
            next_cmd = "mill join --link-file PATH"
            return {
                "ok": False,
                "mill_url": mill_url,
                "ca": str(ca),
                "trust": trust,
                "invite": True,
                "error": "remote Wall join returned no session token",
                "next": [next_cmd],
                "note": f"CA trusted; Wall did not return a token. Retry: {next_cmd}",
            }
        # mill_http_call already writes the session token when join succeeds; ensure dest home.
        from agent_coord.client.tokens import read_session_token, write_session_token

        stored = ""
        try:
            stored = (read_session_token(who, dest=home) or "").strip()
        except ValueError:
            stored = ""
        if stored != tok:
            try:
                write_session_token(who, tok, dest=home, desk_id=(row or {}).get("desk_id"))
            except (OSError, ValueError) as exc:
                return {
                    "ok": False,
                    "mill_url": mill_url,
                    "ca": str(ca),
                    "trust": trust,
                    "error": "session token was not stored",
                    "note": str(exc),
                }
        trust.append("session token stored for desk")
    skill = _host().installed_skill_md()
    note = (
        "mill here issues the access token. Received the mill CA. "
        "It was not installed in the OS trust store."
    )
    if skill:
        note = note + " skill " + skill
    from agent_coord.client.offices import current_host_key, current_office, next_connect_line, write_seat_project

    office = current_office(dest=home) or ""
    missed = ""
    if who and seat_project and office:
        host_key = current_host_key(dest=home)
        if host_key:
            try:
                write_seat_project(who, seat_project, host=host_key, dest=home)
            except (OSError, ValueError) as exc:
                missed = " seat project was not stored: " + str(exc)
    if missed:
        note = note + missed
    line = next_connect_line(office, seat_project, who)
    out = {
        "ok": True,
        "config": str(path),
        "mill_url": mill_url,
        "ca": str(ca),
        "trust": trust,
        "skill": skill,
        "note": note,
        "desk": who or None,
        "project": seat_project or None,
    }
    if line:
        out["next"] = line
    return out
