# -*- coding: utf-8 -*-
"""mail reply command and read-end redaction helpers."""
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
from ..rosters import _connect_roster, _live_dest_kind, _next, _stored
from .send import _turn_plan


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
