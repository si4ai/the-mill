"""mill connect and mill connect-wait.

Split out of agent_coord/__main__.py with no behavior change.
"""
from __future__ import annotations

import argparse
import json
import os
import sys


_OWNER_DICT: dict | None = globals().get("_OWNER_DICT")


class _OwnerView:
    """Attribute access to one __main__ module namespace dict."""

    __slots__ = ("_ns",)

    def __init__(self, ns: dict) -> None:
        object.__setattr__(self, "_ns", ns)

    def __getattr__(self, name: str):
        try:
            return self._ns[name]
        except KeyError:
            raise AttributeError(name) from None


def _cli():
    """The agent_coord.__main__ module these names belong to, looked up per call.

    Every name that lived at the top of the former agent_coord/__main__.py is
    read through it, so an import or a patch of agent_coord.__main__.<name> is
    seen here exactly as when the code lived in __main__.py. Under
    "python -m agent_coord" the running module is named __main__; it binds its
    own namespace dict when it loads this part.
    """
    ns = _OWNER_DICT
    if ns is None:
        import sys

        mod = sys.modules.get("agent_coord.__main__") or sys.modules["__main__"]
        ns = mod.__dict__
    return _OwnerView(ns)


def run_connect(args, p):
    """Run these commands. Returns the exit code, or None when args.cmd is not one of them."""
    if args.cmd == "connect-wait":
        args.cmd = "connect"
        args.foreground = True
    if args.cmd == "connect":
        from agent_coord.client.offices import (
            current_office,
            looks_like_host,
            write_global_active,
        )
        from agent_coord.client.http import mill_here_over_http, mill_url

        project = str(getattr(args, "project", "") or "").strip()
        desk = str(getattr(args, "desk", "") or "").strip()
        for word in (project, desk):
            if word and looks_like_host(word):
                # The wall is chosen at join under --office, never per connect.
                print(
                    f"mill connect: {word[:64]!r} looks like a host; "
                    "name the wall with --office ALIAS (set at mill join)",
                    file=_cli().sys.stderr,
                    flush=True,
                )
                return 2
        _off = current_office()
        if _off:
            try:
                write_global_active(_off)
            except ValueError as exc:
                print(str(exc), file=_cli().sys.stderr, flush=True)
                _cli()._note_connect_exit(desk or project, str(exc))
                return 1

        # One positional used to bind as project and then report desk required (#250).
        if not desk and project:
            desk = project
            project = ""
            args.desk = desk
            args.project = ""

        # #489: shared config.toml node= must not linger across desks
        try:
            from agent_coord.config import clear_shared_node_if_owner

            clear_shared_node_if_owner(desk)
        except Exception:
            pass
        if not mill_url():
            print("mill join https://<wall>/ first (mill CLI is mill-wall-only)", file=_cli().sys.stderr, flush=True)
            return 1
        if not desk:
            return _cli()._connect_json_error("mill connect: desk required", "")
        from agent_coord.client.tokens import read_session_token
        from agent_coord.helpers.ident import desk_name as _desk_name

        _who = _desk_name(desk)
        if _who and not read_session_token(_who).strip():
            # #281: no seat here. One line for a roster or an unknown name alike;
            # no server lookup, so the refusal never tells which names exist.
            line = _cli().seatless_connect_line(_who)
            print(line, file=_cli().sys.stderr, flush=True)
            # Card 742: sibling commands in this shell should name the seat error,
            # not only "no sitting mill connect".
            try:
                from agent_coord.client.ws import write_connect_fail

                write_connect_fail(_who, line)
            except Exception:
                pass
            return 2
        if not project:
            # 0.7.x: no roster named = the Office roster; a named roster overrides it.
            from agent_coord.const import CONST_OFFICE

            project = CONST_OFFICE
            args.project = project
        args.desk = desk
        # Card 1030: connect-wait has no stderr banner (PowerShell native error).
        if not bool(getattr(args, "foreground", False)):
            print(
                "mill connect: %s on roster %s; connecting (a ready line follows)" % (desk, project),
                file=_cli().sys.stderr,
                flush=True,
            )
        return mill_here_over_http(args)
    return None
