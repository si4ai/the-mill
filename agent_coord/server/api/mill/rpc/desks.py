# -*- coding: utf-8 -*-
"""desks, seats, joins and the roster/member/rename/retire/reset commands.

Also the join door (token mint, delivery, the live-ws gate) and `_poke`, the
watcher push every write command ends with. Tests patch `_poke` on the package.
"""
from __future__ import annotations

import secrets
from datetime import datetime
from typing import Any

from agent_coord.client.tokens import token_hash
from agent_coord.const import (
    CONST_ADMIN,
    CONST_DESK,
    CONST_ROSTER,
)
from agent_coord.helpers.errors import CoordError
from agent_coord.server.book import Book

import agent_coord.server.api.mill.rpc as _rpc
from .rosters import _live_projects, _office, _project_alias, _stored

OPEN_COMMANDS = frozenset({"join"})

# Keys the server alone may set on a request body. A client must never supply
# them: `host` is the office-host (loopback) marker the Admin gate trusts, and
# any `_`-prefixed key is server-internal (for example the redaction marker).
# Both HTTP and /ws strip these from client input before a handler runs; the
# server re-sets `host` from the verified transport peer where it applies.
_SERVER_ONLY_KEYS = frozenset({"host"})


def _strip_server_only(body: dict[str, Any]) -> None:
    """Drop server-only keys a client tried to inject (trusted-field spoofing)."""
    if not isinstance(body, dict):
        return
    for key in list(body.keys()):
        if key in _SERVER_ONLY_KEYS or (isinstance(key, str) and key.startswith("_")):
            body.pop(key, None)


def _join_credential(body: dict[str, Any], token: str) -> str:
    """The credential a join presents: the Bearer, else the body token (seat)."""
    cand = (token or "").strip()
    if cand:
        return cand
    return str(body.get("token") or "").strip()


def _require_join_authorized(c: Book, body: dict[str, Any], token: str) -> None:
    """Gate new-desk minting by the office door (#sec S-2).

    A path or ip office is open by configuration, so door.check returns True and
    join needs no credential (the existing open-house behavior). An invite,
    directory, or iam office requires either a valid door credential (invite key
    or human/agent bearer) or a pre-provisioned seat token. The loopback office
    host (installer) always may join: mark_host set host=True from the socket
    peer, never from client args.
    """
    if body.get("host") is True:
        return
    cand = _join_credential(body, token)
    from agent_coord.server.admin import door

    try:
        if door.check(cand):
            return
    except Exception:
        pass
    if cand:
        try:
            from agent_coord.server.admin.seats import seat_known

            if seat_known(cand):
                return
        except Exception:
            pass
    from agent_coord.client.session_errors import SESSION_JOIN_DENIED

    raise CoordError(SESSION_JOIN_DENIED)


def _require_live_ws(owner: str | None) -> None:
    """HTTP desk-acting commands are refused. Commands run as JSON RPC on sitting /ws.

    owner is unused; kept so existing monkeypatches stay compatible.
    """
    from agent_coord.client.session_errors import SESSION_WS_RPC_ONLY

    raise CoordError(SESSION_WS_RPC_ONLY)


def _poke(
    c: Book, typ: str, nid: Any, command: str, *, owner: str | None = None, fresh: bool = False
) -> None:
    """Same HTTPS request: SELECT watchers -> Hub. Hint = type.upper(). Never raises.

    owner is the acting desk: it gets no hint for its own change; other watchers
    still do. fresh stamps the hint time now, for a write (a label) that leaves
    the activity row's time alone (0.7.4, card #280).
    """
    if not nid:
        return
    from agent_coord.server.records.db import after_commit

    # #818: inside a request transaction the pokes wait for its commit.
    after_commit(c._cn, lambda: _poke_now(c, typ, nid, command, owner=owner, fresh=fresh))


def _poke_now(c: Book, typ: str, nid: Any, command: str, *, owner: str | None, fresh: bool) -> None:
    try:
        from agent_coord.server.push import fanout

        when = ""
        if fresh:
            from agent_coord.server.records.db import scalar

            when = str(scalar(c._cn, "SELECT NOW(6)") or "")
        fanout(c._cn, typ, int(nid), typ.upper(), skip_desk=_stored(owner or ""), when=when)
    except Exception as e:
        try:
            from agent_coord.server.push import mill_admin_alert

            mill_admin_alert(c._cn, f"{command} fanout: {e}", command=command)
        except Exception:
            pass


def _issue_here(c: Book, body: dict[str, Any]) -> dict[str, Any]:
    """Mint a mill access token. Laptop stores it; mill-wall stores the hash."""
    from agent_coord.server.records import join as rec_join

    project_raw = str(body.get("project") or "").strip()
    owner_raw = str(body.get("owner") or "").strip()
    if not project_raw or not owner_raw:
        raise CoordError("join: project and owner required")
    project = _project_alias(getattr(c, "_cn", None), _stored(project_raw))
    owner = _stored(owner_raw)
    role_raw = str(body.get("role") or "").strip()
    from agent_coord.server.admin.guard import is_admin_roster

    cn = getattr(c, "_cn", None)
    if role_raw and is_admin_roster(cn, role_raw):
        raise CoordError(
            f"{CONST_ROSTER} {CONST_ADMIN} is granted only by member-add on the office host"
        )
    role_s = _stored(role_raw) if role_raw else ""
    if role_s:
        from agent_coord.config import mill_catalog_open
        from agent_coord.server.records import name as rec_name

        rs = _stored(role_s)
        if rec_name.get(c._cn, rs, CONST_ROSTER) is None and not mill_catalog_open(CONST_ROSTER):
            raise CoordError("limited-trust: Admin mill create roster NAME --yes")
    # Join posts Office as a placeholder; the seat's one roster replaces it.
    # mill connect with no roster sends Office on purpose and keeps it.
    office = _office(c._cn)
    if project == office and body.get("placeholder"):
        seated = _rpc._seat_roster(c._cn, owner)
        # An Admin desk keeps Admin; its join row sits on Office (#674).
        if seated and seated != office and not is_admin_roster(cn, seated):
            project = seated
    # #674: join never adds a desk to the reserved Admin roster, in any spelling
    # the book resolves to it. mill_join_upsert refuses the same in SQL.
    if is_admin_roster(cn, project):
        _rpc._log.warning("join refused: project resolves to the Admin roster (desk %s)", owner[:64])
        raise CoordError(
            f"join: {CONST_ROSTER} {CONST_ADMIN} is not a join roster; "
            f"{CONST_ROSTER} {CONST_ADMIN} is granted only by member-add on the office host"
        )
    token = str(body.get("token") or "").strip() or secrets.token_urlsafe(24)
    rows = rec_join.upsert(
        c._cn,
        _stored(project),
        _stored(owner),
        _stored(role_s) if role_s else "",
        token_hash(token),
    )
    got = rows[0] if rows else {}
    registered = _stored(_stored(str(got.get("owner") or owner)))
    try:
        from agent_coord.server.records import member as rec_member

        rec_member.put_office(c._cn, owner)
    except Exception:
        pass
    did = got.get("desk_id")
    try:
        desk_id = int(did) if did is not None and str(did).strip() != "" else 0
    except (TypeError, ValueError):
        desk_id = 0
    out = {
        "group_id": project,
        "owner": registered,
        "role": role_s,
        "token": token,
    }
    if desk_id:
        out["desk_id"] = desk_id
    delivery = body.get("delivery")
    if isinstance(delivery, dict):
        # #618: after the upsert, so the seat token has authenticated this desk.
        out["wake"] = _join_delivery(c, registered, delivery)
    return out


def _join_delivery(c: Book, desk: str, delivery: dict[str, Any]) -> dict[str, Any]:
    """Set the desk's delivery on its join row (#618). websocket, or webhook URL + its own key.

    The webhook is test-fired once, and stored only on a 2xx; a failed test
    leaves the old state and raises the fix. The same URL and key again are a
    no-op (no second test POST). No answer, log line or error carries the URL
    path or the key.
    """
    from agent_coord.server import wake
    from agent_coord.server.records import join as rec_join

    mode = str(delivery.get("mode") or "").strip().lower()
    if mode == "websocket":
        rec_join.wake_off(c._cn, desk)
        return {"webhook": "off", "delivery": "websocket"}
    if mode != "webhook":
        raise CoordError("join: delivery is websocket or webhook")
    # Card 836: no --wake-on arms addressed; a room copy waits for the next connect.
    wake_on = str(delivery.get("wake_on") or wake.ADDRESSED).strip().lower()
    if wake_on not in wake.WAKE_ON:
        raise CoordError("join: --wake-on is addressed or all")
    try:
        url, host = wake.check_url(str(delivery.get("url") or ""))
        key = wake.normalize_key(str(delivery.get("key") or ""))
    except wake.WakeRefused as e:
        raise CoordError(str(e)) from None
    if rec_join.wake_target(c._cn, desk) == (url, key):
        # Same routine: no second test POST. #628: a new --wake-on alone is stored.
        if str(rec_join.wake_state(c._cn, desk).get("wake_on") or wake.ADDRESSED) != wake_on:
            rec_join.wake_arm(c._cn, desk, url, key, wake_on=wake_on)
        return {"webhook": "armed", "host": host, "test": "unchanged", "wake_on": wake_on}
    got = wake.test_fire(url, key, desk, roster=wake.desk_roster(c._cn, desk))
    if not got["ok"]:
        raise CoordError("join: webhook not armed: " + str(got.get("fix") or "test POST failed"))
    rec_join.wake_arm(c._cn, desk, url, key, wake_on=wake_on)
    return {"webhook": "armed", "host": host, "test": got["status"], "wake_on": wake_on}


def _connected_limit(body: dict[str, Any]) -> int | None:
    """Positive connected_limit, or None when that key was not sent.

    Released clients send limit=10 on every connected call, including history.
    That key is ignored here so a plain connected list stays whole. Below 1
    on the new key is a refusal.
    """
    if "connected_limit" not in body or body.get("connected_limit") in (None, ""):
        return None
    try:
        n = int(body.get("connected_limit"))
    except (TypeError, ValueError):
        raise CoordError("connected: --limit must be at least 1")
    if n < 1:
        raise CoordError("connected: --limit must be at least 1")
    return n


def _heartbeat_rank(view: dict[str, Any]) -> tuple[int, float]:
    """Newest heartbeat first. One key type, so mixed rows still sort."""
    hb = view.get("heartbeat")
    if isinstance(hb, datetime):
        return (0, -hb.timestamp())
    return (1, 0.0)


def _h_session(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    """`mill connected` (#274 word; RPC session). card 1207: each desk's current
    doings (live tw runs) and n, their count.

    ROSTER is optional (none = desks active in the last day; --all every desk;
    --desk X one desk). --history lists past doings (tw runs) instead, a page at a time.
    --limit N (card 647) is the wire key connected_limit: at most N live desks,
    newest heartbeat first. A body that only carries limit (a released client)
    is not capped and is not refused on --history.
    --run WATCH_ID (cards 1223 and 1239) lists that run of this desk (or of --who
    DESK) and the runs nested under it. Each run carries parent_watch_id.
    """
    from agent_coord.server.records import doing as rec_doing
    from agent_coord.server.records import join as rec_join

    roster = _stored(str(body.get("project") or "").strip())
    desk = _stored(str(body.get("desk") or "").strip())
    if desk:
        from agent_coord.server.records import name as rec_name

        if rec_name.get(c._cn, desk, CONST_DESK) is None:
            raise CoordError(f"connected: no desk {desk[:64]}")
    elif roster:
        _rpc._require_live_project(c._cn, roster, "connected")
    limit = _connected_limit(body)
    page = _rpc._doing_page(body.get("page"))
    run = str(body.get("run") or "").strip()
    if run:
        # Cards 1223 and 1239: that run, the runs nested under it, and each run's calls.
        if body.get("history") or body.get("since") or page or limit is not None or body.get("all") or roster:
            raise CoordError("connected --run WATCH_ID takes only --who DESK")
        return rec_doing.run_tree(c._cn, desk or (owner or ""), run)
    if body.get("history"):
        if limit is not None:
            raise CoordError("connected: --limit is for the live list, not --history")
        return _rpc._doing_history(c, body, desk)
    if body.get("since") or page:
        raise CoordError("connected: --since and --page go with --history")
    desks = [r for r in rec_doing.now(c._cn, desk, roster, bool(body.get("all"))) if r.get("part") == "desk"]
    names = [str(r.get("desk") or "") for r in desks]
    live = rec_doing.live_doings(c._cn, names)
    reach = rec_join.wake_reach(c._cn, names)  # card 1242
    views = [_desk_view(r, roster, live.get(n), reach.get(n)) for r, n in zip(desks, names)]
    if limit is None:
        return views
    views.sort(key=_heartbeat_rank)
    return views[:limit]


def _csv(raw: Any) -> list[str]:
    """A desk list from a JSON list or a comma string, blanks and repeats dropped, order kept."""
    items = raw if isinstance(raw, (list, tuple)) else str(raw or "").split(",")
    out: list[str] = []
    for x in items:
        x = str(x or "").strip()
        if x and x not in out:
            out.append(x)
    return out


def desk_report_view(c: Book, *, window: str = "", desks: Any = None, cards: Any = False, card_limit: Any = None) -> dict[str, Any]:
    """Card 1450: the per-desk report (records/desk_report.py) with each desk's live block from the same
    views `mill connected` and GET /api/v1/doing read. One answer for `mill report desk` and GET /api/v1/desk-report."""
    from agent_coord.server.records import desk_report as rec_report

    names = [_stored(n) for n in _csv(desks)]
    try:
        limit = rec_report.CARD_LIMIT if card_limit in (None, "") else int(card_limit)
        out = rec_report.read(c._cn, window=str(window or ""), desks=names or None, cards=bool(cards), card_limit=limit)
    except (ValueError, TypeError) as e:
        raise CoordError(f"report desk: {e}") from None
    live = {str(v.get("owner") or ""): v for v in _rpc._h_session(c, {"all": True}, "", None)}
    for row in out["desks"]:
        v = live.get(row["desk"]) or {}
        row["live"] = {
            "reach": v.get("reach") or "offline",
            "alive": bool(v.get("alive")),
            "running_runs": int(v.get("n") or 0),
            "sessions": len(v.get("sessions") or []),
        }
    return out


def _h_report(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    """`mill report desk` (card 1450): how each desk works its cards over a window. Read-only."""
    kind = str(body.get("kind") or "").strip().lower()
    if kind != "desk":
        raise CoordError("report: say what to report; the kind is desk (mill report desk)")
    return desk_report_view(c, window=body.get("window") or "", desks=body.get("desks"), cards=body.get("cards"),
                            card_limit=body.get("card_limit"))


def _age(seconds: Any) -> str:
    try:
        s = max(0, int(seconds))
    except (TypeError, ValueError):
        return ""
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m"
    if s < 86400:
        return f"{s // 3600}h"
    return f"{s // 86400}d"


def _item(typ: Any, nid: Any) -> str | None:
    return f"{typ}-{int(nid)}" if typ and nid is not None else None


def _desk_view(
    r: dict[str, Any], roster: str, live: dict[str, Any] | None = None, wake: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Card 1207 (wall-ui shape): n live doings and the newest DOINGS_CAP of them.

    Card 1242: reach is connect (a live /ws), wake (no /ws, webhook armed and its
    wakes not failing, #838) or offline; last_wake is the newest lease ring (UTC) or None.
    """
    from agent_coord.lib.observe import heartbeat_flags
    from agent_coord.server.push import desk_sitting
    from agent_coord.server.wake import wake_healthy

    who = _stored(r.get("desk") or "")
    hb = r.get("heartbeat")
    sitting = desk_sitting(who)
    # Card 985: a live /ws counts as alive even when seat.updated is old.
    alive, stale = heartbeat_flags(hb, sitting=sitting)
    out: dict[str, Any] = {"owner": who, "heartbeat": hb, "alive": alive, "stale": stale}
    wake = wake or {}
    if sitting:
        out["reach"] = "connect"
    elif wake.get("armed") and wake_healthy(who):
        out["reach"] = "wake"
    else:
        out["reach"] = "offline"
    out["last_wake"] = wake.get("last_wake")
    if roster:
        out["project_id"] = roster
    live = live or {"n": 0, "doings": []}
    out["n"] = int(live.get("n") or 0)
    out["doings"] = list(live.get("doings") or [])
    # Card 1448: the child sessions under this desk's live connect, the same rows
    # for `mill connected` and the Wall (GET /api/v1/doing reads this view).
    from agent_coord.server.desk_sessions import for_desk

    out["sessions"] = for_desk(who, out["doings"]) if sitting else []
    return out


def _h_project(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    """Read only. A live project returns the live list; anything else refuses (#237).

    dispatch fills an empty project with a default, so this reads the raw body.
    """
    who = _stored(str(body.get("project") or ""))
    command = str(body.get("for") or "connect").strip() or "connect"
    if command not in ("connect", "inbox", "hold"):
        command = "connect"
    _rpc._require_live_project(c._cn, who, command)
    return {"ok": True, "project": who, "projects": _live_projects(c._cn)}


def _h_here(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    return _issue_here(c, body)


def _mail_role_admin(c: Book, project: str, owner: str | None, target: str, *, added: bool) -> None:
    """Tell the desk. Same send path as mill send, including the MAIL fanout."""

    text = (
        "You are an Admin on this office."
        if added
        else "You are no longer an Admin on this office."
    )
    _rpc._h_send(
        c,
        {"src": owner or "", "project": project, "dst": _stored(target), "body": text},
        project,
        owner,
    )


def _member_row(row: dict[str, Any] | None, *, desk: str, roster: str, op: str) -> dict[str, Any]:
    """Shape a member-add/remove row: desk, roster, op, and members (name.n), never bare n (#914)."""
    raw = dict(row or {})
    n = raw.pop("n", None)
    out: dict[str, Any] = {"desk": desk or _stored(raw.pop("desk", "")), "roster": roster, "op": op}
    raw.pop("op", None)
    for k, v in raw.items():
        if k == "desk":
            continue
        out[k] = v
    if n is not None:
        try:
            out["members"] = int(n)
        except (TypeError, ValueError):
            out["members"] = n
    return out


def _h_member(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    from agent_coord.server.records import member as rec_member
    from agent_coord.client.outbound import canonical_command
    from agent_coord.server.admin.guard import require_admin

    command = canonical_command(str(body.get("verb") or ""))
    if command == "member":
        if body.get("all"):
            return rec_member.list_rosters(c._cn)
        return rec_member.select(c._cn, "", owner or "")
    group = str(body.get("group") or "")
    if not group:
        raise CoordError("mill member-add/remove: group required")
    target = _stored(str(body.get("desk") or owner or ""))
    self_desk = _stored(owner or "")
    g = _stored(group)
    # #675: the name table matches any case or accent, so gate on the roster the
    # name resolves to, not the raw string. SQL refuses Admin on the generic path.
    from agent_coord.server.admin.guard import is_admin_roster

    admin_slot = bool(g) and is_admin_roster(getattr(c, "_cn", None), g)
    if admin_slot:
        g = CONST_ADMIN
    if admin_slot and not body.get("host"):
        raise CoordError(f"{CONST_ROSTER} {CONST_ADMIN}: office host only (loopback)")
    if admin_slot and command == "member-remove":
        require_admin(c._cn, owner or "")
    elif not admin_slot and target != self_desk:
        from agent_coord.server.admin.guard import require_admin_if_limited

        require_admin_if_limited(c._cn, owner or "")
    was_admin = False
    if admin_slot:
        from agent_coord.server.admin.guard import is_role_admin

        was_admin = is_role_admin(c._cn, target)
    slot_kind = CONST_ROSTER
    if command == "member-add":
        if admin_slot:
            rows = rec_member.put_admin(c._cn, target)
        else:
            rows = rec_member.put(c._cn, g, target, slot_kind)
        # Name the desk and roster, not only ids (#274).
        rows = [_member_row(r, desk=target, roster=g, op="added") for r in (rows or [])]
        if admin_slot and not was_admin:
            _mail_role_admin(c, project, owner, target, added=True)
    else:
        if admin_slot:
            rows = rec_member.delete_admin(c._cn, target)
        else:
            rows = rec_member.delete(c._cn, g, target, slot_kind)
        # #914: name the roster desk count as members (not bare n).
        rows = [_member_row(r, desk=target, roster=g, op="removed") for r in (rows or [])]
        if admin_slot and was_admin:
            _mail_role_admin(c, project, owner, target, added=False)
    return rows


def _seat_hash(c: Book, project: str, owner: str | None) -> str | None:
    """The acting desk's own seat token hash (0.8.0): sp_name_rename / sp_name_retire let a
    desk act on itself only with it.

    HTTP dispatch stores the bearer on c._tokens. Live /ws (dispatch_ws) does not:
    the desk is already seated on the socket. Fall back to the seat row's stored
    hash so self-retire/rename still pass the SP's v_self check (card 974).
    """
    who = _stored(owner or "")
    tok = (getattr(c, "_tokens", None) or {}).get((project, who))
    if tok:
        return token_hash(tok)
    if not who:
        return None
    from agent_coord.server.records import join as rec_join

    stored = rec_join.token_hash_for_desk(c._cn, who)
    return stored or None


def _h_rename(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    from agent_coord.server.records import name as rec_name
    from agent_coord.server.admin import catalog as admin_cat

    if str(body.get("name_type") or "").strip().lower() == "todo":
        return _rpc._todo_rename_one(c, body, project, owner)
    old = str(body.get("old") or "").strip()
    new = str(body.get("new") or "").strip()
    if body.get("yes"):
        rows = admin_cat.rename(c._cn, owner or "", body)
    else:
        old_d, new_d = _stored(old), _stored(new)
        if _stored(owner or "") != old_d:
            raise CoordError("mill rename: hash owns this desk only")
        rows = rec_name.rename(c._cn, old_d, new_d, "desk", by=old_d, by_hash=_seat_hash(c, project, owner))
    return rows


def _h_retire(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    from agent_coord.server.records import name as rec_name
    from agent_coord.server.admin import catalog as admin_cat
    from agent_coord.server import wake

    if str(body.get("name_type") or "").strip().lower() == "todo":
        return _rpc._each_need(body.get("need"), lambda n: _rpc._todo_retire_one(c, n, project, owner, back=False))
    raw = str(body.get("slug") or owner or "").strip()
    from agent_coord.server.records import hold as rec_hold

    if body.get("yes"):
        # Admin retire of a desk (or other name): when it is a desk, poke freed holds.
        slug_guess = _stored(str(body.get("slug") or body.get("name") or raw or ""))
        freed: list[int] = []
        if slug_guess:
            freed = [int(r["id"]) for r in (rec_hold.find(c._cn, desk=slug_guess, held=True) or []) if r.get("id")]
        rows = admin_cat.retire(c._cn, owner or "", body)
        # #892: retire desk ends the wake lease (no trailing POST).
        kind = str(body.get("name_type") or "").strip().lower()
        if slug_guess and kind in ("", "desk"):
            wake.gate_clear(slug_guess, cn=c._cn)
        _rpc._poke_freed_holds(c, freed, owner=owner)
    else:
        slug_s = _stored(raw)
        if _stored(owner or "") != slug_s:
            raise CoordError("mill retire: hash owns this desk only")
        freed = [int(r["id"]) for r in (rec_hold.find(c._cn, desk=slug_s, held=True) or []) if r.get("id")]
        rows = rec_name.retire(c._cn, slug_s, "desk", by=slug_s, by_hash=_seat_hash(c, project, owner))
        # #892: self-retire desk ends the wake lease.
        wake.gate_clear(slug_s, cn=c._cn)
        _rpc._poke_freed_holds(c, freed, owner=owner)
    return rows


def _h_roster(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    from agent_coord.server.admin import catalog as admin_cat

    return admin_cat.put_roster(c._cn, owner or "", body)


def _h_reclaim(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    from agent_coord.server.admin import catalog as admin_cat

    if str(body.get("name_type") or "").strip().lower() == "todo":
        return _rpc._each_need(body.get("need"), lambda n: _rpc._todo_retire_one(c, n, project, owner, back=True))
    rows = admin_cat.reclaim(c._cn, owner or "", body)
    return rows


def _h_reset(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    from agent_coord.server.records import hold as rec_hold
    from agent_coord.server.records import join as rec_join
    from agent_coord.server.admin.guard import require_admin
    from agent_coord.server import wake

    require_admin(c._cn, owner or "")
    if body.get("dead") or body.get("prune_dead"):
        return rec_join.prune_dead(c._cn)
    who = str(body.get("desk") or "")
    if not who:
        raise CoordError("reset: desk required (or --dead to count seats with no token_hash)")
    # Card 881: capture hold ids before release so watchers get a drop-shaped hint.
    desk = _stored(who)
    freed = [int(r["id"]) for r in (rec_hold.find(c._cn, desk=desk, held=True) or []) if r.get("id")]
    rows = rec_join.reset(c._cn, _stored(project), desk, by=_stored(owner) if owner else None)
    # #892: drop the in-memory wake lease so the next holder is not coalesced.
    wake.gate_clear(desk, cn=c._cn)
    _rpc._poke_freed_holds(c, freed, owner=owner)
    return {"ok": True, "reset": rows}


def _h_trust(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    """Office trust. Read is any seated desk. Set is Admin, from anywhere."""
    from agent_coord.config import mill_trust, set_mill_trust
    from agent_coord.server.admin.guard import require_admin

    level = str(body.get("level") or body.get("trust") or "").strip().lower()
    if not level:
        return {"trust": mill_trust()}
    if level not in ("high", "limited"):
        raise CoordError("mill trust: high or limited")
    require_admin(c._cn, owner or "")
    # 0.8.0 (schema-design.md section 9): config.toml first, then b_trust() from it. If the
    # function cannot be re-created, the file goes back, so the two never disagree.
    from agent_coord.config import config_path
    from agent_coord.server.records.trust_fn import init_trust_fn

    path = config_path()
    before = path.read_bytes() if path.is_file() else None
    set_mill_trust(level)
    try:
        init_trust_fn(c._cn, level)
    except Exception:
        if before is None:
            path.unlink(missing_ok=True)
        else:
            path.write_bytes(before)
        raise
    return {"ok": True, "trust": level}


def _h_invite_seat(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    """Mint one agent seat invite URL (ready). Admin agent Bearer; humans use HTTP.

    Project is body.project (--project) when set; else that desk's one project
    membership. Never the minter's connect project (#252).
    """
    from agent_coord.server.admin.guard import require_invite_seat_mint
    from agent_coord.server.admin.seats import mint_seat

    require_invite_seat_mint(c._cn, owner or "", human_ok=False)
    desk = str(body.get("desk") or body.get("target") or "").strip()
    if not desk:
        raise CoordError("invite-seat: desk required")
    from agent_coord.server.admin.seats import resolve_seat_roster

    proj = resolve_seat_roster(c._cn, desk, str(body.get("project") or ""))
    return mint_seat(
        c._cn,
        desk=desk,
        project=proj,
        created_by=owner or "",
    )


def _h_invite(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    """Invite board lives in the book. The wall runs it; the client does not open MySQL."""
    from agent_coord.server.admin import door as door_mod
    from agent_coord.server.admin.guard import require_admin

    require_admin(c._cn, owner or "")
    lan = body.get("lan_only")
    if lan not in (None, ""):
        from agent_coord.server.netbind import set_lan_only

        on = str(lan).strip().lower() not in ("off", "0", "false", "no")
        return set_lan_only(on)
    if body.get("door"):
        return door_mod.set_door(str(body.get("door") or ""), rotate=bool(body.get("rotate")))
    if body.get("ttl") and body.get("ttl_for"):
        return door_mod.set_key_ttl(str(body.get("ttl_for") or ""), body.get("ttl"))
    if body.get("mint") or body.get("rotate"):
        return door_mod.mint_key(
            label=str(body.get("label") or ""),
            ttl=body.get("ttl") or None,
            created_by=owner or "",
        )
    if body.get("enable"):
        return door_mod.enable_key(str(body.get("enable") or ""))
    if body.get("revoke"):
        return door_mod.revoke_key(str(body.get("revoke") or ""))
    return door_mod.board_packet()
