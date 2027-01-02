"""mill inbox, rooms, score, score-add, score-tick and kpi-import subparsers.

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


def add_inbox_score_parsers(sub) -> None:
    """Register these subparsers on the top-level subparsers action."""
    i = sub.add_parser(
        "inbox",
        help="MAIL: this desk's unread mail across rosters. Not room catch-up (prefer mail-thread).",
        description=(
            "This desk's unread mailbox (since last read). The desk is the sitting connect. "
            "A fetch does not mark handled. Not room catch-up: "
            "mail-thread <latest_id> is the room read. "
            "Catch-up: --all (read mail too). "
            "The reply's rooms block is one summary line of room counts; "
            "--rooms prints the full rooms catch-up list. "
            "Reply marks the parent; mill mark <id> marks the rest."
        ),
    )
    i.add_argument(
        "--all",
        action="store_true",
        help="print read mail too (default: unread only)",
    )
    i.add_argument(
        "--limit",
        type=int,
        default=100,
        help="max rows (default 100)",
    )
    i.add_argument(
        "--group-by",
        dest="group_by",
        default="",
        choices=("tree", "label", "roster"),
        help="group the list by tree (room) or roster (default: tree; mail has no labels yet)",
    )
    iview = i.add_mutually_exclusive_group()
    iview.add_argument(
        "--full",
        action="store_true",
        help="every field of every letter, no paging (default: short rows, 50 a page)",
    )
    iview.add_argument(
        "--page",
        type=_cli()._page_number,
        default=0,
        metavar="N",
        help="short rows, page N (1 = first); the reply's page block names the next",
    )
    i.add_argument(
        "--rooms",
        action="store_true",
        help="print the full rooms catch-up list (default: one summary line of room counts)",
    )
    _cli()._label_flags(i, read=True)

    rms = sub.add_parser(
        "rooms",
        help="list mail rooms (TREEs) this desk can see",
        description=(
            "Every named mail room: tree, members, size (letter count), depth "
            "(deepest reply chain), last activity, starter, and the root letter's "
            "first line. Default sort is recency (last activity, newest first). "
            "breadth = distinct member desks (senders U recipients). "
            "Sort runs in SQL. --all (Admin) includes hex-minted plan names. "
            "--digest prints one short block per room (name, opener, letter and "
            "member counts, first/last dates, root first line, tags) in one "
            "SQL query with no model calls (cards 975, 976)."
        ),
    )
    rms.add_argument(
        "--all",
        action="store_true",
        help="Admin: include hex-minted (hidden) plan rooms too",
    )
    rms.add_argument(
        "--sort",
        default="recency",
        choices=("recency", "size", "depth", "breadth", "created", "starter"),
        help="recency (default) | size | depth | breadth | created | starter",
    )
    rms.add_argument(
        "--asc",
        action="store_true",
        help="ascending sort (default is descending)",
    )
    rview = rms.add_mutually_exclusive_group()
    rview.add_argument(
        "--digest",
        action="store_true",
        help=(
            "one short block per room: name, opener, letter count, member count, "
            "first and last activity dates, root first line, office-function tags "
            "(cards 975, 976); one SQL query, every named room, no paging"
        ),
    )
    rview.add_argument(
        "--full",
        action="store_true",
        help="every field of every room, no paging (default: short rows, 50 a page)",
    )
    rview.add_argument(
        "--page",
        type=_cli()._page_number,
        default=0,
        metavar="N",
        help="short rows, page N (1 = first); the reply's page block names the next",
    )

    kp = sub.add_parser(
        "score",
        help="a number series: score ROSTER NAME VALUE records a point; score ROSTER NAME reads latest, gap, trend; "
        "score ROSTER NAME --target N sets the target without a point",
    )
    kp.add_argument("project", metavar="ROSTER")
    kp.add_argument("name", nargs="?", default="", metavar="NAME")
    kp.add_argument("value", nargs="?", default="", metavar="VALUE")
    kp.add_argument("--target", default="", help="the number to reach (gap and met are read against it); alone, sets it without a point")
    kp.add_argument("--note", default="", help="what this try changed (one line, at most 200 characters, kept with the point)")
    kp.add_argument("--better", default="", choices=("", "up", "down"), help="up (default) or down, e.g. tokens")
    kp.add_argument("--unit", default="", help="unit shown with the points, e.g. ms, bytes, tokens")
    kp.add_argument("--limit", type=int, default=0, help="points to show on a read (default 10)")
    kp.add_argument("--at", default="", help="when the point happened: YYYY-MM-DD[THH:MM] (book clock) or 90m, 2h, 3d ago")
    _cli()._label_flags(kp, read=True)

    sadd = sub.add_parser(
        "score-add",
        help="opt in mill-known book KPI (todo.shipped|todo.open|join.n); 15m SQL COUNT",
    )
    sadd.add_argument("name", help="todo.shipped | todo.open | join.n")
    sadd.add_argument("--target", default="0")
    sadd.add_argument("--note", default="")

    stik = sub.add_parser(
        "score-tick",
        help="measure mill-wall.ticks + mill-desk.idle_verbs from dest logs; mill score Office/Admin",
    )
    stik.add_argument("--once", action="store_true", help="measure+publish once and exit (default)")
    stik.add_argument("--loop", action="store_true", help="repeat (Windows SERVICE uses win_score_svc)")
    stik.add_argument("--every", type=int, default=900, help="loop seconds (default 900)")
    stik.add_argument("--window", type=int, default=3600, help="lookback seconds (default 3600)")
    stik.add_argument(
        "--register",
        action="store_true",
        help="write ~/.mill/mill-score-register.ps1 (elevated sc create mill-score)",
    )

    swp = sub.add_parser(
        "sweep-stale",
        help="clear claimed cards and offline holds idle >= N days (default 7); --dry-run previews",
        description=(
            "sweep stale claimed todo cards and idle holds whose holding desk "
            "is offline (default: >= 7 days idle). Run on the office host: this uses its local database "
            "and does not support --office. Without --dry-run, it immediately clears every stale claim "
            "and offline hold without a confirmation prompt. Pass --dry-run to preview candidates without "
            "modifying any card or hold."
        ),
    )

    def _sweep_days(value: str) -> int:
        from agent_coord.server.records.stale_sweep import DAYS_ERROR, validate_days

        try:
            return validate_days(int(value))
        except ValueError:
            raise argparse.ArgumentTypeError(DAYS_ERROR) from None

    swp.add_argument(
        "--days",
        type=_sweep_days,
        default=7,
        metavar="N",
        help="idle threshold in days, integer from 1 to 36500 (default: 7)",
    )
    swp.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        dest="dry_run",
        help="preview stale claims and offline holds without clearing them",
    )
    swp.add_argument(
        "--actor",
        default="",
        help="optional Admin desk name recorded on hold_force releases (default: first Admin desk)",
    )
