"""mill invite, admin, connected, report, attach, move, prune, detach,
wall-check, wall-src, join, status, local and trust subparsers.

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


def add_invite_join_parsers(sub) -> None:
    """Register these subparsers on the top-level subparsers action."""
    inv = sub.add_parser(
        "invite",
        help="office door + invite key board: path|invite; mint/list/revoke/TTL; OIDC stub elsewhere",
    )
    inv.add_argument("--door", choices=["path", "ip", "invite"], default="", help="set door mode (ip = LAN CIDR, no invite passphrase)")
    inv.add_argument("--rotate", action="store_true", help="mint a new invite token (prints once)")
    inv.add_argument("--mint", action="store_true", help="mint a pending invite (prints URL once; host --enable before mill join)")
    inv.add_argument("--enable", default="", metavar="KEY", help="enable a pending invite key_id so mill join can finish")
    inv.add_argument("--list", action="store_true", dest="invite_list", help="list invite keys (pending/active/expired/revoked)")
    inv.add_argument("--revoke", default="", metavar="KEY", help="revoke key_id")
    inv.add_argument("--ttl", default="", metavar="TTL", help="with --mint: duration (7d/24h); or KEY then DURATION via --for")
    inv.add_argument("--for", dest="ttl_for", default="", metavar="KEY", help="key_id when setting TTL (invite --ttl 7d --for KEY)")
    inv.add_argument("--seat", default="", metavar="DESK", help="mint one-seat agent invite URL for DESK (ready; trust-gated)")
    inv.add_argument(
        "--roster",
        default="",
        dest="seat_roster",
        metavar="ROSTER",
        help="with --seat: seat roster (default: that desk's one non-Office roster)",
    )
    inv.add_argument("--label", default="", help="label for --mint")
    inv.add_argument(
        "--link-file",
        default="",
        dest="link_file",
        metavar="PATH",
        help="with --seat/--mint/--rotate: write the link here (owner-only; default under ~/.mill/invites)",
    )
    inv.add_argument(
        "--print-link",
        action="store_true",
        dest="print_link",
        help="print the secret link on stdout instead of writing a file",
    )
    inv.add_argument("--join", default="", metavar="KEY", help="record a join under key_id")
    inv.add_argument("--party", choices=["human", "agent"], default="human", help="with --join")
    inv.add_argument("party_id", nargs="?", default="", help="human/agent id for --join")
    inv.add_argument("--lan-only", nargs="?", const="on", default=None, help="on|off - LAN-only bind (private interfaces); persist + note re-install wall")

    ad = sub.add_parser(
        "admin",
        help=_cli().argparse.SUPPRESS,
    )
    ad.add_argument("owner", nargs="?", default="", help="target desk to add as admin (blank = list); actor = connect session")
    ad.add_argument("--by", default="", help="who is assigning (default: active from mill connect)")

    se = sub.add_parser(
        "connected",
        help="mill connected [ROSTER] [--who DESK] [--limit N]: each desk's live doings (tw runs) "
        "and n, their count; --history lists past tw runs; --run WATCH_ID lists that run and the runs nested under it",
    )
    se.add_argument(
        "project", nargs="?", default="", metavar="ROSTER",
        help="only desks on this roster (default: desks active in the last day)",
    )
    se.add_argument(
        "--who", dest="desk", default="", metavar="DESK",
        help="list only DESK's runs (a filter; it does not pick who you act as, --desk does)",
    )
    se.add_argument("--all", action="store_true", help="every desk, not only those active in the last day")
    se.add_argument("--history", action="store_true", help="past doings (tw runs), newest first, 50 a page")
    se.add_argument("--since", default="", metavar="DATE", help="with --history: entries from DATE on (office clock)")
    se.add_argument("--page", type=int, default=0, help="with --history: page N")
    se.add_argument(
        "--run", default="", metavar="WATCH_ID",
        help="that run (a tw id, or the number --history lists) and the runs nested under it, plus each run's mill calls",
    )
    se.add_argument(
        "--limit",
        type=int,
        default=None,
        help="at most N desks on the live list, newest heartbeat first",
    )
    _cli()._label_flags(se, read=True)

    rep = sub.add_parser(
        "report",
        help="mill report desk [--who DESK,DESK] [--window 1d|7d|30d] [--cards]: how each desk works its cards "
        "(passed, still claimed, claim-to-pass minutes, ETA hit rate, passed back, tw run ends and failed kinds)",
    )
    rep.add_argument("what", choices=["desk"], help="the report: desk (one row per desk)")
    rep.add_argument("--who", default="", metavar="DESK[,DESK]", help="only these desks (default: every desk with activity)")
    rep.add_argument("--window", choices=["1d", "7d", "30d"], default="", help="the last 1, 7 or 30 days (default 7d)")
    rep.add_argument("--cards", action="store_true", help="list each desk's cards under it")
    rep.add_argument("--card-limit", type=int, default=None, dest="card_limit", metavar="N",
                     help="with --cards: at most N cards a desk, newest first (1-200, default 50)")

    att = sub.add_parser(
        "attach",
        help="put child under parent (hidden plan name). type_a/id_a parent, type_b/id_b child. --tree if on two plans",
    )
    att.add_argument("project")
    att.add_argument("type_a", nargs="?", default="")
    att.add_argument("id_a", nargs="?", default=None, help="parent id; a todo also by ROSTER/NEED")
    att.add_argument("type_b", nargs="?", default="")
    att.add_argument("id_b", nargs="?", default=None, help="child id; a todo also by ROSTER/NEED")
    att.add_argument("--tree", default="", help="plan name when the card is on more than one plan")
    _cli()._label_flags(att, read=False)

    mv = sub.add_parser(
        "move",
        help="move that under that (same plan). --tree if on two plans",
    )
    mv.add_argument("project")
    mv.add_argument("type", nargs="?", default="")
    mv.add_argument("id", nargs="?", default=None, help="id; a todo also by ROSTER/NEED")
    mv.add_argument("parent_type", nargs="?", default="")
    mv.add_argument("parent_id", nargs="?", default=None, help="parent id; a todo also by ROSTER/NEED")
    mv.add_argument("--tree", default="")
    _cli()._label_flags(mv, read=False)

    prn = sub.add_parser("prune", help="kill that branch")
    prn.add_argument("project")
    prn.add_argument("type", nargs="?", default="")
    prn.add_argument("id", nargs="?", default=None, help="id; a todo also by ROSTER/NEED")
    prn.add_argument("--tree", default="")
    _cli()._label_flags(prn, read=False)

    det = sub.add_parser("detach", help="take off the plan, keep children")
    det.add_argument("project")
    det.add_argument("type", nargs="?", default="")
    det.add_argument("id", nargs="?", default=None, help="id; a todo also by ROSTER/NEED")
    det.add_argument("--tree", default="")
    _cli()._label_flags(det, read=False)

    wchk = sub.add_parser(
        "wall-check",
        help="compare Wall HTML + Office agents vs a stale ?projects= filter; cheap JSON, no dump",
    )
    wchk.add_argument("--base", default="", help="https://office/ (default share_wall_urls)")
    wchk.add_argument(
        "--filter",
        dest="project_filter",
        default="the-mill",
        help="stale product id to compare (default the-mill)",
    )
    wchk.add_argument(
        "--expect-empty",
        action="store_true",
        help="exit 2 when filter zeros a live office",
    )

    wsrc = sub.add_parser(
        "wall-src",
        help="point mill www at pip mill or git wall_ui (MILL_WALL_SRC, MILL_GIT_ROOT)",
    )
    wsrc.add_argument("src", nargs="?", default="", help="pip or git (default: show current)")
    wsrc.add_argument("--apply", action="store_true", help="copy files to dest/www and recycle mill-wall")
    wsrc.add_argument("--git-root", default="", help="mill checkout (default MILL_GIT_ROOT or walk)")
    wsrc.add_argument("--dest", default="", help="office dest (default ~/.mill)")

    jn = sub.add_parser(
        "join",
        help="mill join --link-file PATH (the seat welcome link, from a file or stdin; never on the command line)",
        usage="mill join --link-file PATH | --link-stdin [--webhook-url URL --webhook-key-file PATH] | mill join DESK (--webhook-... | --websocket)",
        description="Join an office with a seat welcome link read from a file (--link-file PATH, "
        "the file mill invite writes) or stdin (--link-stdin). The link carries the seat secret, "
        "so a link on the command line is refused. "
        "The office alias defaults to the link's host and becomes the default office; "
        "--office ALIAS picks another local name. Then run the printed next: line.",
    )
    jn.add_argument(
        "link",
        nargs="?",
        default="",
        metavar="DESK",
        help="a desk seated on this machine, to change its delivery (never the welcome link)",
    )
    # #620: the welcome link carries the seat secret: a file or stdin, never argv.
    jn.add_argument("--link-file", default="", metavar="PATH", help="a file holding the seat welcome link (mill invite writes one)")
    jn.add_argument("--link-stdin", action="store_true", help="read the seat welcome link from stdin")
    # #618: join picks the desk's delivery. Plain join = websocket; the webhook
    # options = the wall POSTs a wake while the desk's connect is down.
    jn.add_argument("--webhook-url", default="", help="the routine's https webhook URL")
    jn.add_argument("--webhook-url-file", default="", help="a file holding the webhook URL")
    jn.add_argument("--webhook-key-file", default="", help="a file holding the webhook key (or its Authorization line)")
    jn.add_argument("--webhook-key-env", default="", help="the NAME of an env var holding the webhook key")
    jn.add_argument("--webhook-key-stdin", action="store_true", help="read the webhook key from stdin")
    # Refused with a plain line; never echoed (argparse would print an unknown flag's value).
    jn.add_argument("--webhook-key", default=None, help=_cli().argparse.SUPPRESS)
    jn.add_argument("--websocket", action="store_true", help="switch the desk back to websocket only (forget the webhook)")
    # #628: which items wake this desk. addressed: room-only letters wait for its next connect.
    jn.add_argument("--wake-on", default="", choices=("addressed", "all"),
                    help="with the webhook options: wake only for items addressed to this desk (addressed, the default) or for room copies too (all)")

    sub.add_parser(
        "status",
        help="inside a tw run, print this desk and watch id",
    )
    sub.add_parser(
        "local",
        help="list servers on this machine and the local alias for each",
    )
    trust = sub.add_parser(
        "trust",
        help="show office trust, or set high or limited (Admin, via the wall)",
    )
    trust.add_argument("level", nargs="?", default="", help="high or limited")
