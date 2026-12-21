"""mill CLI flag types and shared flags: --body-file send body text,
label --ord, add/remove TARGET, the seatless connect line, the connect exit
note, --full on thread, --page numbers, the label flags and the link flags.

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


def _resolve_send_body(raw: str) -> str:
    """Delegate to outbound.resolve_send_body (wired for mill send)."""
    from agent_coord.client.outbound import resolve_send_body

    return resolve_send_body(raw)

def _label_ord_arg(raw: str) -> int:
    """argparse type for label-add --ord. Plain refusal outside 0..65535 (#198)."""
    import argparse

    from agent_coord.helpers.label_ord import parse_label_ord

    try:
        got = parse_label_ord(raw)
    except _cli().CoordError as e:
        raise argparse.ArgumentTypeError(str(e)) from e
    if got is None:
        raise argparse.ArgumentTypeError("ord must be a whole number from 0 to 65535")
    return got


def _add_target_arg(raw: str) -> tuple[str, int]:
    """argparse type for add/remove TARGET: type:id, never a bare id (#265).

    Ids repeat across activity kinds, so the kind is always named.
    """
    import argparse

    from agent_coord.const import ACTIVITY_TYPES

    text = str(raw or "").strip()
    kind, sep, num = text.partition(":")
    kind = kind.strip().lower()
    num = num.strip()
    if not sep or kind not in ACTIVITY_TYPES or not num.isdigit() or int(num) <= 0:
        raise argparse.ArgumentTypeError(
            "TARGET is type:id (for example todo:256 or mail:1866), type one of "
            + "|".join(ACTIVITY_TYPES)
        )
    return kind, int(num)



def seatless_connect_line(who: str) -> str:
    """The one refusal for mill connect NAME with no seat on this computer (#281)."""
    return (
        f"mill connect: no seat for {who} on this computer; a desk joins once with "
        f"mill join --link-file PATH (the welcome link from the office host) (a roster is not a desk: "
        f"mill connected ROSTER lists its desks)"
    )


def _note_connect_exit(desk: str, reason: str) -> None:
    """A connect that exits before its session leaves why, for tw and commands in its shell.

    The office it named is unknown, so the note goes where this shell's other
    commands look: the active office, else the legacy home.
    """
    from agent_coord.client.offices import bind_cli_office
    from agent_coord.client.session_errors import connect_exited
    from agent_coord.helpers.ident import desk_name

    who = desk_name(desk or "")
    if not who:
        return
    bind_cli_office("")
    try:
        from agent_coord.client.ws import write_connect_fail

        write_connect_fail(who, connect_exited(reason))
    except (OSError, ValueError):
        pass

class _ThreadFull(_cli().argparse._StoreTrueAction):
    """mail-thread --full: alone, the whole branch (scope full) as before #295;
    with --room, every field of every letter and no paging (#295)."""

    def __call__(self, parser, namespace, values, option_string=None):  # type: ignore[override]  # argparse action signature is untyped
        namespace.full = True
        if not getattr(namespace, "scope", ""):
            namespace.scope = "full"


def _page_number(raw: str) -> int:
    """todo --page N: a whole number from 1 (#295)."""
    try:
        n = int(raw)
    except ValueError:
        n = 0
    if n < 1:
        raise _cli().argparse.ArgumentTypeError("N is a whole number from 1")
    return n


def _label_flags(sp: argparse.ArgumentParser, *, read: bool) -> None:
    """Repeatable --label (#1233). --any is the read match. Neither creates a label."""
    sp.add_argument(
        "--label",
        action="append",
        default=None,
        dest="label",
        metavar="NAME",
        help="label (repeatable). Unknown or not allowed is skipped with a warning; this does not create a label",
    )
    if read:
        sp.add_argument(
            "--any",
            action="store_true",
            dest="label_any",
            help="with --label, keep an item that wears any named label (default: every named label)",
        )


def _link_flags(sp) -> None:
    """--link-file for commands that mint an invite key or a host seat (#607).

    No --print-link here: the links are read from the owner-only file.
    """
    sp.add_argument(
        "--link-file",
        default="",
        dest="link_file",
        metavar="PATH",
        help="write the minted links here (owner-only; default under ~/.mill/invites)",
    )
