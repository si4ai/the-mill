"""mill CLI run: _run_parsed reads the office flag, parses argv, then hands
the parsed command to the dispatch modules in the former order.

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


def _run_parsed(p: MillArgumentParser, argv: list[str] | None) -> int:
    from agent_coord.helpers.errors import CoordError

    raw = _cli().consume_mill_agent(argv)
    if raw and raw[0] in ("-V", "--version"):
        from agent_coord.install.packver import version_line

        print(version_line(), flush=True)
        return 0
    from agent_coord.client.offices import bind_cli_office, pull_office_flag

    from agent_coord.client.session_errors import remember_typed

    remember_typed(list(raw))
    run_argv: list[str] = []
    if "--" in raw and "connect" in raw[: raw.index("--")]:
        # Card 1448: `mill connect DESK -- CMD ARGS` runs CMD inside this session.
        cut = raw.index("--")
        run_argv = list(raw[cut + 1 :])
        raw = list(raw[:cut])
    _office, raw = pull_office_flag(list(raw))
    bind_cli_office(_office)
    args = p.parse_args(_cli().normalize_seat_argv(raw))
    if run_argv:
        args.run = run_argv
    if bool(getattr(args, "verbose", False)):
        import os as _dbg_os

        _dbg_os.environ["AGENT_COORD_DEBUG"] = "1"
    if bool(getattr(args, "version", False)) and not args.cmd:
        from agent_coord.install.packver import version_line

        print(version_line(), flush=True)
        return 0
    if not args.cmd:
        p.error("the following arguments are required: cmd")
    from agent_coord.cli.format_md import explicit_json_requested, resolve_output_format

    try:
        _out_fmt = resolve_output_format(args)
    except ValueError as e:
        p.error(str(e))
    if explicit_json_requested(args) and hasattr(args, "as_json"):
        args.as_json = True
    from agent_coord.client.grouping import refusal as _group_refusal

    _never = _group_refusal(str(args.cmd), str(getattr(args, "group_by", "") or ""))
    if _never:
        # A --group-by that can never apply to this list (#274): one line, exit 2.
        print(_never, file=_cli().sys.stderr, flush=True)
        return 2
    if args.cmd == "mail-thread" and bool(getattr(args, "full", False)) and getattr(args, "scope", "") == "subtree":
        # --full was one scope with --subtree before #295; the pair stays a usage error.
        p.error("mail-thread: argument --full: not allowed with argument --subtree")
    if args.cmd == "mail-thread" and bool(getattr(args, "full", False)) and int(getattr(args, "page", 0) or 0):
        p.error("mail-thread: argument --page: not allowed with argument --full")
    try:
        from agent_coord.client.language import translate

        args = translate(args)
    except (CoordError, ValueError) as e:
        from agent_coord.client.fail_out import emit_failure

        emit_failure(e, args=args)
        return 1
    from agent_coord.cli.print_json import set_print_format

    set_print_format(_out_fmt, str(args.cmd or ""))
    try:
        from agent_coord.client.tokens import apply_session_token_env

        apply_session_token_env(None)
        _rc = _cli().run_setup_commands(args, p)
        if _rc is not None:
            return _rc
        _rc = _cli().run_pair_route(args, p)
        if _rc is not None:
            return _rc
        _rc = _cli().run_connect(args, p)
        if _rc is not None:
            return _rc
        _rc = _cli().run_wall_score(args, p)
        if _rc is not None:
            return _rc
        from agent_coord.helpers.errors import CoordError
        from agent_coord.client.http import mill_http_from_args, mill_url
        from agent_coord.config import settings as _settings

        host_cmds = (
            "join",
            "wall-src",
            "install",
            "init",
            "update",
            "score-tick",
            "score-add",
        )
        return _cli().run_desk_commands(args, p, host_cmds, mill_http_from_args, mill_url, _settings)
    except (CoordError, RuntimeError, ValueError) as e:
        from agent_coord.client.fail_out import emit_failure

        emit_failure(e, args=locals().get("args"))
        return 1
    finally:
        set_print_format("json", "")
    return 1
