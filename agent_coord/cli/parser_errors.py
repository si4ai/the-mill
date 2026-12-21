"""mill CLI argument parsing and its error lines: normalize_seat_argv,
MillArgumentParser, the see-help and unknown-command lines, the leaf parser
lookup, --office on every help page, and the bare --generate count action.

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


def normalize_seat_argv(argv: list[str]) -> list[str]:
    """`--seat -value` becomes `--seat=-value` so a leading dash is the value (#145)."""
    out: list[str] = []
    i = 0
    while i < len(argv):
        item = argv[i]
        nxt = argv[i + 1] if i + 1 < len(argv) else ""
        if item == "--seat" and nxt.startswith("-") and not nxt.startswith("--"):
            out.append("--seat=" + nxt)
            i += 2
            continue
        out.append(item)
        i += 1
    return out


BODY_FILE_FIX = "write the body to a UTF-8 file and pass --body-file PATH (a body in the command line is not read)"
_BODY_COMMANDS = ("reply", "send")


class MillArgumentParser(_cli().argparse.ArgumentParser):
    _command = ""

    def parse_known_args(self, args=None, namespace=None):
        words = list(_cli().sys.argv[1:] if args is None else args)
        self._command = next((w for w in words if not str(w).startswith("-")), "")
        return super().parse_known_args(args, namespace)

    def parse_args(self, args=None, namespace=None):
        # A subparser returns flags it does not know, and the top parser then
        # reports them with the top-level usage (card 736). Name the subcommand.
        ns, unknown = self.parse_known_args(args, namespace)
        if unknown:
            message = "unrecognized arguments: %s" % " ".join(str(u) for u in unknown)
            cmd = str(getattr(ns, "cmd", "") or "")
            if cmd in _cli()._BODY_COMMANDS and _cli().BODY_FILE_FIX not in message:
                message = message + "; " + _cli().BODY_FILE_FIX
            if cmd:
                _cli()._leaf_parser(self, ns).error(message)
            self.error(message)
        return ns

    def error(self, message: str) -> None:
        if "--seat" in message and "expected one argument" in message:
            message = message + "; if the value starts with '-', use --seat=VALUE"
        elif "required: --body-file" in message or (
            "unrecognized arguments" in message and self._command in _cli()._BODY_COMMANDS
        ):
            # #638: one line that names the fix, not just the missing flag.
            message = message + "; " + _cli().BODY_FILE_FIX
        if message.startswith("argument COMMAND:") and "invalid choice:" in message:
            self.exit(2, _cli()._unknown_command_line(self, message))
        see = _cli()._see_help(self)
        if see and "unrecognized arguments" in message and see not in message:
            message = message + "\n" + see
        super().error(message)


def _see_help(parser: argparse.ArgumentParser) -> str:
    """The help command for this parser: `see: mill help todo`."""
    parts = str(getattr(parser, "prog", "") or "").split()
    if len(parts) >= 2 and parts[0] == "mill":
        return "see: mill help %s" % parts[1]
    return ""


def _unknown_command_line(parser: argparse.ArgumentParser, message: str) -> str:
    """One line for a bad top-level command. No list of every command (card 736)."""
    import difflib
    import re

    found = re.search(r"invalid choice: '([^']*)'", message)
    bad = found.group(1) if found else ""
    names: list[str] = []
    for act in parser._actions:
        if isinstance(act, _cli().argparse._SubParsersAction):
            names.extend(act.choices.keys())
    close = difflib.get_close_matches(bad, names, n=1, cutoff=0.6)
    if close:
        return (
            "unknown command '%s'; did you mean %s? (mill help lists every command)\n"
            % (bad, close[0])
        )
    return "unknown command '%s' (mill help lists every command)\n" % bad


def _leaf_parser(parser: argparse.ArgumentParser, ns: argparse.Namespace):
    """the subparser the namespace selected, walking each command level."""
    seen: set[int] = set()
    while id(parser) not in seen:
        seen.add(id(parser))
        nxt = None
        for act in parser._actions:
            if isinstance(act, _cli().argparse._SubParsersAction):
                name = getattr(ns, act.dest, None)
                if name in act.choices:
                    nxt = act.choices[name]
                    break
        if nxt is None:
            return parser
        parser = nxt
    return parser


def _attach_office_help(parser: argparse.ArgumentParser) -> None:
    """Put --office on every -h. pull_office_flag still reads the value (#158)."""
    parser.add_argument(
        "--office",
        default="",
        metavar="ALIAS",
        help="office alias; place it before or after the command",
    )
    for action in parser._actions:
        if isinstance(action, _cli().argparse._SubParsersAction):
            for child in action.choices.values():
                _cli()._attach_office_help(child)


class _GenerateCount(_cli().argparse.Action):
    """Bare --generate asks; --generate 6 keeps that count."""

    def __call__(self, parser, namespace, values, option_string=None):
        if values is None:
            setattr(namespace, self.dest, "ask")
            return
        try:
            count = int(values)
        except (TypeError, ValueError):
            parser.error("digit count must be a number")
        setattr(namespace, self.dest, count)
