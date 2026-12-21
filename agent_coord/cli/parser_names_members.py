"""mill reclaim, rename, delete, restore, purge, retire, member, add,
remove, watch, unwatch, label and unlabel subparsers.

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


def add_names_members_parsers(sub) -> None:
    """Register these subparsers on the top-level subparsers action."""
    _NAME_TYPES = ("roster", "label", "desk")
    recm = sub.add_parser(
        "reclaim",
        help="undo a retire: mill reclaim TYPE NAME (Admin). "
        "mill reclaim todo ROSTER NEED brings a retired card back (asker or Admin)",
    )
    recm.add_argument("kind", metavar="TYPE", choices=_NAME_TYPES + ("todo",))
    recm.add_argument("slug", metavar="NAME", help="roster, label or desk name; for todo, the ROSTER")
    recm.add_argument("need", metavar="NEED", nargs="?", default="", help="todo form only: NEED or a comma list")
    recm.add_argument("--yes", action="store_true", help="skip the prompt")
    _cli()._label_flags(recm, read=False)

    rnm = sub.add_parser(
        "rename",
        help="mill rename TYPE OLD NEW; you retype NEW. "
        "mill rename todo ROSTER OLD NEW changes a card's need (asker or Admin; id stays)",
    )
    rnm.add_argument("kind", metavar="TYPE", choices=_NAME_TYPES + ("todo",))
    rnm.add_argument("old", help="old name; for todo, the ROSTER")
    rnm.add_argument("new", help="new name; for todo, the OLD need")
    rnm.add_argument(
        "to",
        nargs="?",
        default="",
        metavar="NEW_NEED",
        help="todo form only: the NEW need",
    )
    rnm.add_argument(
        "--why",
        default="",
        help="todo rename: why (stored on the activity timeline)",
    )
    rnm.add_argument("--yes", action="store_true", help="skip the retype prompt")
    _cli()._label_flags(rnm, read=False)


    dele = sub.add_parser(
        "delete",
        help="mill delete NAME empties a roster, label, or tree and stamps it trashed; "
        "the name stays. A desk stays on mill retire. A second word is refused",
    )
    dele.add_argument("slug", metavar="NAME")
    dele.add_argument("kind", nargs="?", default="", metavar="EXTRA", help=_cli().argparse.SUPPRESS)
    dele.add_argument("--yes", action="store_true", help="skip the retype prompt")

    restor = sub.add_parser(
        "restore",
        help="mill restore NAME clears trashed and does not put the contents back",
    )
    restor.add_argument("slug", metavar="NAME")
    restor.add_argument("kind", nargs="?", default="", metavar="EXTRA", help=_cli().argparse.SUPPRESS)
    restor.add_argument("--yes", action="store_true", help="skip the retype prompt")

    purg = sub.add_parser(
        "purge",
        help="removed: mill purge is refused; mill delete NAME empties and trashes",
    )
    purg.add_argument("slug", nargs="?", default="", metavar="NAME")
    purg.add_argument("kind", nargs="?", default="", metavar="EXTRA", help=_cli().argparse.SUPPRESS)
    purg.add_argument("--yes", action="store_true", help="unused; purge is removed")

    rtr = sub.add_parser(
        "retire",
        help="soft delete: mill retire TYPE NAME; you retype NAME. Office never. "
        "mill retire score ROSTER NAME removes a score (points kept). "
        "mill retire todo ROSTER NEED takes a card off every list (asker or Admin)",
    )
    rtr.add_argument("kind", metavar="TYPE", choices=_NAME_TYPES + ("score", "todo"))
    rtr.add_argument("slug", metavar="NAME", help="roster, label or desk name; for score or todo, the ROSTER")
    rtr.add_argument(
        "score_name", metavar="SCORE|NEED", nargs="?", default="",
        help="score form: the score NAME; todo form: NEED or a comma list",
    )
    rtr.add_argument("--yes", action="store_true", help="skip the retype prompt")
    _cli()._label_flags(rtr, read=False)

    memb = sub.add_parser(
        "member",
        help="list this desk's rosters (Office first); --all lists every roster with its member count",
    )
    memb.add_argument(
        "--all",
        action="store_true",
        help="every live roster with its member count (membership, not live seats)",
    )
    memb.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="print the JSON result (with --all)",
    )
    for _command, _what in (("add", "put desks on"), ("remove", "take desks off")):
        _ap = sub.add_parser(
            _command,
            help=f"mill {_command} roster NAME [d1,d2]: {_what} a roster (no desks = you). "
            f"mill {_command} TYPE:ID [WHO]: mail recipient or watcher (#265).",
        )
        _ap.add_argument("kind", metavar="TYPE", help="roster, or TYPE:ID (mail|todo|join|hold|score)")
        _ap.add_argument("group", metavar="NAME|WHO", nargs="?", default="")
        _ap.add_argument("desks", nargs="?", default="", help="roster form: comma list of desks; omit for yourself")
        if _command == "add":
            _ap.add_argument("--hint", default="", help="TYPE:ID form, watched kinds only: per-listener wake recipe")
        if _command == "remove":
            _ap.add_argument("--yes", action="store_true", help="skip the prompt")
    for _command, _what in (("watch", "wake me on"), ("unwatch", "stop waking me on")):
        _wp = sub.add_parser(_command, help=f"mill {_command} TYPE ID: {_what} a todo, hold, score or doing (self only); a todo also by ROSTER/NEED")
        _wp.add_argument("type", metavar="TYPE", choices=("todo", "hold", "score", "doing", "room"))
        _wp.add_argument("target", metavar="ID", help="activity id; a todo also by ROSTER/NEED (cold-test/fix-login)")
        if _command == "watch":
            _wp.add_argument("--hint", default="", help="per-listener wake recipe")
    lab = sub.add_parser("label", help="mill label TYPE ID NAME: tag an activity; a new label is created on first use")
    lab.add_argument("type")
    lab.add_argument("id", metavar="ID|ROSTER/NEED", help="activity id; a todo also by ROSTER/NEED")
    lab.add_argument("label")
    lab.add_argument(
        "--ord",
        type=_cli()._label_ord_arg,
        default=None,
        help="place this label: 0 pinned, 65535 unplaced. Outside 0..65535 is refused",
    )
    lrm = sub.add_parser("unlabel", help="mill unlabel TYPE ID NAME: remove a tag")
    lrm.add_argument("type")
    lrm.add_argument("id", metavar="ID|ROSTER/NEED", help="activity id; a todo also by ROSTER/NEED")
    lrm.add_argument("label")
