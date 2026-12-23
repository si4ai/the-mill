# -*- coding: utf-8 -*-
"""mail commands: inbox, send, reply, mail-thread, mark, rooms, delete, restore,
purge and replace-body, with the presence and redaction helpers they share.
"""
from __future__ import annotations

import secrets
from typing import Any

from agent_coord.const import (
    CONST_DESK,
    CONST_MAIL,
    CONST_ROSTER,
)
from agent_coord.helpers.errors import CoordError
from agent_coord.helpers.ident import desk as desk_stem
from agent_coord.server.book import Book

import agent_coord.server.api.mill.rpc as _rpc
from .rosters import _connect_roster, _live_dest_kind, _next, _stored

def _h_inbox(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    from agent_coord.helpers import activity_label as al
    from agent_coord.server.records import mail as rec_mail
    from agent_coord.server.records.name import by_id as name_by_id

    lim = int(body.get("limit") or 100)
    if not owner:
        raise CoordError("inbox: owner required")
    desk_raw = str(body.get("dst") or owner or "").strip()
    if not desk_raw:
        raise CoordError("inbox: dest required")
    desk = _stored(desk_raw)
    self_desk = _stored(owner)
    if desk != self_desk:
        raise CoordError(
            "inbox: dest must be the Bearer desk (cannot read/mark another desk's mail)"
        )
    # A fetch does not mark handled. A crash after this read loses nothing (#195).
    unread_only = not bool(body.get("all"))

    # The page is cut and ordered in SQL from mail_to idx_desk_unread: unread is
    # the newest `lim` unread, newest first (card 846); --all is the newest `lim`, newest
    # first. Bodies come on the same rows.
    page = max(1, lim or 100)
    # Card 1260: --label narrows the letters in SQL before the page is cut, so an older
    # labelled letter is found. activity_label still filters and stamps the reply.
    label_sets = None
    asked_labels = al.asked(body)
    if asked_labels:
        label_sets = al.label_id_sets(
            c._cn, al.resolve(c._cn, asked_labels), any_mode=bool(body.get("label_any"))
        )
    kept = rec_mail.inbox(
        c._cn,
        _stored(desk),
        all_mail=not unread_only,
        limit=page,
        label_sets=label_sets,
        label_any=bool(body.get("label_any")),
    )
    mids = [int(r["id"]) for r in kept]
    dests = rec_mail.tos_by_id(c._cn, mids) if mids else {}
    crumbs_by = rec_mail.tree_crumbs_batch(c._cn, mids) if mids else {}
    out = []
    for rec in kept:
        mid = int(rec["id"])
        pub = rec_mail.public_mail(
            dict(rec), dests.get(mid) or [], crumbs=crumbs_by.get(mid) or None
        )
        out.append(pub)
    return out


def _offline_warning(desks: list[str]) -> str:
    """One line listing desks that were not sitting (#152)."""
    tail = "(not on Hub / no recent join); mail is stored until they connect"
    if len(desks) == 1:
        return f"desk {desks[0]!r} looks offline {tail}"
    listed = ", ".join(repr(name) for name in desks)
    return f"desks {listed} look offline {tail}"


def _webhook_wake_line(rows: list[tuple[str, str | None]]) -> str:
    """Card 1277: an armed desk will wake by webhook. Last stamp only when the book has one."""
    parts: list[str] = []
    for name, last in rows:
        bit = repr(name)
        if last:
            bit = f"{bit} (last {last})"
        parts.append(bit)
    noun = "desk" if len(parts) == 1 else "desks"
    listed = parts[0] if len(parts) == 1 else ", ".join(parts)
    return f"{noun} {listed} will wake by webhook"


def _webhook_fail_line(rows: list[tuple[str, str]]) -> str:
    """Card 1277: a recent failure replaces the wake line. The note is the server's own run text."""
    parts = [f"{name!r} {note}" for name, note in rows]
    if len(parts) == 1:
        return f"desk {parts[0]}"
    return "desks " + "; ".join(parts)


def _presence_lines(c: Book, offline: list[str]) -> list[str]:
    """Card 1277: split the offline list by the book.

    Armed is the seat webhook (wake_reach). A desk with no wake keeps the offline
    line. An armed desk says it will wake by webhook, unless the server still has
    a failing run (fail_note), in which case that failure is the line.
    A reach miss leaves the old offline line.
    """
    if not offline:
        return []
    names: list[str] = []
    seen: set[str] = set()
    for name in offline:
        if name in seen:
            continue
        seen.add(name)
        names.append(name)
    try:
        from agent_coord.server.records import join as rec_join

        reach = rec_join.wake_reach(c._cn, names) or {}
    except Exception:
        reach = {}
    from agent_coord.server.wake import fail_note

    quiet: list[str] = []
    waking: list[tuple[str, str | None]] = []
    failing: list[tuple[str, str]] = []
    for name in names:
        row = reach.get(name) or {}
        if not row.get("armed"):
            quiet.append(name)
            continue
        note = ""
        try:
            note = str(fail_note(name) or "")
        except Exception:
            note = ""
        if note:
            failing.append((name, note))
            continue
        last = row.get("last_wake")
        waking.append((name, str(last) if last else None))
    lines: list[str] = []
    if quiet:
        lines.append(_offline_warning(quiet))
    if waking:
        lines.append(_webhook_wake_line(waking))
    if failing:
        lines.append(_webhook_fail_line(failing))
    return lines


def _offline_dests(c: Book, project: str, resolved, via_roster) -> list[str]:
    """Explicit desk targets that look offline, in send order (#152).

    Not sitting in a push room and no seat touched in the last 10 minutes. One
    seat read for the whole dest list, by desk id (#176, F23). It used to be the
    project's full seat list (activity JSON per seat) scanned in python.
    """
    from datetime import datetime

    from agent_coord.server.records import join as rec_join
    from agent_coord.server.records import name as rec_name

    offline: list[str] = []
    looked: list[tuple[str, int | None]] = []
    for kind_a, to in resolved:
        if kind_a != CONST_DESK or to in via_roster:
            continue
        try:
            from agent_coord.server.push import HUB

            desk_id = rec_name.get(c._cn, to, CONST_DESK)
            room_key = desk_stem(to)
            if desk_id is not None and room_key and room_key in (HUB.rooms or {}):
                continue
            looked.append((to, None if desk_id is None else int(desk_id)))
        except Exception:
            pass
    seats: dict[int, Any] | None = None
    if any(d is not None for _to, d in looked):
        try:
            seats = rec_join.seen(c._cn, _stored(project), [d for _to, d in looked if d is not None])
        except Exception:
            seats = None
    for to, desk_id in looked:
        fresh = False
        if desk_id is not None:
            if seats is None:
                continue
            upd = seats.get(desk_id)
            if upd is not None:
                try:
                    age = (datetime.now() - upd.replace(tzinfo=None)).total_seconds()
                except Exception:
                    age = 99999
                fresh = age <= 600
        if not fresh:
            offline.append(_stored(to))
    return offline


def _h_send(
    c: Book, body: dict[str, Any], project: str, owner: str | None, *, room_only: set[str] | None = None
) -> Any:
    """Speak. Letter body + mail_tos[{deskId}].

    Accept mail_tos in body, or dst (comma To). Top-level roster /
    --roster = sender tag (mail.roster_id); omitted, the letter's
    project (the seat's project when the body names none, #241). A dest roster
    is not stored: mail_to is the dest name, opened, and receipt.
    To is *, a project name, project:role, a desk name, or a session role.
    Host room: body name/tree/room (CLI --name) is the plan name.
    Multi-To alone does NOT open a room. Room cast = sender ∪ mail_tos.

    room_only (#627) is set only by reply: the dests that get this letter as
    room members (reply-all), not by name. A client body cannot set it.
    """

    from agent_coord.client.outbound.addressing import parse_mail_to
    from agent_coord.server.records import mail as rec_mail
    from agent_coord.server.records import name as rec_name
    from agent_coord.server.records import tree as rec_tree

    src = _stored(str(body.get("src") or owner or ""))
    self_desk = _stored(owner or "")
    if self_desk and src and src != self_desk:
        raise CoordError(
            "send: src must be the Bearer desk (cannot forge From)"
        )
    if self_desk:
        src = self_desk
    raw = str(body.get("body") or "").strip()
    if not raw or len(raw) > 4096:
        raise CoordError("body must be 1..4096 chars")
    warnings: list[str] = []
    parent_t = str(body.get("parent_type") or body.get("type_a") or "")
    parent_id = int(body.get("parent_id") or body.get("id_a") or 0)
    # Card 1093: --receipt sets mail_to.receipt=1 on every dest of this letter.
    # human_required remains dropped (#254); it never sets receipt.
    receipt = 1 if body.get("receipt") is True else 0
    sender_roster = _stored(body.get("roster"))
    _rpc._check_roster(c._cn, "send", sender_roster)
    if not str(body.get("project") or "").strip():
        # #337: the roster named at connect is the default; an explicit --roster wins.
        cr = _stored(body.get("connect_roster"))
        project = _connect_roster(c._cn, src, cr) if cr and not sender_roster else _rpc._seat_roster(c._cn, src)

    # resolved: (dst_kind, stored dest name). dst_kind is desk, project, or role.
    resolved: list[tuple[str, str]] = []
    seen_to: set[str] = set()
    unknown = (
        "is not in the name table "
        "(fix the owner name; offline desks still get mail if they exist)"
    )

    raw_tos = body.get("mail_tos")
    if isinstance(raw_tos, list) and raw_tos:
        for item in raw_tos:
            if isinstance(item, str):
                desk_raw = item
            elif isinstance(item, dict):
                desk_raw = (
                    item.get("deskId")
                    or item.get("desk")
                    or item.get("dst")
                    or ""
                )
            else:
                raise CoordError("send: mail_tos items must be deskId or {deskId, roster?}")
            to = _stored(desk_raw)
            if not to:
                raise CoordError("send: mail_tos entry needs deskId")
            said = str(item.get("kind") or "").strip().lower() if isinstance(item, dict) else ""
            if said:
                # send desk|roster NAME: the word must match the name's type (#274).
                if said not in (CONST_DESK, CONST_ROSTER):
                    raise CoordError(f"send: {said!r} is not desk or roster")
                if rec_name.get(c._cn, to, said) is not None:
                    dst_kind = said
                else:
                    other = CONST_ROSTER if said == CONST_DESK else CONST_DESK
                    if rec_name.get(c._cn, to, other) is not None:
                        raise CoordError(f"send: {to} is a {other}, not a {said}; say: send {other} {to}")
                    raise CoordError(f"send: no {said} {to}")
            else:
                dst_kind = _live_dest_kind(c._cn, to)
            if not dst_kind:
                raise CoordError(f"send: the desk {to!r} {unknown}")
            key = f"{dst_kind}:{to}"
            if key in seen_to:
                continue
            seen_to.add(key)
            resolved.append((dst_kind, to))
    else:
        addrs = parse_mail_to(str(body.get("dst") or ""), project_id=project)
        if not addrs:
            raise CoordError("send: To required")
        for addr in addrs:
            d = addr["dst"]
            kind_a = addr.get("kind") or "desk"
            if kind_a == "star":
                dst_kind, to = CONST_ROSTER, _stored(project)
            elif kind_a == CONST_ROSTER:
                dst_kind, to = CONST_ROSTER, _stored(d)
            else:
                to = _stored(d)
                if rec_name.get(c._cn, to, CONST_DESK) is not None:
                    dst_kind = CONST_DESK
                elif rec_name.get(c._cn, to, CONST_ROSTER) is not None:
                    # A bare To that names a live roster (no hardcoded role list, 0.7.0).
                    dst_kind = CONST_ROSTER
                else:
                    raise CoordError(f"send: the desk {to!r} {unknown}")
            key = f"{dst_kind}:{to}"
            if key in seen_to:
                continue
            seen_to.add(key)
            resolved.append((dst_kind, to))

    if not resolved:
        raise CoordError("send: To required")

    # A roster To that holds the sender: mail its other members and say so (#274).
    # mail_to has no roster column, so the member desks are the same rows the roster gives.
    # Card 963: M4 keeps member rows after a desk retires; skip those desks so the
    # send does not fail closed on MILL_NAME_GET (same idea as reply-all #918).
    notes: list[str] = []
    via_roster: set[str] = set()
    skipped: list[str] = []
    if src:
        from agent_coord.server.records import member as rec_member

        expanded: list[tuple[str, str]] = []
        seen_desks = {to for k, to in resolved if k == CONST_DESK}
        for dst_kind, to in resolved:
            if dst_kind != CONST_ROSTER:
                expanded.append((dst_kind, to))
                continue
            raw_members = [
                _stored(str(r.get("desk") or ""))
                for r in (rec_member.select(c._cn, to, "", CONST_ROSTER) or [])
                if str(r.get("desk_type") or CONST_DESK) == CONST_DESK
            ]
            raw_members = [m for m in raw_members if m]
            members: list[str] = []
            skipped_here: list[str] = []
            for m in raw_members:
                if rec_name.get(c._cn, m, CONST_DESK) is not None:
                    members.append(m)
                else:
                    skipped_here.append(m)
            for m in skipped_here:
                if m not in skipped:
                    skipped.append(m)
            if skipped_here:
                notes.append(
                    f"skipped retired: {', '.join(skipped_here)}"
                )
            if not members and skipped_here:
                raise CoordError(
                    f"send: every member of roster {to} is retired "
                    f"({', '.join(skipped_here)}); nothing to deliver"
                )
            if src not in members:
                # Always say where the sender stands on a roster send (ux12).
                notes.append(f"sender: not a member of roster {to}; it went to its {len(members)} member(s)")
                expanded.append((dst_kind, to))
                continue
            others = [m for m in members if m != src]
            if not others:
                notes.append(f"sender: included; you ({src}) are the only member of roster {to}; the letter goes to you")
                expanded.append((dst_kind, to))
                continue
            notes.append(f"sender: excluded; you ({src}) are on roster {to} and were left out; it went to its {len(others)} other member(s)")
            for m in others:
                if m not in seen_desks:
                    seen_desks.add(m)
                    via_roster.add(m)
                    expanded.append((CONST_DESK, m))
        resolved = expanded

    # Card 1224: --copy-desk names room members who get this letter with no ring
    # (mail_to.asked 0, the same split a reply-all makes). Named desks win.
    room_only = _copy_desks(c, body, resolved, src, room_only, parent_t and parent_id, notes)

    # Card 1224: refuse a done room or a bad --turn before any write.
    if not (parent_t and parent_id):
        _send_room_free(c, body)
    turn_s = _turn_plan(c, body, src, raw, parent_t, parent_id, notes)

    rec_name.ensure_roster(c._cn, project, CONST_ROSTER)
    for dst_kind, to in resolved:
        if dst_kind == CONST_ROSTER:
            rec_name.ensure_roster(c._cn, to, dst_kind)

    # One mail row; first dest via insert; remaining via mill_mail_to_put.
    first_kind, first_to = resolved[0]
    # Card 1276: a letter under a mail parent stores that letter's body stamp.
    # Computed here from the parent row. A client field is not read.
    read_stamp = None
    if parent_t.strip().lower() == CONST_MAIL and parent_id:
        parent = rec_mail.letter_row(c._cn, int(parent_id))
        if parent:
            read_stamp = parent.get("body_updated") or parent.get("created")
    # #867: the sender roster goes in the insert (no follow-up UPDATE).
    rows = rec_mail.insert(
        c._cn,
        _stored(sender_roster or project),
        _stored(src),
        first_to,
        raw,
        receipt=receipt,
        dst_kind=first_kind,
        read_stamp=read_stamp,
    )
    mid = int(rows[0]["id"]) if rows else 0
    if not mid:
        raise CoordError("send: mail insert returned no id")
    for dst_kind, to in resolved[1:]:
        rec_mail.to_put(
            c._cn, mid, _stored(project), to, receipt=receipt, dst_kind=dst_kind
        )

    if room_only:
        # #818 D1: store the wake's split. A room member that is not named is copied.
        rec_mail.to_copied(c._cn, mid, room_only)

    if rec_mail.dest_count(c._cn, mid) < 1:
        raise CoordError(f"send: mail {mid} has empty mail_to (orphan refused)")

    dest_rows = rec_mail.to_list(c._cn, mid)

    tree_rows = None
    room = False
    if parent_t and parent_id:
        tree_rows = rec_tree.add(c._cn, parent_t, parent_id, "mail", mid)
    else:
        # Host lock: room only when --name. Multi-To alone = plain mail.
        room_raw = str(
            body.get("name") or body.get("tree") or body.get("room") or ""
        ).strip()
        if room_raw:
            tree_name = _rpc.slug(room_raw)
            try:
                tree_rows = rec_tree.create(c._cn, tree_name, "mail", mid)
            except Exception as e:
                msg = str(e).lower()
                if "tree exists" in msg:
                    raise CoordError(_room_exists_text(c, tree_name)) from e
                raise
            room = True

    # Card 1224: the sender's own live turns in this room end (it answered); then the turn it gives starts.
    if parent_t and parent_id or room:
        _turn_apply(c, mid, src, turn_s)

    # Card 1277: a webhook desk is not called offline. One line per kind (#152).
    warnings.extend(_presence_lines(c, _offline_dests(c, project, resolved, via_roster)))

    crumbs = rec_mail.tree_crumbs(c._cn, mid) if (parent_t and parent_id) or room else {}
    created = None
    if rows:
        created = rows[0].get("updated") or rows[0].get("created")
    rec = rec_mail.public_mail(
        {
            "id": mid,
            "created": created,
            "sender": _stored(src),
            # mill_mail_insert stamps the project when no --roster;
            # echo what the letter carries, not null.
            "sender_roster": sender_roster or _stored(project),
            "body": raw,
        },
        dest_rows,
        crumbs=crumbs or None,
    )
    if room:
        rec["room"] = True
    stored_stamp = rows[0].get("read_stamp") if rows else None
    if stored_stamp is not None:
        rec["read_stamp"] = rec_mail.stamp_text(stored_stamp)
    if warnings:
        rec["warnings"] = warnings
    if receipt:
        n_dest = len(dest_rows)
        notes.append(
            f"receipt: {n_dest} desk(s) will be woken; you get a receipt when each opens"
        )
        if n_dest > 8:
            notes.append(
                f"receipt: {n_dest} desks woken; a room copy without --receipt stays quiet"
            )
    if notes:
        rec["note"] = "; ".join(notes)
    if skipped:
        rec["skipped"] = skipped
    try:
        from agent_coord.server.mail_push import push_mail

        push_mail(c._cn, int(mid), room_only=room_only)
    except Exception as e:
        try:
            from agent_coord.server.push import mill_admin_alert

            mill_admin_alert(c._cn, f"mail fanout: {e}", command="send")
        except Exception:
            pass
    try:
        from agent_coord.server import mail_activity as ma
        from agent_coord.server.records import name as rec_name

        sid = ma.desk_id_for(c._cn, src) or 0
        rids = []
        for dr in dest_rows or []:
            dn = str(dr.get("desk") or dr.get("name") or dr.get("to") or "").strip()
            if not dn:
                continue
            did = ma.desk_id_for(c._cn, dn)
            if did:
                rids.append(did)
        ma.emit_send(c._cn, mail_id=int(mid), sender_desk_id=int(sid), recipient_desk_ids=rids)
    except Exception:
        pass
    return rec


def _turn_plan(
    c: Book, body: dict[str, Any], src: str, raw: str, parent_t: str, parent_id: int, notes: list[str]
) -> int | None:
    """Card 1224, before the letter is written: refuse a letter to a done room, and work out the
    lease (seconds) this letter starts, or None.

    A lease starts when the opener (the sender of the room's first letter) writes it and either
    names --turn or the room is planned (its first letter has a `done when:` line)."""
    from agent_coord.server import room_turn

    new_room = bool(str(body.get("name") or body.get("tree") or body.get("room") or "").strip()) and not (
        parent_t and parent_id
    )
    root = None
    if parent_t.strip().lower() == CONST_MAIL and parent_id:
        refusal = room_turn.refusal_if_done(c._cn, int(parent_id))
        if refusal:
            raise CoordError(f"send: {refusal}")
        root = room_turn.room_root(c._cn, int(parent_id))
    in_room = new_room or root is not None
    opener = src if new_room else (root or {}).get("sender", "")
    first_body = raw if new_room else (root or {}).get("body", "")
    asked = str(body.get("turn") or "").strip()
    if asked:
        if not in_room:
            raise CoordError("send: --turn is for a letter in a named room (--room ROOM, or a reply in one)")
        if src != opener:
            raise CoordError(f"send: only the opener ({opener}) gives turns in this room; answer the opener instead")
        try:
            seconds, capped = room_turn.parse_duration(asked)
        except room_turn.TurnError as e:
            raise CoordError(f"send: {e}") from e
        if capped:
            notes.append("turn: capped at 4h")
        return seconds
    if in_room and src == opener and room_turn.is_planned_text(first_body):
        return room_turn.DEFAULT_S
    return None


def _turn_apply(c: Book, mid: int, src: str, turn_s: int | None) -> None:
    """Card 1224, after the letter is in its room: the sender's live turns end as answered, then
    the lease this letter gives (if any) starts on each named desk. A hidden thread is no room."""
    from agent_coord.server import room_turn

    if room_turn.room_root(c._cn, mid) is None:
        return
    room_turn.answered(c._cn, mid, src)
    if turn_s:
        room_turn.start(c._cn, mid, src, int(turn_s))


def _copy_desks(
    c: Book,
    body: dict[str, Any],
    resolved: list[tuple[str, str]],
    src: str,
    room_only: set[str] | None,
    in_room: Any,
    notes: list[str],
) -> set[str] | None:
    """send --copy-desk (card 1224): add the copied desks to `resolved` and return room_only.

    A copy is a room member the letter reaches with no ring. It needs a room (--room, or
    a letter under a parent) and a named desk to ask. A desk already named stays named."""
    from agent_coord.server.records import name as rec_name

    raw = body.get("copy_desks")
    if raw in (None, "", []):
        return room_only
    if not isinstance(raw, list):
        raise CoordError("send: --copy-desk takes desk names")
    if not (in_room or str(body.get("name") or body.get("tree") or body.get("room") or "").strip()):
        raise CoordError("send: --copy-desk is for a room letter; open one with --room ROOM")
    named = {to for _k, to in resolved}
    copies: list[str] = []
    for item in raw:
        who = _stored(str(item or ""))
        if not who or len(who) > 64 or rec_name.get(c._cn, who, CONST_DESK) is None:
            raise CoordError(f"send: --copy-desk {who[:64]!r} is not a live desk")
        if who in named or who == src or who in copies:
            continue
        copies.append(who)
    for who in copies:
        resolved.append((CONST_DESK, who))
    if copies:
        notes.append(f"copied (no ring): {', '.join(copies)}")
    return set(room_only or ()) | set(copies)


def _room_exists_text(c: Book, tree_name: str) -> str:
    """send --room on a taken room: say how to post there (reply to its root)."""
    from agent_coord.server.records import tree as rec_tree

    name = _stored(tree_name)
    nodes = rec_tree.select(c._cn, name) or []
    mails = [n for n in nodes if str(n.get("type") or "") == CONST_MAIL and int(n.get("id") or 0)]
    if mails:
        root = min(mails, key=lambda n: (int(n.get("lft") or 0), int(n.get("id") or 0)))
        return f"send: room '{name}' exists; post in it with: mill reply {int(root['id'])} --body-file PATH"
    return f"send: room '{name}' exists (not a mail room); pick another --room"


def _send_room_free(c: Book, body: dict[str, Any]) -> None:
    from agent_coord.server.records import tree as rec_tree

    room_raw = str(body.get("name") or body.get("tree") or body.get("room") or "").strip()
    if not room_raw:
        return
    name = _rpc.slug(room_raw)
    if rec_tree.select(c._cn, name):
        raise CoordError(_room_exists_text(c, name))


def _mail_reader(c: Book, mail_id: int, owner: str | None) -> bool:
    """True when this desk is on the letter or its room, or Admin (#sec S-3).

    Gates changing who else is on a letter (mill add|remove mail:ID OTHER).
    Reading is open to every seated desk (#672). Admin, or a room participant:
    any desk that sent or received this letter or (when it is on a room TREE)
    any letter on that room. For an off-tree letter that is exactly its sender
    and its recipients.
    """
    from agent_coord.server.admin.guard import is_role_admin

    me = _stored(owner or "")
    if not me:
        return False
    try:
        if is_role_admin(c._cn, owner or ""):
            return True
    except Exception:
        pass
    from agent_coord.server.records import mail as rec_mail

    return rec_mail.room_participant(c._cn, int(mail_id), me)


def _ends_read(fn):
    """End the read transaction when a read command returns (#672).

    The participant check used to commit as a side effect. With no check left,
    a read command must not leave a snapshot or metadata lock open on a pooled
    connection (a later DDL or migrate would wait on it).
    """
    import functools

    @functools.wraps(fn)
    def run(c, *a, **k):
        try:
            return fn(c, *a, **k)
        finally:
            try:
                from agent_coord.server.records.db import commit as _db_commit

                _db_commit(c._cn)  # #818: not inside a request transaction
            except Exception:
                pass

    return run


def _read_redact(text: str) -> str:
    """Store-policy redaction on a read path (#672, S-3/S-6).

    Writes are scrubbed at the dispatch choke point (#504). Every desk in the
    office now reads every letter, so a read scrubs again: a letter stored
    before #504 never shows a raw secret. Already-redacted text is unchanged.
    """
    from agent_coord.server.redact import redact_text

    return redact_text(text or "")[0] if text else text


def _h_reply(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    """Nest under mail_id. Default mail_to = reply-all: parent sender U parent mail_tos;
    when the parent is in a room (on a TREE), every room participant (any desk that
    sent or received a letter on that TREE) is added too.

    Exclude the replying desk from dest (no self-To). --to-desk replaces the full
    dest list. Recipients on a letter and below it change with mill add|remove mail:ID.
    Room cast = sender U mail_tos. If parent is not on a TREE, create a room with
    parent as root and this mail as child. Optional --roster overrides the
    replying desk's sender tag (mail.roster_id); the letter always carries one.
    """
    from agent_coord.server.records import mail as rec_mail
    from agent_coord.server.records import name as rec_name
    from agent_coord.server.records import tree as rec_tree

    if body.get("add_to") or body.get("remove_to"):
        raise CoordError(
            "reply: --add-to/--remove-to are gone (#265); use mill add|remove mail:ID WHO"
        )
    mail_id = int(body.get("mail_id") or body.get("id") or body.get("parent_id") or 0)
    if not mail_id:
        raise CoordError("reply: mail_id required")
    raw = str(body.get("body") or body.get("msg") or "").strip()
    if not raw or len(raw) > 4096:
        raise CoordError("body must be 1..4096 chars")

    parent_letter = rec_mail.letter_row(c._cn, mail_id)
    if not parent_letter:
        parent_rows = rec_mail.get(c._cn, mail_id)
        if not parent_rows:
            raise CoordError(_next(f"reply: no such mail {mail_id}", f"mill trail mail:{mail_id}"))
        parent_letter = parent_rows[0]

    # #672 S-3: nothing is private between desks in an office, so any seated desk
    # may reply to any letter, named room or not. The reply joins it visibly: it
    # is a letter from the Bearer desk (sender binding unchanged, #653).

    dest_aff: dict[str, str | None] = {}
    dest_set: list[str] = []
    seen: set[str] = set()
    self_bare = _stored(_stored(owner or "") or "")

    def _add_dest(bare: str, aff: str | None) -> None:
        if not bare:
            return
        if self_bare and bare == self_bare:
            return  # no self-To
        if bare in seen:
            if aff is not None and dest_aff.get(bare) is None:
                dest_aff[bare] = aff
            return
        seen.add(bare)
        dest_set.append(bare)
        dest_aff[bare] = aff

    def _live_desk(d: str) -> str:
        bare = _stored(_stored(d))
        if not bare or len(bare) > 64 or rec_name.get(c._cn, bare, CONST_DESK) is None:
            raise CoordError(
                f"reply: the desk {bare[:64]!r} is not in the name table "
                "(fix the owner name; offline desks still get mail if they exist)"
            )
        return bare

    _rpc._check_roster(c._cn, "reply", _stored(body.get("roster")))
    # #627: who gets this reply only as a room member (reply-all), not by name.
    # --to-desk names every dest; in reply-all only the parent's sender is named.
    named: set[str] = set()
    raw_tos = body.get("mail_tos")
    # Card 1224: a planned room (its first letter has a `done when:` line) is a hub.
    # With no --to-desk, a member's reply goes to the opener only (named, rings the
    # opener); the other members get no copy. The opener's plain reply keeps the
    # reply-all list, which reaches the other members as copies (no ring). Rooms
    # without `done when:` and hidden threads keep reply-all.
    from agent_coord.server import room_turn

    if not (isinstance(raw_tos, list) and raw_tos):
        hub = room_turn.room_root(c._cn, mail_id)
        if hub is not None and room_turn.is_planned_text(hub.get("body") or ""):
            hub_opener = _stored(hub.get("sender") or "")
            if hub_opener and hub_opener != self_bare:
                raw_tos = [hub_opener]
    if isinstance(raw_tos, list) and raw_tos:
        # --to-desk replaces the full dest list
        for item in raw_tos:
            if not isinstance(item, str):
                raise CoordError("reply: --to-desk takes desk names")
            _add_dest(_live_desk(item), None)
        named = set(dest_set)
    else:
        # Default reply-all: parent sender U parent mail_tos, then (in a room)
        # every room participant: sent or received any letter on the TREE.
        parent_from = _stored(parent_letter.get("desk") or "")
        parent_sender_aff_raw = parent_letter.get("sender_roster")
        parent_sender_aff = _stored(parent_sender_aff_raw) if parent_sender_aff_raw else None
        _add_dest(parent_from, parent_sender_aff)
        named = {parent_from}
        for r in rec_mail.to_list(c._cn, mail_id):
            bare = _stored(r.get("desk") or "")
            aff_raw = r.get("roster")
            aff = _stored(aff_raw) if aff_raw else None
            _add_dest(bare, aff)
        if rec_tree.on_tree(c._cn, "mail", mail_id):
            for bare in sorted(rec_mail.room_participants(c._cn, mail_id)):
                _add_dest(bare, None)

    # #918: reply-all skips retired desks (gone from the name table) and names
    # them in skipped; an explicit --to-desk still refuses via _live_desk above.
    skipped: list[str] = []
    if not (isinstance(raw_tos, list) and raw_tos):
        live_dest: list[str] = []
        for bare in dest_set:
            if rec_name.get(c._cn, bare, CONST_DESK) is not None:
                live_dest.append(bare)
            else:
                skipped.append(bare)
        dest_set = live_dest

    if not dest_set:
        # A letter needs a reader other than its sender (no self-To). Name the
        # forms that work instead of the reply-all default (letters 2199/2200).
        if isinstance(raw_tos, list) and raw_tos:
            raise CoordError(
                "reply: --to-desk names only you, and a reply never goes to its sender; "
                f"post to the room with mill reply {mail_id} --body-file PATH (reply-all), "
                "name another desk with --to-desk DESK, or keep a private line with mill replace-body todo ID TEXT"
            )
        if skipped:
            raise CoordError(
                f"reply: every other desk on it is retired ({', '.join(skipped)}); "
                f"name a live desk with mill reply {mail_id} --to-desk DESK --body-file PATH"
            )
        raise CoordError(
            f"reply: you are the only desk on it, so reply-all reaches no one; "
            f"name a desk with mill reply {mail_id} --to-desk DESK --body-file PATH"
        )

    # Card 1224: a bad --turn must refuse before a hidden tree is opened for a
    # parent that was not yet in a room (the matrix test: nothing stored).
    _turn_plan(c, body, str(body.get("src") or owner or ""), raw, "mail", mail_id, [])

    # If parent is not on a TREE, open a room: parent becomes root, reply nests under it.
    if not rec_tree.on_tree(c._cn, "mail", mail_id):
        tree_name = secrets.token_hex(5)
        rec_tree.create(c._cn, tree_name, "mail", mail_id)

    mail_tos = [{"deskId": d, "roster": dest_aff.get(d)} for d in dest_set]
    b = {
        "src": body.get("src") or owner or "",
        "mail_tos": mail_tos,
        "body": raw,
        "parent_type": "mail",
        "parent_id": mail_id,
        "project": project if str(body.get("project") or "").strip() else "",
        "connect_roster": body.get("connect_roster") or "",
    }
    # Optional override of letter sender roster (--roster)
    if body.get("roster") is not None and str(body.get("roster") or "").strip():
        b["roster"] = body.get("roster")
    # Card 1093: reply --receipt applies to every dest of the new letter.
    if body.get("receipt") is True:
        b["receipt"] = True
    if body.get("turn"):
        b["turn"] = body["turn"]
    rec = _rpc._h_send(c, b, project, owner, room_only={d for d in dest_set if d not in named})
    # The parent is handled for the desk who answered it. The new letter is not (#195).
    if self_bare:
        from agent_coord.server.records import opened as rec_opened

        # Card 1454: the parent the desk had already read goes handled -> answered, not unread -> answered.
        try:
            was_read = int(mail_id) in rec_opened.read_ids(c._cn, [int(mail_id)], self_bare)
        except Exception:
            was_read = False
        rec_opened.insert(c._cn, int(mail_id), self_bare)
        try:
            from agent_coord.server import mail_activity as ma

            did = ma.desk_id_for(c._cn, self_bare) or 0
            ma.emit_answered(c._cn, mail_id=int(mail_id), desk_id=int(did), was_read=was_read)
        except Exception:
            pass
        # Card 1098 item 5b: auto wake-done after answer when nothing addressed waits.
        try:
            from agent_coord.server.records.db import after_commit

            desk = self_bare

            def _auto():
                try:
                    from agent_coord.server import wake as wake_mod

                    wake_mod.auto_done(c._cn, desk, command="reply")
                except Exception:
                    pass

            after_commit(c._cn, _auto)
        except Exception:
            pass
    if isinstance(rec, dict):
        rec["replied_to"] = mail_id
        if skipped:
            rec["skipped"] = skipped
    return rec


def _mail_thread_resolve(c: Book, body: dict[str, Any]) -> tuple[int, bool]:
    """(mail id, by_name). mail id int, or TREE/room name -> root mail id on that forest."""
    from agent_coord.server.records import tree as rec_tree

    tree_raw = body.get("tree") or body.get("room") or ""
    mid_raw = body.get("mail_id") if body.get("mail_id") is not None else body.get("id")
    # Non-numeric mail_id also means room/TREE handle (CLI string path).
    if not tree_raw and mid_raw is not None and str(mid_raw).strip() and not str(mid_raw).strip().isdigit():
        tree_raw = str(mid_raw).strip()
    if tree_raw:
        name = _stored(str(tree_raw).strip())
        if len(name) > MAIL_ROOM_NAME_MAX:
            raise CoordError(
                f"mail-thread: no mail room named {name[:MAIL_ROOM_NAME_MAX]}"
            )
        nodes = rec_tree.select(c._cn, name) or []
        mail_nodes = [
            n
            for n in nodes
            if str(n.get("type") or "") == CONST_MAIL and int(n.get("id") or 0)
        ]
        if not mail_nodes:
            raise CoordError(f"mail-thread: no mail room named {name}")
        root = min(
            mail_nodes,
            key=lambda n: (int(n.get("lft") or 0), int(n.get("id") or 0)),
        )
        return int(root["id"]), True
    try:
        mid = int(mid_raw or 0)
    except (TypeError, ValueError) as e:
        raise CoordError("mail-thread: mail_id or TREE/room name required") from e
    if not mid:
        raise CoordError("mail-thread: mail_id or TREE/room name required")
    return mid, False


# mail-thread read scopes (#148, #155). branch is the default for a mail id
# and is narrowed by the per-desk cursor. full is the whole branch.
# A later branch read skips letters this desk sent (#222).
# a bare room name gives a summary; --after implies room (catch-up).
MAIL_THREAD_SCOPES = ("branch", "full", "subtree", "room", "summary")

MAIL_THREAD_SUMMARY_LATEST = 3

# Card 999: one mail-thread reply must fit the smallest client socket frame (the
# websockets default is 1 MiB; a bigger frame closes the whole sitting socket).
MAIL_THREAD_REPLY_BYTES = 900_000

# Card 999: a --room read that names room_page gets that page cut here, short.
MAIL_THREAD_PAGE = 50

# p_tree is VARCHAR(64). A longer room name must not reach MySQL (#208).
MAIL_ROOM_NAME_MAX = 64


def _branch_since(ordered: list[int], asked: int, last: int) -> list[int]:
    """Letters on this branch this desk has not been served (#190).

    A re-read of a letter already served returns that letter alone.
    Already-served ancestors are not printed again.
    """
    ids = [int(i) for i in ordered]
    newer = [i for i in ids if i > int(last or 0)]
    if newer:
        return newer
    if asked in ids:
        return [int(asked)]
    return [int(asked)] if asked else []


def _omit_own_sent(cn, pick: list[int], asked: int, desk: str) -> list[int]:
    """A later branch read skips letters this desk sent (#222).

    The asked letter stays, so a re-read of your own letter still returns it.
    The first read (cursor still 0) is unchanged and keeps the whole branch.
    """
    if not desk or not pick:
        return pick
    from agent_coord.server.records import mail as rec_mail

    rows = rec_mail.letters_by_id(cn, [int(i) for i in pick])
    kept: list[int] = []
    for i in pick:
        iid = int(i)
        if iid == int(asked):
            kept.append(iid)
            continue
        sender = str((rows.get(iid) or {}).get("desk") or "")
        if sender == desk:
            continue
        kept.append(iid)
    return kept or ([int(asked)] if asked else [])


def _mail_thread_scope(body: dict[str, Any], by_name: bool, after_id: int) -> str:
    raw = str(body.get("scope") or "").strip().lower()
    if raw == "all":
        raise CoordError("mail-thread: --all is not a flag; use --room")
    if raw and raw not in MAIL_THREAD_SCOPES:
        raise CoordError(
            "mail-thread: scope must be branch, full, subtree, room, or summary"
        )
    if raw:
        return raw
    if after_id:
        return "room"
    return "summary" if by_name else "branch"


def _mail_thread_pick(nodes: list[dict], mid: int, scope: str) -> list[int]:
    """Mail ids for one read scope, from room nodes {id, lft, rgt} in lft order."""
    if not nodes:
        return [mid]
    me = next((n for n in nodes if int(n["id"]) == mid), None)
    if me is None:
        return [int(n["id"]) for n in nodes]
    if scope == "room":
        return [int(n["id"]) for n in nodes]
    if scope == "branch":
        return [int(n["id"]) for n in nodes if n["lft"] <= me["lft"] and n["rgt"] >= me["rgt"]]
    if scope == "subtree":
        return [int(n["id"]) for n in nodes if me["lft"] <= n["lft"] <= me["rgt"]]
    # summary: root plus the latest few letters by id, oldest first
    root_id = int(nodes[0]["id"])
    rest = sorted(int(n["id"]) for n in nodes if int(n["id"]) != root_id)
    return [root_id] + rest[-MAIL_THREAD_SUMMARY_LATEST:]


def _mark_shown(c: Book, ids: list[int], desk: str) -> list[int]:
    """Stamp opened on this desk's unread rows among ids; return those ids, in order."""
    from agent_coord.server.records import opened as rec_opened
    from agent_coord.server.records.name import get as name_get

    want = [int(i) for i in ids if int(i or 0)]
    did = name_get(c._cn, desk, CONST_DESK) if desk and want else None
    if not did:
        return []
    marks = ",".join(["%s"] * len(want))
    cur = c._cn.cursor()
    try:
        cur.execute(
            "SELECT id FROM mail_to WHERE type = 'mail' AND desk_id = %s AND opened IS NULL"
            " AND id IN (" + marks + ")",
            (int(did), *want),
        )
        unread = {int(r[0]) for r in cur.fetchall()}
    finally:
        cur.close()
    done = [i for i in want if i in unread]
    for mid in done:
        rec_opened.insert(c._cn, mid, desk)
    if done:
        # Card 1451: the log follows mail_to. Each row this read stamped is one unread -> handled.
        try:
            from agent_coord.server import mail_activity as ma

            for mid in done:
                ma.emit_thread_read(c._cn, mail_id=mid, desk_id=int(did))
        except Exception:
            pass
    return done


def _mail_thread_room_page(body: dict[str, Any]) -> int:
    """room_page from the client: 0 = whole room (today's read), N >= 1 = page N."""
    raw = body.get("room_page")
    if raw is None or raw == "":
        return 0
    try:
        n = int(raw)
    except (TypeError, ValueError) as e:
        raise CoordError("mail-thread: room_page must be a page number") from e
    if n < 0:
        raise CoordError("mail-thread: room_page must be a page number")
    return n


def _mail_thread_cut_page(pick: list[int], page: int) -> tuple[list[int], dict[str, Any]]:
    """The letters of room page `page`: page 1 is the newest, kept oldest first (#295)."""
    total = len(pick)
    of = max(1, -(-total // MAIL_THREAD_PAGE))
    if page > of:
        raise CoordError(f"mail-thread --page {page}: {total} letter(s) make {of} page(s)")
    hi = total - (page - 1) * MAIL_THREAD_PAGE
    lo = max(0, hi - MAIL_THREAD_PAGE)
    return pick[lo:hi], {"n": page, "of": of, "size": MAIL_THREAD_PAGE, "letters": total}


def _mail_thread_size_guard(
    out: dict[str, Any], mid: int, root_id: int, by_name: bool, room_total: int
) -> None:
    """Refuse a reply over MAIL_THREAD_REPLY_BYTES, naming its size and the next command."""
    import json

    size = len(json.dumps(out, default=str).encode("utf-8"))
    if size <= MAIL_THREAD_REPLY_BYTES:
        return
    handle = str(out.get("tree") or root_id) if by_name else str(root_id)
    letters = len(out.get("chain") or [])
    raise CoordError(
        _next(
            f"mail-thread: this read is {size} bytes ({letters} of {room_total} letters), "
            f"over the {MAIL_THREAD_REPLY_BYTES} byte reply limit; read the room in pages "
            f"of {MAIL_THREAD_PAGE} short rows",
            f"mill mail-thread {handle} --room --page 1 (one letter whole: mill mail-thread <id>)",
        )
    )


@_ends_read
def _h_mail_thread(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    """Read a room by mail id or TREE/room name. Lean MAIL rows only (no opened).

    Safe single-id fetch.
    Host lock: TREE name = room name handle for agents.
    Scopes (#148): mail id default = branch (the letter plus its parent chain);
    scope=subtree = the letter and every reply under it; scope=room =
    whole TREE; a bare room name = summary (root plus latest few, counts).
    --after <id> keeps catch-up: id > after, and with no scope it means room.
    Read access (#672, S-3): every seated desk reads every letter and room,
    named or opened by reply, participant or not. Nothing is private between
    desks in an office. A read adds no participant, delivers nothing to an inbox
    and wakes no one; a desk joins by replying (#149) or by mill add mail:ID.
    latest_id, room_letters, ids, and hints count the whole room (#206).
    """
    from agent_coord.server.records import mail as rec_mail

    if not owner:
        raise CoordError("mail-thread: owner required")
    mid, by_name = _mail_thread_resolve(c, body)
    rows = rec_mail.get(c._cn, mid)
    if not rows:
        raise CoordError(_next(f"mail-thread: no such mail {mid}", f"mill trail mail:{mid}"))

    after_raw = body.get("after", body.get("after_id", 0))
    if after_raw is None or after_raw == "":
        after_id = 0
    else:
        try:
            after_id = int(after_raw)
        except (TypeError, ValueError) as e:
            raise CoordError("mail-thread: after must be a mail id") from e
    if after_id < 0:
        raise CoordError("mail-thread: after must be a mail id")
    scope = _mail_thread_scope(body, by_name, after_id)

    self_bare = _stored(_stored(owner) or "")
    # One read of the room per request: crumbs, nodes and tree id all come from it.
    room = rec_mail.RoomRead(c._cn, mid)
    nodes = room.nodes
    root_id = int(nodes[0]["id"]) if nodes else mid
    # Read rule (#sec S-3, #672): collaboration by default. Every desk holding
    # minted access to this office (the Bearer desk; the wall refuses a caller
    # with none before this) reads every letter and room, named or opened by
    # reply, whole, at any trust level. A read adds no participant, lands nothing
    # in an inbox and wakes no one. Bodies are redacted when stored (S-6) and
    # again on this read (_read_redact), for letters stored before #504.

    all_ids = [int(n["id"]) for n in nodes] or [mid]
    if after_id and after_id not in set(all_ids):
        raise CoordError(
            f"mail-thread: after {after_id} not on same TREE/chain as mail {mid}"
        )
    pick_scope = "branch" if scope == "full" else scope
    pick = _rpc._mail_thread_pick(nodes, mid, pick_scope)
    branch_last = 0
    cursor_step: tuple[int, int, int] | None = None
    page_block: dict[str, Any] | None = None
    room_page = _mail_thread_room_page(body) if scope == "room" and not after_id else 0
    if room_page:
        # Card 999: cut the page here, so the reply is one page, not the whole room.
        pick, page_block = _mail_thread_cut_page(pick, room_page)
    elif after_id:
        pick = [i for i in pick if i > after_id]
    elif scope in ("branch", "full"):
        from agent_coord.server.records import name as rec_name

        did = rec_name.get(c._cn, self_bare, CONST_DESK) if self_bare else None
        # Cursor key is the room's tree (tree.name_id). Off-tree letter: no cursor.
        tree_nid = room.tree_id if did else None
        if did and tree_nid:
            last = rec_mail.read_cursor(c._cn, int(did), int(tree_nid))
            if scope == "branch":
                branch_last = int(last or 0)
                pick = _rpc._branch_since(pick, mid, last)
            tip = max([int(last), int(mid)] + [int(i) for i in pick])
            # Card 999: moved to after the size check, so a refused read skips no letters.
            cursor_step = (int(did), int(tree_nid), tip)
    # #672 S-3: every letter of the room is visible to every seated desk, so the
    # #191/#219 per-cast filter is gone; counts cover the whole room (#206).
    visible = list(all_ids)
    # A letter this desk sent is left out of a later branch read (#222).
    if scope == "branch" and branch_last > 0:
        pick = _omit_own_sent(c._cn, pick, mid, self_bare)
    out = rec_mail.public_mail_chain(c._cn, mid, ids=pick, room=room)
    for letter in out.get("chain") or []:
        if isinstance(letter, dict) and isinstance(letter.get("body"), str):
            letter["body"] = _read_redact(letter["body"])
    # Room-name summary is a list: 256-char bodies, no per-letter mail_tos (#154).
    # A paged room read is a list too: the client prints previews, so cut them here.
    if scope == "summary" or page_block is not None:
        for letter in out.get("chain") or []:
            if not isinstance(letter, dict):
                continue
            body, trunc = rec_mail.lean_body(str(letter.get("body") or ""))
            letter["body"] = body
            if trunc:
                letter["body_trunc"] = True
            letter.pop("mail_tos", None)
    if page_block is not None:
        out["room_page"] = page_block
    # Card 999: a reply over the socket frame limit is refused here, naming its size
    # and the next command, before any cursor moves or letter is marked.
    _mail_thread_size_guard(out, mid, root_id, by_name, len(all_ids))
    if cursor_step is not None:
        rec_mail.advance_read_cursor(c._cn, *cursor_step)
    # A4 MAIL Threads SoR: mark thread=1 when envelope carries TREE crumbs.
    if isinstance(out, dict) and out.get("tree"):
        out["thread"] = 1
    # Card 1224: a named room says who holds the turn, until when, the body version and its state.
    if nodes and out.get("tree"):
        from agent_coord.server import room_turn
        from agent_coord.server.records.tree import is_hidden_tree

        if not is_hidden_tree(str(out["tree"])):
            out["room"] = room_turn.status(c._cn, root_id, str(out["tree"]), mid)
            # A reply to the room body says which version it read: `answers v2` (now v4).
            letters = [x for x in out.get("chain") or [] if isinstance(x, dict)]
            stamps = rec_mail.read_stamps(c._cn, [int(x.get("id") or 0) for x in letters])
            now_v = out["room"]["body_version"]
            for x in letters:
                st = stamps.get(int(x.get("id") or 0))
                if st is not None and int(x.get("parent_id") or 0) == int(root_id):
                    x["answers"] = f"v{room_turn.body_version(c._cn, int(root_id), st)} (now v{now_v})"
    # latest_id = max this desk can see. Stable under --after and every scope.
    out["latest_id"] = max(visible) if visible else 0
    out["scope"] = scope
    # Card 843: a read that prints letters whole marks them handled for this desk,
    # the same stamp as mill mark (unread = mail_to.opened NULL, receipts too).
    # Short-row --room previews and a room summary print previews; they do not.
    whole = scope in ("branch", "full", "subtree") or (scope == "room" and after_id > 0)
    out["marked"] = _rpc._mark_shown(c, pick, self_bare) if whole else []
    total = len(visible)
    out["room_letters"] = total
    seen = set(visible)
    if scope != "room" and total > 1:
        handle = str(out.get("tree") or root_id) if by_name else str(root_id)
        if scope == "summary":
            out["hint"] = (
                f"summary: root + latest {len(pick) - 1} of {total} letters; "
                f"mill mail-thread {handle} --room for all, "
                "mill mail-thread <id> for one branch"
            )
        else:
            under = 0
            me = next((n for n in nodes if int(n["id"]) == mid), None)
            if me is not None:
                under = sum(
                    1
                    for n in nodes
                    if me["lft"] < n["lft"] <= me["rgt"] and int(n["id"]) in seen
                )
            if scope == "branch":
                out["replies_under"] = under
            more = []
            if scope == "branch" and under:
                more.append(f"--subtree for {under} replies under {mid}")
            if scope == "branch":
                more.append("--full for the whole branch")
            more.append(f"mill mail-thread {root_id} --room for all {total}")
            out["hint"] = f"{scope}: {len(out.get('chain') or [])} of {total} letters; " + "; ".join(more)
    return out


def _mark_ids(body: dict[str, Any]) -> list[int]:
    raw = body.get("ids")
    if isinstance(raw, int):
        raw = [raw]
    elif isinstance(raw, str):
        raw = [part for part in raw.replace(",", " ").split() if part]
    if not isinstance(raw, list) or not raw:
        one = body.get("mail_id") if body.get("mail_id") is not None else body.get("id")
        raw = [one] if one not in (None, "") else []
    if not raw:
        raise CoordError("mark: at least one mail id")
    ids: list[int] = []
    for item in raw:
        try:
            n = int(item)
        except (TypeError, ValueError) as e:
            raise CoordError("mark: mail id required") from e
        if n <= 0:
            raise CoordError("mark: mail id required")
        ids.append(n)
    return ids


def _h_mark(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    """Mark letters handled for this desk. A fetch does not do this (#195)."""
    from agent_coord.server.records import mail as rec_mail
    from agent_coord.server.records import opened as rec_opened

    if not owner:
        raise CoordError("mark: owner required")
    if "state" in body:
        raise CoordError("mark: --state is not a flag")
    ids = _mark_ids(body)
    who = _stored(owner)
    for mid in ids:
        if not rec_mail.get(c._cn, mid):
            raise CoordError(_next("mark: no such mail %s" % mid, "mill trail mail:%s" % mid))
        dests = rec_mail.to_list(c._cn, mid)
        if who not in {_stored(row.get("desk") or "") for row in dests}:
            raise CoordError("mark: mail %s is not in this desk's mailbox" % mid)
    # Card 1451: a letter this desk already read is handled -> handled, not unread -> handled again.
    already = rec_opened.read_ids(c._cn, ids, who)
    for mid in ids:
        rec_opened.insert(c._cn, mid, who)
    try:
        from agent_coord.server import mail_activity as ma

        did = ma.desk_id_for(c._cn, who) or 0
        for mid in ids:
            ma.emit_mark(c._cn, mail_id=int(mid), desk_id=int(did), was_read=int(mid) in already)
            already.add(int(mid))
    except Exception:
        pass
    # Card 1098 item 5b: auto wake-done when the lease's letters are all picked up.
    try:
        from agent_coord.server.records.db import after_commit

        desk = who

        def _auto():
            try:
                from agent_coord.server import wake as wake_mod

                wake_mod.auto_done(c._cn, desk, command="mark")
            except Exception:
                pass

        after_commit(c._cn, _auto)
    except Exception:
        pass
    return {"ok": True, "state": "handled", "ids": ids}


def _h_delete(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    """Card 1241: mill delete NAME empties a roster, label, or tree and stamps trashed."""
    from agent_coord.server.records import name as rec_name

    kind = str(body.get("name_type") or "").strip().lower()
    raw = str(body.get("slug") or body.get("name") or "").strip()
    if not raw:
        raise CoordError("delete: mill delete NAME")
    return rec_name.trash(c._cn, raw, kind, by=owner or "")


def _h_restore(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    """Card 1241: mill restore NAME clears trashed and does not put the contents back."""
    from agent_coord.server.records import name as rec_name

    kind = str(body.get("name_type") or "").strip().lower()
    raw = str(body.get("slug") or body.get("name") or "").strip()
    if not raw:
        raise CoordError("restore: mill restore NAME")
    return rec_name.restore_trashed(c._cn, raw, kind, by=owner or "")


def _h_purge(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    """Card 1241: mill purge is removed."""
    _ = (c, body, project, owner)
    raise CoordError("purge is removed; mill delete NAME")


def _h_rooms(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    """mill rooms: every mail TREE this desk can see (card 958).

    Default: named rooms only (hex-minted plans hidden). --all: Admin only,
    includes hex plans. --sort recency|size|depth|breadth|created|starter
    (default recency); --asc flips the order. Sort is SQL ORDER BY.
    breadth = distinct member desks (senders U recipients).
    --digest (card 975): one short block per room (name, opener, letter and
    member counts, first/last dates, root first line, office-function tags);
    one SQL query, no per-room members walk. Works on live /ws (card 979).
    """
    from agent_coord.server.admin.guard import require_admin
    from agent_coord.server.records import tree as rec_tree

    # HTTP desk-acting cut lives in dispatch() only. Do not call
    # _require_live_ws here: that helper always raises, and dispatch_ws
    # would refuse mill rooms on a live connect (card 979).
    include_hidden = bool(body.get("all"))
    if include_hidden:
        require_admin(c._cn, owner or "")
    sort = str(body.get("sort") or "recency").strip() or "recency"
    asc = bool(body.get("asc"))
    digest = bool(body.get("digest"))
    rows = rec_tree.list_mail_rooms(
        c._cn,
        sort=sort,
        asc=asc,
        include_hidden=include_hidden,
        digest=digest,
    )
    return {
        "rooms": rows,
        "sort": sort,
        "asc": asc,
        "all": include_hidden,
        "digest": digest,
        "count": len(rows),
    }


def _body_duplicate(exc: BaseException) -> bool:
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if getattr(cur, "errno", None) == 1062 or "Duplicate entry" in str(cur):
            return True
        cur = cur.__cause__
    return False


def _body_editor(cn, kind: str, item_id: int) -> tuple[str, str] | None:
    """Who last changed this text and when (UTC, to the second), for the duplicate-key stale line (card 1288).

    The same fields mill_body_replace compares. None when the lookup fails: the caller names no one.
    """
    owner_col = {"mail": "desk_id", "todo": "creator_id"}.get(kind)
    if owner_col is None:
        return None
    stamp = "IFNULL(x.body_updated, x.created)"
    utc = (f"IFNULL(CONVERT_TZ({stamp}, @@session.time_zone, '+00:00'),"
           f" {stamp} + INTERVAL TIMESTAMPDIFF(SECOND, NOW(6), UTC_TIMESTAMP(6)) SECOND)")
    # No DATE_FORMAT: a percent sign in the query text is taken by the connector's %s substitution (card 1160).
    sql = (f"SELECT n.name, {utc} FROM {kind} x"
           f" JOIN name n ON n.id = IFNULL(x.body_updater_id, x.{owner_col}) WHERE x.id = %s")
    try:
        cur = cn.cursor()
        try:
            cur.execute(sql, (int(item_id),))
            rec = cur.fetchone()
        finally:
            cur.close()
    except Exception:
        return None
    if not rec or not rec[0] or not hasattr(rec[1], "strftime"):
        return None
    return str(rec[0]), rec[1].strftime("%Y-%m-%d %H:%M:%S")


def _todo_roster_name(cn, item_id: int) -> str:
    try:
        from agent_coord.server.records.db import scalar

        name = scalar(
            cn,
            "SELECT n.name FROM todo t JOIN name n ON n.id = t.roster_id WHERE t.id = %s",
            (int(item_id),),
        )
    except Exception:
        return ""
    return str(name or "").strip()


def _h_replace_body(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    """Replace one letter or card body, or list its old text (card 1125).

    The text write is mill_body_replace. A duplicate key on the history stamp
    is body:stale plus the reread command; both stale paths name the editor and the
    UTC time when known (card 1288). The unchanged sentence is the
    office's own words. A letter replace tells desks that already opened it
    (card 1236): their opened mark is cleared and they get one mail notice.
    """
    from agent_coord.client.body_read import map_refusal, never_read, refusal_line, stale_line
    from agent_coord.server.records import body as rec_body

    kind = str(body.get("type") or "")
    if kind not in ("mail", "todo"):
        raise CoordError(refusal_line("body:type", kind, 0))
    try:
        item_id = int(body.get("id") or 0)
    except (TypeError, ValueError):
        item_id = 0
    if item_id < 1:
        raise CoordError(refusal_line("body:no_such_item", kind, item_id))
    if body.get("history"):
        order = str(body.get("order") or "newest")
        try:
            return rec_body.history(c._cn, kind, item_id, order)
        except CoordError:
            raise
        except Exception as exc:
            msg = _rpc._sql_refusal(exc)
            if msg is None:
                raise
            raise CoordError(msg) from exc
    text = body.get("body")
    if text is None or text == "":
        raise CoordError(refusal_line("body:no_text", kind, item_id))
    if not owner:
        raise CoordError(refusal_line("body:no_desk", kind, item_id))
    expected = body.get("expected")
    if expected in (None, ""):
        raise CoordError(never_read(kind, item_id, str(owner), file=False))
    roster = ""
    try:
        row = rec_body.replace(c._cn, kind, item_id, owner, str(text), expected)
    except CoordError:
        raise
    except Exception as exc:
        if kind == "todo":
            roster = _rpc._todo_roster_name(c._cn, item_id) or str(project or "")
        if _body_duplicate(exc):
            by, at = _rpc._body_editor(c._cn, kind, item_id) or ("", "")
            raise CoordError(stale_line(kind, item_id, roster, by, at, str(owner))) from exc
        msg = _rpc._sql_refusal(exc)
        if msg is None:
            raise
        raise CoordError(map_refusal(msg, kind, item_id, roster, str(owner)) or msg) from exc
    if kind == "mail":
        from agent_coord.server.mail_push import notify_replaced_readers

        notify_replaced_readers(c._cn, item_id, owner or "")
    _rpc._poke(c, kind, item_id, "replace-body", owner=owner)
    return row
