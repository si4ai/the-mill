"""mill pair and mill route.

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


def run_pair_route(args, p):
    """Run these commands. Returns the exit code, or None when args.cmd is not one of them."""
    if args.cmd == "pair":
        from agent_coord.client.seat.pair import run_pair

        return run_pair(args)
    if args.cmd == "route":
        import shlex

        from agent_coord.client.route_chain import add_route, list_lines, rm_route, route_path

        from agent_coord.client.tokens import resolve_desk_owner
        from agent_coord.client.ws import wait_for_sitting_desk

        # Like the RPC commands: wait for a connect started just before in this shell (#358).
        owner = resolve_desk_owner("") or wait_for_sitting_desk()
        if not owner:
            print("mill route: mill connect DESK first", file=_cli().sys.stderr, flush=True)
            return 1
        subc = getattr(args, "route_cmd", "") or ""
        if subc == "list":
            lines = list_lines(owner)
            for line in lines:
                print(line, flush=True)
            _cli()._print({"ok": True, "desk": owner, "path": str(route_path(owner)), "routes": lines})
            return 0
        if subc == "add":
            key = str(args.key or "").strip()
            if not key:
                print("route add: key required", file=_cli().sys.stderr, flush=True)
                return 1
            argv = list(getattr(args, "argv", None) or [])
            if argv and argv[0] == "--":
                argv = argv[1:]
            # REMAINDER may keep leading --
            while argv and argv[0] == "--":
                argv = argv[1:]
            val = (__import__('subprocess').list2cmdline(argv) if _cli().os.name == 'nt' else shlex.join(argv))
            if not argv:
                val = ""
            path = add_route(owner, key, val)
            _cli()._print({"ok": True, "desk": owner, "key": key, "argv": val, "path": str(path)})
            return 0
        if subc == "rm":
            key = str(args.key or "").strip()
            try:
                path = rm_route(owner, key)
            except KeyError:
                _cli()._print_err({"ok": False, "error": f"no route {key!r}; list routes: mill route list", "desk": owner})
                return 1
            _cli()._print({"ok": True, "desk": owner, "removed": key, "path": str(path)})
            return 0
        print("mill route: list|add|rm", file=_cli().sys.stderr, flush=True)
        return 1
    return None
