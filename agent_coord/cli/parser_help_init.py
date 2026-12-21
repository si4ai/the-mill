"""mill briefing, help and init subparsers.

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


def add_help_init_parsers(sub) -> None:
    """Register these subparsers on the top-level subparsers action."""
    br = sub.add_parser(
        "briefing",
        help="print bootstrap / join / human / usecases / commands / skill / connect / spawn / howto-ai / improve",
    )
    br.add_argument(
        "kind",
        nargs="?",
        default="",
        help="join / connect / skill / ...  (omit = list kinds). mill briefing is local printout.",
    )
    hp = sub.add_parser("help", help="mill CLI for desks (docs/protocol/cli-desk.md); mill help COMMAND = one command")
    hp.add_argument("command", nargs="?", default="", help="optional command (join, inbox, send, ...)")

    ini = sub.add_parser(
        "init",
        help="stand up the office (database, sql/, config). Does not mint a session token",
    )
    ini.add_argument("--yes", action="store_true", help="no prompts; flags and defaults")
    ini.add_argument("--host")
    ini.add_argument("--port", type=int)
    ini.add_argument("--user")
    ini.add_argument("--password")
    ini.add_argument("--database")
    ini.add_argument("--node")
    ini.add_argument("--bind", dest="dashboard_bind", help="dashboard bind (default 127.0.0.1)")
    ini.add_argument("--dashboard-port", type=int)
    ini.add_argument("--lan", action="store_true", help="dashboard on 0.0.0.0 for the office LAN")
    ini.add_argument("--config", dest="config_path", default="", help="config path")
    _cli()._link_flags(ini)
