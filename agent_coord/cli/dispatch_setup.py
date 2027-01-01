"""mill help, briefing, init, update, install, uninstall and wall.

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


def run_setup_commands(args, p):
    """Run these commands. Returns the exit code, or None when args.cmd is not one of them."""
    if args.cmd == "help":
        from agent_coord.install.office import help_text

        text = help_text(getattr(args, "command", "") or "")
        if text.startswith("mill help: no such topic"):
            _cli().sys.stderr.write(text)
            return 2
        _cli().sys.stdout.write(text)
        if not text.endswith("\n"):
            _cli().sys.stdout.write("\n")
        return 0

    if args.cmd == "briefing":
        from agent_coord.install.office import briefing_text

        text = briefing_text(getattr(args, "kind", "") or "")
        _cli().sys.stdout.write(text)
        if not text.endswith("\n"):
            _cli().sys.stdout.write("\n")
        return 0
    if args.cmd == "init":
        from pathlib import Path

        from agent_coord.install.office import gather, init_office

        data = gather(
            host=args.host,
            port=args.port,
            user=args.user,
            password=args.password,
            database=args.database,
            node=args.node,
            dashboard_bind=args.dashboard_bind,
            dashboard_port=args.dashboard_port,
            lan=args.lan,
            prompt=not args.yes,
        )
        result = init_office(data, path=Path(args.config_path) if args.config_path else None)
        _cli()._print_install(args, result)
        return 0
    if args.cmd == "update":
        from agent_coord.install import run_update

        result = run_update(apply=not bool(getattr(args, "dry_run", False)))
        _cli()._print(result)
        return 0 if result.get("ok") else 1
    if args.cmd == "install" and args.role == "sql":
        # #614: the book's SQL against this pack. --apply runs ensure on the configured book.
        from agent_coord.install.migrate import install_sql
        from agent_coord.server.records.db import connect

        try:
            cn = connect()
        except Exception as exc:
            # Card 1580: a client box has no book; one clean line, not a driver traceback.
            why = " ".join(str(exc).split())[:200] or type(exc).__name__
            _cli()._print(
                {
                    "ok": False,
                    "error": "install sql: no office book reachable from this machine (%s)" % why,
                    "next": ["install sql is a host command; run it on the office host"],
                }
            )
            return 1
        try:
            result = install_sql(cn, apply=bool(args.apply), dry_run=bool(getattr(args, "dry_run", False)))
        finally:
            cn.close()
        _cli()._print(result)
        return 0 if result.get("ok") else 1
    if args.cmd == "install" and args.role == "glance-tap":
        from agent_coord.install.glance_tap import configure_cli

        result = configure_cli(
            taps=list(args.tap or []),
            dest=args.dest or "",
            generate=args.generate,
        )
        _cli()._print(result)
        return 0 if result.get("ok") else 1
    if args.cmd == "install":
        from pathlib import Path

        from agent_coord.install import write_role

        if bool(getattr(args, "mill_agent", False)):
            import os as _os

            _os.environ["MILL_AGENT"] = "1"
        want_lan = bool(getattr(args, "lan_only", False))
        want_public = bool(getattr(args, "lan_only_off", False))
        if want_lan and want_public:
            _cli()._print({
                "ok": False,
                "error": "--public and --lan-only are mutually exclusive",
                "mutated": False,
            })
            return 1
        lan_only = True if want_lan else (False if want_public else None)
        result = write_role(
            args.role,
            dest=Path(args.dest) if args.dest else None,
            http=args.http,
            apply=args.apply,
            dry_run=bool(getattr(args, "dry_run", False)),
            agent=bool(getattr(args, "mill_agent", False)),
            bind=args.dashboard_bind,
            port=args.port,
            book=getattr(args, "book", "mysql"),
            provider=getattr(args, "provider", "self"),
            lan_only=lan_only,
            public=want_public,
        )
        _cli()._print_install(args, result)
        return 0 if result.get("ok") else 1
    if args.cmd == "uninstall":
        from agent_coord.install import uninstall

        if bool(getattr(args, "mill_agent", False)):
            import os as _os

            _os.environ["MILL_AGENT"] = "1"
        apply = bool(getattr(args, "apply", False))
        dry_run = bool(getattr(args, "dry_run", False))
        if dry_run and apply:
            _cli()._print({
                "ok": False,
                "dry_run": True,
                "mutated": False,
                "warnings": ["--dry-run and --apply are mutually exclusive"],
            })
            return 1
        result = uninstall(
            apply=apply and not dry_run,
            dest=bool(getattr(args, "dest", False)),
            packages=bool(getattr(args, "packages", False)),
        )
        if bool(getattr(args, "as_json", False)):
            _cli()._print(result)
        else:
            from agent_coord.install import format_uninstall_lines

            print("\n".join(format_uninstall_lines(result)))
        return 0 if result.get("ok") else 1
    if args.cmd == "wall":
        from agent_coord.server.records.driver import ensure_c_path

        ensure_c_path()  # C driver by default; restarts once on the OpenSSL clash (F34)
        from agent_coord.config import settings
        from agent_coord.lib.observe import parse_roots
        from agent_coord.server.asgi import run_uvicorn

        s = settings()
        host = args.bind or s["dashboard_bind"]
        port = int(s["dashboard_port"] if args.port is None else args.port)
        from agent_coord.server.hc_shadow.config import apply_classifier_mode

        apply_classifier_mode(getattr(args, "classifier_mode", "shadow"))
        run_uvicorn(
            host,
            port,
            parse_roots(args.roots or None),
            api_only=bool(getattr(args, "api_only", False)),
        )
        return 0
        print("mill watch: list|add|rm", file=_cli().sys.stderr, flush=True)
        return 1
    return None
