"""mill CLI entry: main checks the checkout version line, refuses the
removed leftover commands, builds the parser and runs the command.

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


def main(argv: list[str] | None = None) -> int:
    raw = list(_cli().sys.argv[1:] if argv is None else argv)
    from agent_coord.install.packver import checkout_dist_line

    mismatch = checkout_dist_line()
    if mismatch:
        print(mismatch, file=_cli().sys.stderr, flush=True)
    commands = [a for a in raw if not a.startswith("-")]
    if commands and commands[0] in ("leftover", "leftover-done"):
        print(
            _cli().json.dumps(
                {
                    "ok": False,
                    "error": (
                        "unknown command %s; mill help lists every command" % commands[0]
                    ),
                }
            ),
            flush=True,
        )
        return 2

    p = _cli()._build_parser()
    try:
        from agent_coord.cli.telemetry import identify

        identify(p, raw)
    except Exception:
        pass
    return _cli()._run_parsed(p, argv)


try:
    from agent_coord.cli.telemetry import recorded as _recorded

    main = _recorded(main)  # type: ignore[assignment]
except Exception:
    pass
