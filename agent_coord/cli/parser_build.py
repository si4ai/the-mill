"""mill CLI parser: _build_parser builds the top parser and calls one
add_*_parsers function per group of subcommands, in the former order.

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


def _build_parser() -> MillArgumentParser:
    p = _cli().MillArgumentParser(
        prog="mill",
        description="The mill office. mill join then mill connect. mill send inbox todo hold. Humans: Wall.",
    )
    p.add_argument(
        "-V",
        "--version",
        action="store_true",
        help="print the-mill version; a build that is not a release adds +g<commit> when known",
    )
    p.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="debug: print POST /mill/v1 and /ws frames (PING too)",
    )
    p.add_argument(
        "--raw",
        action="store_true",
        help="desk commands: print lean result (old unwrap) instead of full ok/mill/id/result/sync envelope",
    )
    p.add_argument(
        "--format",
        dest="output_format",
        choices=("md", "json"),
        default=None,
        help="output format: md (compact markdown) or json (default: json; scripts should pass --json)",
    )
    p.add_argument(
        "--md",
        dest="flag_md",
        action="store_true",
        default=False,
        help="shorthand for --format md",
    )
    p.add_argument(
        "--json",
        dest="flag_json",
        action="store_true",
        default=False,
        help="shorthand for --format json",
    )
    sub = p.add_subparsers(dest="cmd", required=False, metavar="COMMAND")



    _cli().add_help_init_parsers(sub)
    _cli().add_hold_mail_parsers(sub)
    _cli().add_inbox_score_parsers(sub)
    _cli().add_install_connect_parsers(sub)
    _cli().add_names_members_parsers(sub)
    _cli().add_todo_parsers(sub)
    _cli().add_invite_join_parsers(sub)

    sub._choices_actions = [
        a
        for a in sub._choices_actions
        if getattr(a, "help", None) not in (_cli().argparse.SUPPRESS, "==SUPPRESS==")
    ]
    _cli()._attach_office_help(p)
    _cli()._no_abbrev(p)
    _cli()._yes_everywhere(p)
    _cli()._format_everywhere(p)
    _cli()._sender_desk_everywhere(p)
    return p
