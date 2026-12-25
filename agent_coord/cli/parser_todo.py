"""mill create, todo, replace-body, claim, unclaim, unpark, assign, pass and
glance subparsers, plus the shared todo create arguments.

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


def _todo_create_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("project")
    # roster/need as one word is split later; a bare roster names the two-word form (card 736).
    p.add_argument("need", nargs="?", default="")
    dg = p.add_mutually_exclusive_group()
    dg.add_argument("--detail", default="", help="card text, 1..4096 characters")
    dg.add_argument(
        "--detail-file",
        default="",
        dest="detail_file",
        metavar="PATH",
        help="card text from a UTF-8 file (same 4096 cap as a mail body)",
    )
    p.add_argument(
        "--status",
        default="open",
        help="parked|open",
    )
    p.add_argument(
        "--parent-type",
        default="",
        dest="parent_type",
        help="optional TREE parent type (attach on create)",
    )
    p.add_argument(
        "--parent-id",
        type=int,
        default=None,
        dest="parent_id",
        help="optional TREE parent id (attach on create)",
    )
    p.add_argument(
        "--done-when",
        default=None,
        dest="done_when",
        help="acceptance line, 0..1000 chars; the asker or Admin",
    )


def add_todo_parsers(sub) -> None:
    """Register these subparsers on the top-level subparsers action."""
    cr = sub.add_parser(
        "create",
        help="mill create todo ROSTER NEED | mill create roster NAME | mill create label NAME",
    )
    cr_sub = cr.add_subparsers(dest="object", required=True)
    _ct = cr_sub.add_parser("todo", help="file a card")
    _todo_create_args(_ct)
    _ct.add_argument("--yes", action="store_true", help="accepted for symmetry; create todo never prompts")
    _cli()._label_flags(_ct, read=False)
    for _obj in ("roster", "label"):
        _cp = cr_sub.add_parser(_obj, help=f"create a {_obj} name (type it once; prompt unless --yes)")
        _cp.add_argument("slug", metavar="NAME")
        _cp.add_argument("--yes", action="store_true", help="skip the prompt")

    nd = sub.add_parser(
        "todo",
        help="list cards in short rows, 50 a page (optional NEED peek)",
        description="List cards: short rows (id, need, status, volunteer), 50 a page; "
        "--page N reads page N, --full prints every field of every card; "
        "--mine lists this desk's focus cards in rank order, then the ones it volunteered for.",
    )
    nd.add_argument("project", nargs="?", default="")
    nd.add_argument(
        "--group-by",
        dest="group_by",
        default="",
        choices=("tree", "label", "roster"),
        help="group the list by tree (plan), label or roster (default: tree)",
    )
    nd.add_argument(
        "need",
        nargs="?",
        default="",
        help="optional need_id peek - one card, not the whole board",
    )
    nd.add_argument("--done", action="store_true", help="include finished needs")
    nd.add_argument(
        "--mine",
        action="store_true",
        help="this desk's cards (the sitting mill connect): first its legacy focus cards (a desk-named label made before 0.8.16, read-only) in rank order, "
        "then the cards it volunteered for; works with --status, --done, --all, --find, --full and --page, "
        "and pages count only these cards",
    )
    nd.add_argument("--all", action="store_true", help="every roster in the office (default: your rosters)")
    nd.add_argument(
        "--find",
        default="",
        metavar="TEXT",
        help="only cards whose roster, need or detail contains TEXT (any case, 1..64 chars)",
    )
    nd.add_argument(
        "--status",
        default="",
        help="filter cards: parked|open|claimed|shipped|done (protocol todo)",
    )
    view = nd.add_mutually_exclusive_group()
    view.add_argument(
        "--full",
        action="store_true",
        help="every field of every card, no paging (default: short rows, 50 a page)",
    )
    view.add_argument(
        "--page",
        type=_cli()._page_number,
        default=0,
        metavar="N",
        help="short rows, page N (1 = first); the reply's page block names the next",
    )
    nd.add_argument(
        "--fixtures",
        action="store_true",
        help=_cli().argparse.SUPPRESS,
    )
    # Card 1125: the card's own fields on ROSTER NEED. Card text: mill replace-body.
    nd.add_argument("--eta", default="", help="with ROSTER NEED: 20m / 2h / datetime, when you expect to finish")
    nd.add_argument("--started", action="store_true", help="with ROSTER NEED: set started_at to now")
    nd.add_argument(
        "--progress",
        default="",
        help="with ROSTER NEED: a short progress token: 9/12, 75%%, done, or git <sha>; "
        "longer text is card text: mill replace-body",
    )
    nd.add_argument(
        "--done-when",
        default=None,
        dest="done_when",
        help="with ROSTER NEED, alone: set the acceptance line (asker or Admin); a blank value clears it",
    )
    _cli()._label_flags(nd, read=True)

    rb = sub.add_parser(
        "replace-body",
        help="replace the text of one letter or card (rights follow office trust: mill trust)",
        description=(
            "Read the letter or card first. Pass the new text or --body-file, not both. "
            "Quote the text. The same text changes nothing. "
            "--history lists the old text, newest first; --order oldest lists the first text first."
        ),
    )
    rb.add_argument("kind", choices=("mail", "todo"), help="mail or todo")
    rb.add_argument("id", type=int, help="letter id or card id")
    rb.add_argument("text", nargs="?", default=None, help="the new text, quoted; or use --body-file")
    rb.add_argument("--body-file", default="", dest="body_file", help="UTF-8 file of the new text")
    rb.add_argument(
        "--history",
        action="store_true",
        help="list the old text instead of replacing it",
    )
    rb.add_argument(
        "--order",
        choices=("newest", "oldest"),
        default="newest",
        help="with --history: newest (default) or oldest",
    )
    _cli()._label_flags(rb, read=False)

    vo = sub.add_parser("claim", help="claim a card")
    vo.add_argument("project")
    vo.add_argument("need")
    vo.add_argument("--eta", default="", help="20m / 2h / datetime; a bad value is refused")
    vo.add_argument("--msg", default="", help="note on the card, at most 4096 characters")
    vo.add_argument(
        "--take-over",
        action="store_true",
        dest="take_over",
        help="take a card another desk holds; the card records the prior volunteer",
    )
    _cli()._label_flags(vo, read=False)

    yd = sub.add_parser(
        "unclaim",
        help="drop the claim; card is open again (not mill drop hold)",
    )
    yd.add_argument("project")
    yd.add_argument("need")
    _cli()._label_flags(yd, read=False)

    prk = sub.add_parser("park", help="open/claimed -> parked (asker or Admin; card 1050)")
    prk.add_argument("project")
    prk.add_argument("need")
    _cli()._label_flags(prk, read=False)

    unp = sub.add_parser("unpark", help="parked -> open (protocol unpark)")
    unp.add_argument("project")
    unp.add_argument("need")
    unp.add_argument(
        "--parent-type",
        choices=("mail", "todo"),
        default="",
        dest="parent_type",
        help="TREE parent type to attach the card under (mail|todo)",
    )
    unp.add_argument(
        "--parent-id",
        type=int,
        default=None,
        dest="parent_id",
        help="TREE parent id to attach the card under",
    )
    _cli()._label_flags(unp, read=False)

    _assign_help = (
        "Put DESK on an unassigned card: mill assign ROSTER NEED DESK. A claimed card is"
        " refused; to hand off your own card, unclaim it first. Trust: high any desk, limited Admin."
    )
    asn = sub.add_parser("assign", help=_assign_help, description=_assign_help)
    asn.add_argument("project")
    asn.add_argument("need")
    asn.add_argument("desk")
    _cli()._label_flags(asn, read=False)

    psd = sub.add_parser(
        "pass",
        help="claimed -> shipped (volunteer); --done: shipped -> done (asker); --back: one step back",
    )
    psd.add_argument("project")
    psd.add_argument("need", help="NEED, or a comma list (a,b,c): one result row per card")
    pstep = psd.add_mutually_exclusive_group()
    pstep.add_argument("--done", action="store_true", help="asker or Admin: accept a shipped card (shipped -> done)")
    pstep.add_argument("--back", action="store_true", help="asker or volunteer: done -> shipped, shipped -> claimed")
    psd.add_argument(
        "--evidence",
        default="",
        help="text stored with a ship or a done step (0..2000 chars); --back stores none",
    )
    _cli()._label_flags(psd, read=False)
    sub.add_parser(
        "glance",
        help="office glance from the cached read: one summary row and the newest activity",
    )
