# -*- coding: utf-8 -*-
"""command dispatch: the handler table, `dispatch` (HTTP), `dispatch_ws` (sitting
desk), the idempotent rpc claim/wait/finish/abort calls and the tw call rows.
"""
from __future__ import annotations

import logging
import threading
from collections import OrderedDict
from typing import Any

from agent_coord.helpers.errors import CoordError
from agent_coord.server.book import Book

import agent_coord.server.api.mill.rpc as _rpc
from .cards import (
    _h_assign,
    _h_claim,
    _h_glance,
    _h_open,
    _h_pass,
    _h_probe_delete,
    _h_todo,
    _h_park,
    _h_unpark,
    _h_yield,
)
from .desks import (
    _h_here,
    _h_invite,
    _h_invite_seat,
    _h_member,
    _h_project,
    _h_reclaim,
    _h_rename,
    _h_report,
    _h_reset,
    _h_retire,
    _h_roster,
    _h_session,
    _h_trust,
)
from .holds import _h_drop, _h_hold
from .mail import (
    _h_delete,
    _h_inbox,
    _h_mail_thread,
    _h_mark,
    _h_purge,
    _h_replace_body,
    _h_reply,
    _h_restore,
    _h_rooms,
    _h_send,
)
from .rosters import _project_alias, _stored
from .scores import _h_score
from .trail import _h_trail, _h_wake_done
from .trees import (
    _h_add_remove,
    _h_attach,
    _h_detach,
    _h_label,
    _h_label_name,
    _h_move,
    _h_prune,
)
from .tw import _h_tw_event, _h_tw_reconcile

_log = logging.getLogger("mill.rpc")


def _run_command(c: Book, fn: Any, command: str, body: dict[str, Any], project: str, owner: str | None) -> Any:
    """Run a handler (card 1207: no doing side).

    Card 1255: every reply row that refers to a retired or trashed name (a card's
    roster, a letter's sender, a hold's desk) carries deleted_names.
    """
    from agent_coord.server.records.name_marks import mark_deleted

    _rpc._refuse_gone_doing_keys(command, body)
    return mark_deleted(getattr(c, "_cn", None), fn(c, body, project, owner))


# Commands that write nothing else: each bumps the seat (seat.updated) instead (#635).
SEAT_BUMP_COMMANDS = frozenset(
    {"todo", "session", "mail-thread", "trail", "member", "trust", "invite", "move", "prune", "detach",
     "label-remove", "add", "remove"}
)


def _note_doing(c: Book, project: str, owner: str | None, command: str) -> None:
    """A command that writes nothing else bumps the seat (#635). Card 1207: it never writes doing."""
    if command not in SEAT_BUMP_COMMANDS or not owner:
        return
    try:
        from agent_coord.server.records import join as rec_join

        rec_join.touch(c._cn, project, owner)
    except Exception:
        try:
            c._cn.rollback()
        except Exception:
            pass


# Sitting-session hops that are not skill.md WALL verbs (card 970).
SESSION_HOPS = frozenset({"tw.event", "tw.reconcile"})

HANDLERS = {
    "wake-done": _h_wake_done,
    "inbox": _h_inbox,
    "rooms": _h_rooms,
    "todo": _h_todo,
    "session": _h_session,
    "report": _h_report,
    "project": _h_project,
    "join": _h_here,
    "label": _h_label_name,
    "label-add": _h_label,
    "label-remove": _h_label,
    "member": _h_member,
    "member-add": _h_member,
    "member-remove": _h_member,
    "rename": _h_rename,
    "retire": _h_retire,
    "delete": _h_delete,
    "restore": _h_restore,
    "purge": _h_purge,
    "roster": _h_roster,
    "reclaim": _h_reclaim,
    "reset": _h_reset,
    "send": _h_send,
    "reply": _h_reply,
    "mail-thread": _h_mail_thread,
    "mark": _h_mark,
    "assign": _h_assign,
    "claim": _h_claim,
    "open": _h_open,
    "park": _h_park,
    "unpark": _h_unpark,
    "unclaim": _h_yield,
    "pass": _h_pass,
    "glance": _h_glance,
    "hold": _h_hold,
    "drop": _h_drop,
    "score": _h_score,
    "attach": _h_attach,
    "move": _h_move,
    "prune": _h_prune,
    "detach": _h_detach,
    "add": _h_add_remove,
    "remove": _h_add_remove,
    "invite": _h_invite,
    "invite-seat": _h_invite_seat,
    "trust": _h_trust,
    "trail": _h_trail,
    "replace-body": _h_replace_body,
    "probe-delete": _h_probe_delete,
    "tw.event": _h_tw_event,
    "tw.reconcile": _h_tw_reconcile,
}

JOIN_TYPE_GONE = (
    "{command}: type join is gone; the activity is doing now (mill 0.7.16)."
    " This mill client is older than the office: pip install -U the-mill, then use doing."
)


def _refuse_join_type(command: str, body: dict[str, Any]) -> None:
    """#818: a TYPE of join comes only from a client older than the office.
    Refuse it plainly, before any handler or SQL, and name the upgrade."""
    if command == "join":
        return
    for key in ("type", "type_b", "kind"):
        if str(body.get(key) or "").strip().lower() == "join":
            raise CoordError(JOIN_TYPE_GONE.format(command=command or "mill"))


def unknown_command_message(command: str, client: str = "") -> str:
    """card 736: an unknown command names mill help.

    When the caller names a client version and it differs from this wall, say so.
    A matching version, or no client version, stays on the one help line.
    """
    name = " ".join(str(command or "").split()) or "(none)"
    text = f"unknown command {name}; mill help lists every command"
    client = " ".join(str(client or "").split())[:64]
    if not client:
        return text
    from agent_coord.install.packver import package_version

    wall = " ".join(str(package_version() or "").split())
    if wall and client != wall:
        text += f"; client {client} != wall {wall}"
    return text


def _renew_lease(c: Book, owner: str | None, command: str, body: dict[str, Any]) -> None:
    """Card 1140: a command that carries the live wake.lease token renews that lease
    (capped; an older token renews nothing). wake-done ends it instead."""
    token = str(body.get("lease") or "").strip()
    if not owner or not token or command == "wake-done":
        return
    try:
        from agent_coord.server import wake

        wake.lease_renew(getattr(c, "_cn", None), owner, token)
    except Exception:
        pass


def dispatch(c: Book, body: dict[str, Any], *, token: str = "", client_mill: str = "") -> Any:
    from agent_coord.client.outbound import WALL, canonical_command

    command = canonical_command(str(body.get("verb") or body.get("cmd") or ""))

    # Trusted-field hardening: a client cannot carry a server-internal key.
    # `host` on the HTTP path is set by guard.mark_host from the socket peer
    # before dispatch, so only `_`-prefixed internals are stripped here.
    for _k in [k for k in body.keys() if isinstance(k, str) and k.startswith("_")]:
        body.pop(_k, None)

    project_raw = str(body.get("project") or "").strip() or "the-mill"
    project = _project_alias(getattr(c, "_cn", None), _stored(project_raw))
    if body.get("project") and project != _stored(project_raw):
        body["project"] = project  # handlers that read the body see id 1's name too
    owner_raw = str(body.get("owner") or "").strip()
    owner = _stored(owner_raw) if owner_raw else None
    if command not in WALL and command not in SESSION_HOPS:
        raise CoordError(unknown_command_message(command, client_mill))
    _refuse_join_type(command, body)
    if command not in _rpc.OPEN_COMMANDS:
        from agent_coord.client.session_errors import (
            SESSION_INVALID_REJOIN,
            SESSION_TOKEN_REQUIRED,
        )

        if not token:
            raise CoordError(SESSION_TOKEN_REQUIRED)

        bearer = c.resolve_bearer(token)
        if not bearer:
            # Cleared token_hash, never connected, or stale local file
            raise CoordError(SESSION_INVALID_REJOIN)
        # Bearer-only: body/env OWNER is a hint. Mismatch does not 400 - force Bearer
        # so stale AGENT_COORD_OWNER cannot block inbox/session (Scout #392).
        # Spoof still impossible: actions run as Bearer desk only.
        owner = _stored(bearer)
        c._tokens[(project, owner)] = token
        c._guard_owner(project, owner, token, must_be_present=True)
        # HTTP desk-acting cut: commands are JSON RPC on the sitting /ws only.
        _rpc._require_live_ws(owner)
    else:
        # OPEN_COMMANDS (join) mint a desk with no bearer; gate by the office door.
        _rpc._require_join_authorized(c, body, token)
    fn = HANDLERS.get(command)
    if fn is None:
        raise CoordError(unknown_command_message(command, client_mill))
    # #504: redact secrets at mill-wall choke point (CLI cannot bypass)
    from agent_coord.server.redact import WRITE_COMMANDS, scrub_request_body

    if command in WRITE_COMMANDS or canonical_command(command) in WRITE_COMMANDS:
        scrub_request_body(body)
    try:
        from agent_coord.helpers.activity_label import run_labeled

        out = run_labeled(
            c, command, body, owner,
            lambda: _run_command(c, fn, command, body, project, owner),
        )
        try:
            from agent_coord.server import wake_first

            wake_first.note_rpc(owner, command, ok=True)
        except Exception:
            pass
        try:
            from agent_coord.server import wasted_wake

            wasted_wake.note_rpc(owner, command, ok=True)
        except Exception:
            pass
        try:
            from agent_coord.server import commands_to_done

            commands_to_done.note_card(owner, command, out, body=body)
        except Exception:
            pass
        try:
            from agent_coord.server import hold_blocked

            hold_blocked.note_hold(owner, command, out, body=body)
        except Exception:
            pass
        try:
            from agent_coord.server import nest_sor

            nest_sor.note_nest(owner, command, out, body=body)
        except Exception:
            pass
        try:
            from agent_coord.server import mail_sor

            mail_sor.note_mail(owner, command, out, body=body)
        except Exception:
            pass
        _rpc._note_doing(c, project, owner, command)
        _renew_lease(c, owner, command, body)
        if owner:
            c.acting_desk = owner
        return out
    except Exception:
        try:
            from agent_coord.server import wake_first

            wake_first.note_rpc(owner, command, ok=False)
        except Exception:
            pass
        raise


_RPC_DONE: OrderedDict[tuple[str, str], Any] = OrderedDict()


_RPC_FLIGHT: dict[tuple[str, str], threading.Event] = {}


_RPC_LOCK = threading.Lock()

_RPC_CAP = 512


def rpc_remembered(desk: str, req_id: str) -> tuple[bool, Any]:
    key = (desk, req_id)
    with _RPC_LOCK:
        if key not in _RPC_DONE:
            return False, None
        _RPC_DONE.move_to_end(key)
        return True, _RPC_DONE[key]


def rpc_claim(desk: str, req_id: str) -> str:
    """owner runs the command. wait means it is in flight. done means the result is cached."""
    key = (desk, req_id)
    with _RPC_LOCK:
        if key in _RPC_DONE:
            return "done"
        if key in _RPC_FLIGHT:
            return "wait"
        _RPC_FLIGHT[key] = threading.Event()
        return "owner"


def rpc_wait(desk: str, req_id: str, timeout: float = 30.0) -> None:
    key = (desk, req_id)
    with _RPC_LOCK:
        ev = _RPC_FLIGHT.get(key)
    if ev is not None:
        ev.wait(timeout)


def rpc_finish(desk: str, req_id: str, result: Any) -> None:
    key = (desk, req_id)
    with _RPC_LOCK:
        _RPC_DONE[key] = result
        _RPC_DONE.move_to_end(key)
        while len(_RPC_DONE) > _RPC_CAP:
            _RPC_DONE.popitem(last=False)
        ev = _RPC_FLIGHT.pop(key, None)
    if ev is not None:
        ev.set()


def rpc_abort(desk: str, req_id: str) -> None:
    key = (desk, req_id)
    with _RPC_LOCK:
        ev = _RPC_FLIGHT.pop(key, None)
    if ev is not None:
        ev.set()


# Card 1223 part B: tw stamps its run's watch id on each call a run's descendant forwards through
# the per-run endpoint. The session hops (tw.event, tw.reconcile) carry watch ids of their own.
def _take_run_tag(command: str, body: dict[str, Any]) -> str:
    if command in SESSION_HOPS or "watch_id" not in body:
        return ""
    from agent_coord.server.records import doing as rec_doing

    return rec_doing.call_watch_id(body.pop("watch_id"))


def _open_run_call(c: Book, owner: str, wid: str) -> None:
    """The tagged call's run must be live before the command runs (an ended run or the cap refuses)."""
    from agent_coord.server.records import doing as rec_doing
    from agent_coord.server.records.db import in_request_tx, request_tx

    def run() -> None:
        rec_doing.open_call(c._cn, owner, wid)

    run() if in_request_tx(c._cn) else request_tx(c._cn, run)


def _note_run_call(c: Book, owner: str, wid: str, command: str, exc: BaseException | None = None) -> None:
    """One tw_call row on the run: the command word and its outcome. A failed record never changes the reply."""
    from agent_coord.server.records import doing as rec_doing
    from agent_coord.server.records.db import request_tx

    err = "" if exc is None else ("refused" if isinstance(exc, CoordError) else "error")
    try:
        request_tx(c._cn, lambda: rec_doing.note_call(c._cn, owner, wid, command, exc is None, err))
    except Exception as e:
        _log.warning("tw_call not recorded desk=%s cmd=%s err=%s", owner, command, type(e).__name__)


def dispatch_ws(
    c: Book,
    desk: str,
    command: str,
    args: dict[str, Any] | None = None,
    req_id: str | None = None,
    *,
    peer: str = "",
    forwarded: bool = False,
    client_mill: str = "",
) -> Any:
    """Run a desk-acting command. A failed call logs id, command, and class (card 1238)."""
    try:
        return _dispatch_ws(
            c, desk, command, args, req_id,
            peer=peer, forwarded=forwarded, client_mill=client_mill,
        )
    except Exception as exc:
        # The exception text can carry a secret. The id joins this line to the client failure.
        _log.warning(
            "failed rpc id=%s command=%s class=%s",
            str(req_id or ""),
            str(command or ""),
            type(exc).__name__,
        )
        raise


def _dispatch_ws(
    c: Book,
    desk: str,
    command: str,
    args: dict[str, Any] | None = None,
    req_id: str | None = None,
    *,
    peer: str = "",
    forwarded: bool = False,
    client_mill: str = "",
) -> Any:
    """Run a desk-acting command for the sitting /ws desk. Identity is desk, not body owner.

    A repeated req_id returns the first result and does not run the command again (#137).
    """
    from agent_coord.client.outbound import WALL, canonical_command

    v = canonical_command(str(command or ""))
    if not v:
        raise CoordError("ws rpc: command required")
    if v in _rpc.OPEN_COMMANDS or v == "join":
        raise CoordError("join stays HTTP only; not a /ws RPC command")
    if v not in WALL and v not in SESSION_HOPS:
        raise CoordError(unknown_command_message(v, client_mill))
    owner = _rpc.desk_name(desk)
    if not owner:
        raise CoordError("ws rpc: desk required")
    body = dict(args or {})
    body.pop("owner", None)
    body.pop("--owner", None)
    # Trusted-field hardening (#sec): never trust a server-only key from the
    # client. `host` (the Admin office-host marker) is re-set below only from a
    # verified loopback transport peer, never from the /ws args.
    _rpc._strip_server_only(body)
    _refuse_join_type(v, body)
    run_wid = _take_run_tag(v, body)
    from agent_coord.server.admin.guard import mark_host

    if peer and not forwarded:
        mark_host(body, peer)
    body["verb"] = v
    project_raw = str(body.get("project") or "").strip() or "the-mill"
    project = _project_alias(getattr(c, "_cn", None), _stored(project_raw))
    if body.get("project") and project != _stored(project_raw):
        body["project"] = project  # handlers that read the body see id 1's name too
    fn = HANDLERS.get(v)
    if fn is None:
        raise CoordError(unknown_command_message(v, client_mill))
    from agent_coord.server.redact import WRITE_COMMANDS, scrub_request_body

    if v in WRITE_COMMANDS or canonical_command(v) in WRITE_COMMANDS:
        scrub_request_body(body)
    rid = str(req_id or "").strip()
    owns_id = False
    if rid:
        remembered, cached = rpc_remembered(owner, rid)
        if remembered:
            return cached
        state = rpc_claim(owner, rid)
        if state == "done":
            remembered, cached = rpc_remembered(owner, rid)
            if remembered:
                return cached
        elif state == "wait":
            rpc_wait(owner, rid, 30.0)
            remembered, cached = rpc_remembered(owner, rid)
            if remembered:
                return cached
            raise CoordError("ws rpc: duplicate request still running")
        else:
            owns_id = True
    opened = False
    try:
        if run_wid:
            _open_run_call(c, owner, run_wid)
            opened = True
        from agent_coord.helpers.activity_label import run_labeled

        out = run_labeled(
            c, v, body, owner,
            lambda: _run_command(c, fn, v, body, project, owner),
        )
        if opened:
            opened = False  # noted once: a later error in the bookkeeping below is not a second call
            _note_run_call(c, owner, run_wid, v)
        try:
            from agent_coord.server import wake_first

            wake_first.note_rpc(owner, v, ok=True)
        except Exception:
            pass
        try:
            from agent_coord.server import wasted_wake

            wasted_wake.note_rpc(owner, v, ok=True)
        except Exception:
            pass
        try:
            from agent_coord.server import commands_to_done

            commands_to_done.note_card(owner, v, out, body=body)
        except Exception:
            pass
        try:
            from agent_coord.server import hold_blocked

            hold_blocked.note_hold(owner, v, out, body=body)
        except Exception:
            pass
        try:
            from agent_coord.server import nest_sor

            nest_sor.note_nest(owner, v, out, body=body)
        except Exception:
            pass
        try:
            from agent_coord.server import mail_sor

            mail_sor.note_mail(owner, v, out, body=body)
        except Exception:
            pass
        _rpc._note_doing(c, project, owner, v)
        _renew_lease(c, owner, v, body)
        if owner:
            c.acting_desk = owner
        if owns_id:
            rpc_finish(owner, rid, out)
        return out
    except Exception as exc:
        if opened:
            _note_run_call(c, owner, run_wid, v, exc)
        if owns_id:
            rpc_abort(owner, rid)
        try:
            from agent_coord.server import wake_first

            wake_first.note_rpc(owner, v, ok=False)
        except Exception:
            pass
        raise
