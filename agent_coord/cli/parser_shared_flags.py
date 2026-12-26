"""Flags added to every mill command after the parser is built: --desk
(sender desk), --yes, whole flags only (no abbreviation), and the named
subparser lookup.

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


_NO_SENDER_DESK = {
    "help",
    "briefing",
    "init",
    "update",
    "install",
    "uninstall",
    "wall",
    "connect",
    "connect-wait",
    "wall-check",
    "score-add",
    "score-tick",
    "wall-src",
    "invite",
    "local",
    "status",
    "join",
    "version",
    "route",
}


def _sender_desk_everywhere(parser: argparse.ArgumentParser) -> None:
    """--desk names the seat a command borrows when this shell has no connect."""
    prog = getattr(parser, "prog", "") or ""
    parts = set(prog.split())
    has_sub = any(isinstance(a, _cli().argparse._SubParsersAction) for a in parser._actions)
    if (
        not has_sub
        and parts.isdisjoint(_cli()._NO_SENDER_DESK)
        and "--desk" not in parser._option_string_actions
        and prog != "mill"
    ):
        parser.add_argument(
            "--desk",
            dest="sender_desk",
            default="",
            help=(
                "desk whose seat this command borrows when this shell has no mill connect "
                "(who you act as; to list another desk's runs use --who DESK)"
                if "connected" in parts
                else "desk to speak as when this shell has no mill connect"
            ),
        )
    for act in parser._actions:
        if isinstance(act, _cli().argparse._SubParsersAction):
            for child in act.choices.values():
                _cli()._sender_desk_everywhere(child)


def _yes_everywhere(parser: argparse.ArgumentParser, top: bool = True) -> None:
    """Every command takes --yes (0.7.x): it skips a prompt, or is a no-op where none exists."""
    for act in parser._actions:
        if isinstance(act, _cli().argparse._SubParsersAction):
            for child in act.choices.values():
                has_sub = any(isinstance(a, _cli().argparse._SubParsersAction) for a in child._actions)
                if not has_sub and "--yes" not in child._option_string_actions:
                    child.add_argument(
                        "--yes", action="store_true", help="skip any prompt (this command has none)"
                    )
                _cli()._yes_everywhere(child, top=False)


def _format_everywhere(parser: argparse.ArgumentParser) -> None:
    """Every leaf command accepts --format md|json, --md, and --json (card 1664)."""
    for act in parser._actions:
        if isinstance(act, _cli().argparse._SubParsersAction):
            for child in act.choices.values():
                has_sub = any(isinstance(a, _cli().argparse._SubParsersAction) for a in child._actions)
                if not has_sub:
                    if "--format" not in child._option_string_actions:
                        child.add_argument(
                            "--format",
                            dest="output_format",
                            choices=("md", "json"),
                            default=_cli().argparse.SUPPRESS,
                            help="output format: md (compact markdown) or json (default: json)",
                        )
                    if "--md" not in child._option_string_actions:
                        child.add_argument(
                            "--md",
                            dest="flag_md",
                            action="store_true",
                            default=_cli().argparse.SUPPRESS,
                            help="shorthand for --format md",
                        )
                    if "--json" not in child._option_string_actions:
                        child.add_argument(
                            "--json",
                            dest="flag_json",
                            action="store_true",
                            default=_cli().argparse.SUPPRESS,
                            help="shorthand for --format json",
                        )
                _cli()._format_everywhere(child)


def _no_abbrev(parser: argparse.ArgumentParser) -> None:
    """Whole flags only (#254): a removed flag must not resolve as a prefix of a kept one.

    0.7.0: a positional stored as project is shown as roster (one name type).
    """
    parser.allow_abbrev = False
    for act in parser._actions:
        if not act.option_strings and act.dest == "project" and act.metavar is None:
            act.metavar = "roster"
        if isinstance(act, _cli().argparse._SubParsersAction):
            for child in act.choices.values():
                _cli()._no_abbrev(child)


def _subparser(p: argparse.ArgumentParser, name: str) -> argparse.ArgumentParser:
    """The named command's parser, found on the built parser."""
    for act in p._actions:
        if isinstance(act, _cli().argparse._SubParsersAction) and name in act.choices:
            return act.choices[name]
    raise KeyError(name)
