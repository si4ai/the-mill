"""mill hold, drop, wake-done, send, reply, mail-thread, mark, trail and
clear-human subparsers.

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


def add_hold_mail_parsers(sub) -> None:
    """Register these subparsers on the top-level subparsers action."""
    a = sub.add_parser(
        "hold",
        help="take a free office-wide lock and print its one-use release_key: mill hold NAME (bare mill hold lists every lock)",
    )
    a.add_argument(
        "resource",
        nargs="?",
        default="",
        help="resource name; none lists every lock (same as --peek alone)",
    )
    a.add_argument(
        "--peek",
        action="store_true",
        help="show who holds the resource, or every lock when no resource; never takes",
    )
    a.add_argument(
        "--key",
        default=None,
        help="hand off a held lock: spend its release key and print a new one for this caller",
    )
    a.add_argument(
        "--group-by",
        dest="group_by",
        default="",
        choices=("tree", "label", "roster"),
        help="group the list by label or roster (default: flat; holds sit on no tree)",
    )
    _cli()._label_flags(a, read=True)

    r = sub.add_parser(
        "drop",
        help="release a lock with its one-use key: mill drop NAME --key KEY (no key: admin.md override)",
    )
    r.add_argument("resource")
    r.add_argument("--key", default=None, help="the release_key printed by mill hold NAME; any desk may present it once")
    _cli()._label_flags(r, read=False)

    dn = sub.add_parser(
        "wake-done",
        help="end this woken run: mill wake-done [--lease ID] [--note TEXT] (the last step of a webhook-woken run)",
        description=(
            "F144: the office sends one webhook wake at a time. mill wake-done ends this desk's wake lease; "
            "letters that came during the run ring once more, carrying pending_count and the note. "
            "Without it the lease lapses after the office's wake_lease_s (default 900 s). "
            "It closes no card: that is mill pass ROSTER NEED --done. "
            "office knob MILL_WAKE_COALESCE_SEC (default 0, disabled): seconds the office holds "
            "non-urgent webhook wakes so a burst of letters rings once; set it on the office host to enable."
        ),
    )
    dn.add_argument("--note", default="", help="one line for the next wake (last_note): what you did, what is next")
    dn.add_argument("--lease", default="",
                    help="the wake.lease token of the wake that started this run: a run that outlived its lease ends nothing")
    _cli()._label_flags(dn, read=False)

    m = sub.add_parser(
        "send",
        help="send a letter: mill send roster NAME | desk NAME --body-file PATH",
        description=(
            "mill send roster NAME --body-file PATH (every desk on the roster), "
            "or mill send desk NAME / --to-desk DESK (repeatable). [--room ROOM] opens a new room. "
            "--roster names the sender roster; omitted, the seat's single non-Office roster, else Office. "
            "Keep letters compact and pointer-first (commit sha, pr url, or file/log path) instead of pasting raw logs or diffs "
            "(soft hint above MILL_MAIL_WARN_CHARS, default 1500; hard cap 4096 chars; --allow-long silences the soft hint)."
        ),
    )
    m.add_argument(
        "to",
        nargs="*",
        metavar="TYPE NAME",
        help="roster NAME or desk NAME, repeatable",
    )
    m.add_argument(
        "--to-desk",
        action="append",
        default=None,
        dest="to_desk",
        metavar="DESK",
        help="desk To (repeatable)",
    )
    m.add_argument(
        "--body-file",
        required=True,
        dest="body_file",
        metavar="PATH",
        help="UTF-8 body file (1..4096 chars; prefer compact pointer-first summaries: commit sha, pr url, file/log path)",
    )
    m.add_argument(
        "--roster",
        default="",
        dest="roster",
        help="sender roster (a live one); default: the seat's single non-Office roster, else Office",
    )
    m.add_argument(
        "--room",
        default="",
        dest="name",
        metavar="ROOM",
        help="open a new room with this name (a room that exists is refused; reply to it instead)",
    )
    m.add_argument(
        "--copy-desk",
        action="append",
        default=None,
        dest="copy_desk",
        metavar="DESK",
        help="room letter: a desk that gets this letter as a member, with no ring (repeatable; needs --room)",
    )
    m.add_argument(
        "--turn",
        default="",
        dest="turn",
        metavar="DURATION",
        help="room letter: how long each named desk has to answer, e.g. 30m (default 30m, at most 4h)",
    )
    m.add_argument(
        "--receipt",
        action="store_true",
        default=False,
        help="required receipt: each dest is woken (even as a room copy) until it opens; you hear when they do",
    )
    m.add_argument(
        "--allow-long",
        action="store_true",
        default=False,
        dest="allow_long",
        help="silence the soft pointer-first size/log hint for legitimate long notes (4096-char hard cap still applies)",
    )
    m.add_argument(
        "--handoff",
        action="store_true",
        default=False,
        dest="handoff",
        help="validate the outgoing body against the structured handoff contract (outcome + claims with path:line, mill ID, or mill command evidence) before sending",
    )
    _cli()._label_flags(m, read=False)

    rp = sub.add_parser(
        "reply",
        help="nest under mail_id; default reply-all (sender U mail_tos), but in a planned room "
        "(done when:) a member's reply goes to the opener only; --body-file; --to-desk replaces",
        description=(
            "Reply to mail_id. Keep letters compact and pointer-first (commit sha, pr url, or file/log path) "
            "instead of pasting raw logs or diffs (soft hint above MILL_MAIL_WARN_CHARS, default 1500; "
            "hard cap 4096 chars; --allow-long silences the soft hint)."
        ),
    )
    rp.add_argument("mail_id", type=int, help="parent mail id")
    rp.add_argument(
        "--body-file",
        required=True,
        dest="body_file",
        metavar="PATH",
        help="UTF-8 body file (1..4096 chars; prefer compact pointer-first summaries: commit sha, pr url, file/log path)",
    )
    rp.add_argument(
        "--to-desk",
        action="append",
        default=None,
        dest="to_desk",
        metavar="DESK",
        help="replace the reply-all list with these desks (repeatable)",
    )
    rp.add_argument(
        "--roster",
        default="",
        dest="roster",
        help="replying desk's sender roster; default as on send",
    )
    rp.add_argument(
        "--turn",
        default="",
        dest="turn",
        metavar="DURATION",
        help="room letter from the opener: how long each named desk has to answer, e.g. 30m (default 30m, at most 4h)",
    )
    rp.add_argument(
        "--receipt",
        action="store_true",
        default=False,
        help="required receipt: each dest is woken (even as a room copy) until it opens; you hear when they do",
    )
    rp.add_argument(
        "--allow-long",
        action="store_true",
        default=False,
        dest="allow_long",
        help="silence the soft pointer-first size/log hint for legitimate long notes (4096-char hard cap still applies)",
    )
    rp.add_argument(
        "--handoff",
        action="store_true",
        default=False,
        dest="handoff",
        help="validate the outgoing body against the structured handoff contract (outcome + claims with path:line, mill ID, or mill command evidence) before sending",
    )
    _cli()._label_flags(rp, read=False)

    mt = sub.add_parser(
        "mail-thread",
        help="read mail: a letter's branch by default; --room for whole-room catch-up (lean MAIL)",
        description=(
            "mail-thread <mail_id> = letters on that branch after this desk's last read. "
            "A later read leaves out a letter this desk sent, unless you asked for that letter. "
            "--full = the whole branch. "
            "--subtree = that letter and every reply under it. "
            "--room = the whole room in short rows, 50 letters a page, newest page first "
            "(--page N reads page N; --room --full prints every field of every letter); "
            "--after <id> = only id > after "
            "(implies --room). A room name with no flag = short summary "
            "(root, latest few, counts). Envelope latest_id, room_letters, hint. "
            "Not a participant? mill reply <root id> --body-file PATH joins. "
            "A read that prints letters whole marks them (listed in marked); --room previews "
            "and a summary do not. reply marks the parent, mill mark marks the rest."
        ),
    )
    mt.add_argument(
        "mail_id",
        help="mail id (any node) or TREE/room name (Host room handle)",
    )
    scope = mt.add_mutually_exclusive_group()
    scope.add_argument(
        "--room",
        action="store_const",
        const="room",
        dest="scope",
        default="",
        help="whole room (every letter on the TREE); use for catch-up",
    )
    scope.add_argument(
        "--subtree",
        action="store_const",
        const="subtree",
        dest="scope",
        help="this letter and every reply under it",
    )
    mt.add_argument(
        "--full",
        action=_cli()._ThreadFull,
        help="whole branch, ignoring the read cursor; with --room, every field of every letter, no paging",
    )
    mt.add_argument(
        "--page",
        type=_cli()._page_number,
        default=0,
        metavar="N",
        help="--room in short rows, page N (1 = the newest %d letters)" % 50,
    )
    mt.add_argument(
        "--after",
        type=int,
        default=0,
        help="catch-up: letters with id > after (implies --room unless --subtree); envelope latest_id",
    )
    _cli()._label_flags(mt, read=True)
    mk = sub.add_parser(
        "mark",
        help="mark mail ids handled for this desk",
    )
    mk.add_argument("ids", nargs="+", help="one or more mail ids")

    tr = sub.add_parser(
        "trail",
        help="read-only: the branch under a finding (mail) or card (todo), any depth, as text",
        description=(
            "Walk the tree from a mail or todo and print mail and todo children with "
            "state, title, last note, and PT time. Notes starting dead-end: or solved: "
            "are marked. Done and shipped cards stay in. --json for machines. "
            "--label NAME lists mail and todo wearing that label, by ord then created."
        ),
    )
    tr.add_argument(
        "node",
        nargs="?",
        default="",
        help="mail id or todo id (mail:N or todo:N when both exist)",
    )
    tr.add_argument(
        "--label",
        action="append",
        default=None,
        dest="label",
        metavar="NAME",
        help="list mail and todo wearing this label (repeatable), by ord then created. Does not create a label",
    )
    tr.add_argument(
        "--any",
        action="store_true",
        dest="label_any",
        help="with --label, keep an item that wears any named label (default: every named label)",
    )
    tr.add_argument("--json", action="store_true", dest="as_json", help="print the JSON result")

    ho = sub.add_parser(
        "handoff",
        help="render or validate a structured desk-to-desk handoff letter (outcome, claims with path:line, constraints, rationale)",
        description=(
            "Build, print, or validate a structured handoff letter for desk-to-desk transitions "
            "(builder -> validator -> release -> gardener). See docs/protocol/handoff.md."
        ),
    )
    ho_modes = ho.add_mutually_exclusive_group()
    ho_modes.add_argument(
        "--template",
        action="store_true",
        default=False,
        help="print a blank structured handoff template",
    )
    ho_modes.add_argument(
        "--check",
        default="",
        metavar="PATH",
        help="validate a handoff draft file ('-' for stdin); exits 0 when valid, 1 on schema errors",
    )
    ho.add_argument("--from-role", default="", dest="from_role", help="sender role (e.g. builder)")
    ho.add_argument("--to-role", default="", dest="to_role", help="receiving role (e.g. validator)")
    ho.add_argument("--outcome", default="", help="1-line outcome with commit SHA / PR URL pointer")
    ho.add_argument(
        "--claim",
        action="append",
        default=None,
        dest="claims",
        help="verifiable claim with path:line, mill ID (todo:42, mail:42, hold:42), or mill command evidence (repeatable)",
    )
    ho.add_argument(
        "--constraint",
        action="append",
        default=None,
        dest="constraints",
        help="explicit constraint or non-goal (repeatable)",
    )
    ho.add_argument(
        "--rationale",
        action="append",
        default=None,
        dest="rationale",
        help="key decision rationale (repeatable)",
    )
    ho.add_argument("--next", default="", dest="next_step", help="concrete next action for receiving desk")
