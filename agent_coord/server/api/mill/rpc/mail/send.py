# -*- coding: utf-8 -*-
"""mail send command, turn plans, and room-cast copy helpers."""
from __future__ import annotations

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
from ..rosters import _connect_roster, _live_dest_kind, _next, _stored
import secrets
from .presence import _offline_dests, _presence_lines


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
    try:
        from agent_coord.server.hc_shadow import shadow_letter_sent

        shadow_letter_sent(c._cn, mid, raw, reply=room_only is not None)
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
