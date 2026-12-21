"""mill wall, update, install, uninstall, drain, connect, pair, route,
connect-wait and reset subparsers.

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


def add_install_connect_parsers(sub) -> None:
    """Register these subparsers on the top-level subparsers action."""
    wall = sub.add_parser(
        "wall",
        help="wall HTTP for an OS service (observer, no mill connect)",
    )
    wall.add_argument("--bind", default=None)
    wall.add_argument("--port", type=int, default=None)
    wall.add_argument("--roots", default="", help="name=path;name=path (or AGENT_COORD_ROOTS)")
    wall.add_argument("--api-only", action="store_true")

    upd = sub.add_parser(
        "update",
        help="pip install -U the-mill from a non-git cwd; then copy the pack skill.md over mill-desk SKILL.md and restart TUI",
    )
    upd.add_argument(
        "--dry-run",
        action="store_true",
        help="print plan only; do not run pip",
    )

    ins = sub.add_parser(
        "install",
        help="write OS configs for records / wall / desk; --dry-run prints plan only; --apply enables the service",
    )
    ins.add_argument(
        "role",
        choices=["server", "client", "book", "records", "wall", "desk", "check", "cloud", "glance-tap", "sql"],
        help="server=records+wall (admin); client=mill CLI; records (alias book)/wall/desk; check; cloud runbook; "
        "sql: does the book hold this pack's SQL (--apply runs ensure, then checks)",
    )
    ins.add_argument("--apply", action="store_true", help="register/enable the OS unit when possible")
    ins.add_argument(
        "--dry-run",
        action="store_true",
        help="print preflight verdict + plan only; mutate nothing (no dest writes, no services)",
    )
    ins.add_argument(
        "--http",
        default="",
        help="wall httpd: Windows default service; else nginx. leftover caddy/iis/litespeed",
    )
    ins.add_argument("--book", default="mysql", help="records engine: mysql/mariadb (wired); postgres/sqlserver/oracle leftover")
    ins.add_argument("--provider", default="self", help="cloud provider id (aws, azure, gcp, ...) for install cloud")
    ins.add_argument("--bind", dest="dashboard_bind", default=None)
    ins.add_argument("--port", type=int, default=None)
    ins.add_argument("--dest", default="", help="write configs here (default ~/.mill)")
    _cli()._link_flags(ins)
    ins.add_argument("--lan-only", dest="lan_only", action="store_true", help="Listen on private/loopback only (not 0.0.0.0)")
    ins.add_argument("--public", dest="lan_only_off", action="store_true", help="Allow public/wildcard bind (cloud); still HTTPS-only")
    ins.add_argument(
        "--agent",
        dest="mill_agent",
        action="store_true",
        help="agent path: MILL_AGENT=1; launch Hidden UAC helper auto-exit",
    )
    ins.add_argument(
        "--tap",
        action="append",
        default=None,
        help="glance-tap: one tap value, repeat in order (prompted when omitted)",
    )
    ins.add_argument(
        "--generate",
        nargs="?",
        action=_cli()._GenerateCount,
        default=None,
        help="glance-tap: pick random keys, ask how many (Enter keeps 4, 1-16), show the symbols once, store the digest",
    )

    unins = sub.add_parser(
        "uninstall",
        help="probe-first office cleanup; short English (use --json for the object); --apply mutates",
    )
    unins.add_argument("--apply", action="store_true", help="mutate: stop/delete present SCM pieces")
    unins.add_argument(
        "--dest",
        action="store_true",
        help="wipe office dest (default ~/.mill / configured dest). Omit to leave dest.",
    )
    unins.add_argument(
        "--packages",
        action="store_true",
        help="ignored: mill uninstall is mill-wall + dest",
    )
    unins.add_argument(
        "--dry-run",
        action="store_true",
        help="plan only; mutate nothing (default when --apply omitted)",
    )
    unins.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="print full result JSON (redacted). Default is short English.",
    )
    unins.add_argument(
        "--agent",
        dest="mill_agent",
        action="store_true",
        help="agent path: MILL_AGENT=1; Hidden UAC helper auto-exit",
    )

    dr = sub.add_parser(
        "drain",
        help=_cli().argparse.SUPPRESS,
    )
    dr.add_argument("project")
    dr.add_argument(
        "--eta",
        "--eta-at",
        dest="eta_at",
        required=True,
        help="ISO eta_at (host-local or Z)",
    )
    dr.add_argument("--reason", default="", help="optional short reason")
    dr.add_argument("--down-for", dest="down_for_s", type=int, default=None, help="optional seconds")
    dr.add_argument("--drain-id", default="", help="optional drain id")
    dr.add_argument("--dst", default="*", help="MAIL dst (default *)")

    # Card 834: connect refuses a held seat by default (busy, exit 0); --take takes it.
    # -r/--refuse (#332) is kept; it is now the default.
    _REFUSE_HELP = "the default: refuse when another connect holds this desk's seat (busy, exit 0)"
    _TAKE_HELP = (
        "take the seat from the connect holding it (it exits 5, superseded); "
        "for a dead or stale seat"
    )
    cnct = sub.add_parser(
        "connect",
        help="establish desk id + sit on /ws (token from mill join). Does not write the join row.",
    )
    cnct.add_argument(
        "project",
        nargs="?",
        default="",
        help="roster (default Office). One positional is the desk.",
    )
    cnct.add_argument(
        "desk",
        nargs="?",
        default="",
        help="desk id this connect sits (required)",
    )
    cnct.add_argument(
        "--vendor",
        default="",
        help="AGENT_COORD_VENDOR for HINT poke (grok-bot, grok-build, claude, ...)",
    )
    cnct.add_argument("-r", "--refuse", dest="refuse", action="store_true", default=True, help=_REFUSE_HELP)
    cnct.add_argument("--take", dest="refuse", action="store_false", help=_TAKE_HELP)

    # Card 1448: separate shells (subagents) join a sitting connect with a single-use pass.
    pr = sub.add_parser(
        "pair",
        help="issue a single-use pass for a subagent shell, list or end sessions, or redeem a pass",
        description=(
            "Run in the connect's own shell (it holds the session secret): `mill pair LABEL [--tw ID]` "
            "issues one single-use pass that lives 5 minutes; `--list` shows each session; "
            "`--end NAME|TW_ID` ends one now (NAME is the s-xxxx name, not the label). In the new shell: `eval \"$(mill pair --redeem PASS)\"` "
            "spends the pass once and exports that shell's own session (never on a command line; "
            "refused when stdout is a terminal). A shell of the same OS user on this box can skip the code: "
            '\'eval "$(mill pair --env LABEL --card N)"\' pairs it with the sitting connect and, with --card N, '
            "exports the tw card so tw runs there carry it."
        ),
    )
    pr.add_argument("label", nargs="?", default="", help="short label for the session, e.g. 'pytest card 1448'")
    pr.add_argument("--tw", default="", help="tw run id that names the session (default: this tw run, if any)")
    pr.add_argument("--list", dest="pair_list", action="store_true", help="list this connect's sessions")
    pr.add_argument("--end", dest="pair_end", default="", help="end one session now, by its s-xxxx name or tw run id (not the label)")
    pr.add_argument("--redeem", dest="pair_redeem", default="", help="spend a pass once; writes export lines for eval (refuses a terminal)")
    # Card 1607: a same-user shell on this box pairs with the sitting connect with no hand-passed code.
    pr.add_argument("--env", dest="pair_env", action="store_true", help="in a shell of the same OS user on this box: pair with the sitting connect and write export lines for eval, no code (refuses a terminal)")
    pr.add_argument("--card", dest="pair_card", default="", help="with --env: also export the tw card, so tw runs in that shell carry it with no --card")
    pr.add_argument("--connect-desk", dest="pair_desk", default="", help="with --env: the desk whose sitting connect to pair with, when more than one sits here")

    rt = sub.add_parser(
        "route",
        help="this-PC HINT->program map (not mill-wall). list|add|rm. See mill briefing route.",
    )
    rt_sub = rt.add_subparsers(dest="route_cmd", required=True)
    rtl = rt_sub.add_parser("list", help="print ~/.mill/session/<name>.route")

    rta = rt_sub.add_parser("add", help="mill route add KEY -- argv...  (* or mail:MAIL)")
    rta.add_argument("key", help="mail:MAIL or *")
    rta.add_argument(
        "argv",
        nargs=_cli().argparse.REMAINDER,
        help="program argv after -- (empty = suppress spawn for that HINT)",
    )

    rtr = rt_sub.add_parser("rm", help="remove a route key")
    rtr.add_argument("key")


    cnct.add_argument(
        "--session",
        default="",
        help="Grok session UUID for grok-build poke (grok -p -r). One mill desk -> one Grok session.",
    )

    cw = sub.add_parser(
        "connect-wait",
        help="connect, block until one HINT (not PING), print it as JSON, exit. No route spawn. Ctrl+C breaks out.",
    )
    cw.add_argument("project", nargs="?", default="", help="roster (default Office). One positional is the desk.")
    cw.add_argument("desk", nargs="?", default="", help="desk id this connect sits (required)")
    cw.add_argument("--vendor", default="", help="AGENT_COORD_VENDOR for HINT poke")
    cw.add_argument("--session", default="", help="Grok session UUID for grok-build poke")
    cw.add_argument("-r", "--refuse", dest="refuse", action="store_true", default=True, help=_REFUSE_HELP)
    cw.add_argument("--take", dest="refuse", action="store_false", help=_TAKE_HELP)

    rst = sub.add_parser(
        "reset",
        help="Admin: clear a desk token_hash (stamps time_disconnect), or --dead count join rows with no token",
    )
    rst.add_argument("kind", nargs="?", default="", choices=("", "seat"), help="seat")
    rst.add_argument(
        "desk",
        nargs="?",
        default="",
        help="desk whose seat to clear (omit with --dead)",
    )
    rst.add_argument("--yes", action="store_true", help="skip the prompt")
    rst.add_argument(
        "--dead",
        action="store_true",
        help="count join rows with no token_hash; deletes nothing (disconnect history stays)",
    )
