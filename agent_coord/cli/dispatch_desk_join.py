"""mill invite, status, local, the desk commands sent to the office, and
mill join.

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


def run_desk_commands(args, p, host_cmds, mill_http_from_args, mill_url, _settings):
    """Run invite, status, local, every desk command sent to the office, and join."""
    if args.cmd == "invite":
        return _cli()._invite_cmd(args)
    if args.cmd == "status":
        from agent_coord.client.tw.run_ipc import report_status

        return report_status()
    if args.cmd == "local":
        from agent_coord.client.offices import local_servers

        rows = local_servers()
        if not rows:
            print("no office aliases", flush=True)
            return 0
        for row in rows:
            aliases = ", ".join(row["aliases"])
            mark = "  active" if row["active"] else ""
            print(f"{row['host']}  {aliases}{mark}", flush=True)
        return 0
    if args.cmd not in host_cmds:
        if not (mill_url() or str(_settings().get("mill_url") or "").strip()):
            print("mill join https://<wall>/ first (mill CLI is mill-wall-only)", file=_cli().sys.stderr, flush=True)
            return 1
        try:
            batch = list(getattr(args, "batch_desks", None) or [])
            if len(batch) > 1:
                rc = 0
                for one in batch:
                    args.desk = one
                    rc = max(rc, mill_http_from_args(args))
                return rc
            return mill_http_from_args(args)
        except _cli().CoordError as e:
            from agent_coord.client.fail_out import emit_failure

            emit_failure(e, args=args)
            return 1
    if args.cmd == "join":
        from agent_coord.client.offices import (
            alias_from_link,
            cli_office,
            current_office,
            join_office,
            next_connect_line,
        )

        from agent_coord.client import wake_cli as _wake
        from agent_coord.client.offices import LINK_ON_ARGV, looks_like_link, read_link

        desk_arg = (getattr(args, "link", None) or "").strip()
        link_file = str(getattr(args, "link_file", "") or "").strip()
        link_stdin = bool(getattr(args, "link_stdin", False))
        if looks_like_link(desk_arg):
            # #620: the link holds the seat secret. Refuse it on argv; never echo it.
            print(LINK_ON_ARGV, file=_cli().sys.stderr, flush=True)
            return 2
        if link_file and link_stdin:
            print("join: pick one: --link-file PATH or --link-stdin", file=_cli().sys.stderr, flush=True)
            return 2
        if (link_file or link_stdin) and desk_arg:
            print(
                "join: either a welcome link (--link-file / --link-stdin) or a seated DESK, not both",
                file=_cli().sys.stderr,
                flush=True,
            )
            return 2
        if link_stdin and getattr(args, "webhook_key_stdin", False):
            print(
                "join: stdin carries one value: the link (--link-stdin) or the key (--webhook-key-stdin); "
                "put the other in a file",
                file=_cli().sys.stderr,
                flush=True,
            )
            return 2
        try:
            _deliv = _wake.delivery_body(args)
        except _cli().CoordError as e:
            print(str(e), file=_cli().sys.stderr, flush=True)
            return 2
        if desk_arg and _deliv is not None:
            # #618: `mill join DESK --webhook-...` or `--websocket`: a desk seated on this
            # machine changes its own delivery with no new link; its seat token is the auth.
            return _wake.run_seated(desk_arg, _deliv)
        # `mill join join ...` used to ignore the extra word and exit 0 (#157).
        if desk_arg.lower() in ("join", "mill"):
            _cli()._print_err(
                {
                    "ok": False,
                    "error": (
                        "mill join: drop the extra join word; "
                        "pass the seat welcome link with --link-file PATH"
                    ),
                }
            )
            return 1
        if desk_arg:
            print(
                f"join: {desk_arg[:64]} changes a seated desk's delivery: add --webhook-url-file and "
                "--webhook-key-file, or --websocket; a new seat joins with --link-file PATH",
                file=_cli().sys.stderr,
                flush=True,
            )
            return 1
        if not (link_file or link_stdin):
            print(
                "join: need a seat welcome link: mill join --link-file PATH (the file mill invite wrote), "
                "or mill join --link-stdin",
                file=_cli().sys.stderr,
            )
            print(_cli()._subparser(p, "join").format_usage(), file=_cli().sys.stderr, end="")
            return 1
        try:
            link = read_link(link_file, _cli().sys.stdin if link_stdin else None)
        except ValueError as e:
            print(str(e), file=_cli().sys.stderr, flush=True)
            return 2
        explicit = (cli_office() or "").strip()
        office = explicit or alias_from_link(link) or (current_office() or "").strip()
        if not office:
            print("join: could not read a host from the link; check the link file, or pass --office ALIAS", file=_cli().sys.stderr)
            return 1
        row = join_office(link, office)
        if row.get("ok") and not explicit:
            # No --office: this office becomes the default for later commands.
            try:
                from agent_coord.client.offices import write_global_active

                write_global_active(office)
                row["next"] = next_connect_line("", "", str(row.get("desk") or ""))
            except (OSError, ValueError) as e:
                # Join stands; later commands need --office (#274). The next line keeps it.
                print(
                    f"join: joined, but could not save {office} as the default office ({e}); "
                    f"pass --office {office} on later commands",
                    file=_cli().sys.stderr,
                    flush=True,
                )
        if row.get("ok"):
            # next: is printed once, as its own line after the JSON (#274).
            line = str(row.pop("next", "") or "").strip()
            _cli()._print(row)
            rc = 0
            if _deliv is not None:
                rc = _wake.run_seated(str(row.get("desk") or ""), _deliv)
            if line:
                print(line, flush=True)
            return rc
        _cli()._print_err(row)
        return 1
    print("unknown mill cmd", getattr(args, "cmd", ""), flush=True)
    return 1
