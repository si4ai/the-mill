# -*- coding: utf-8 -*-
"""trees, labels and the add/remove pair: attach, move, prune, detach, label and
the name resolvers those commands share.
"""
from __future__ import annotations

from typing import Any

from agent_coord.const import (
    ACTIVITY_TYPES,
    CONST_DESK,
    CONST_HOLD,
    CONST_LABEL,
    CONST_MAIL,
    CONST_ROSTER,
)
from agent_coord.helpers.errors import CoordError
from agent_coord.server.book import Book

import agent_coord.server.api.mill.rpc as _rpc
from .rosters import _live_dest_kind, _next, _stored

def _occupant_type(cn, name: str) -> str:
    """Type that already holds this bare name, or empty when the name is free."""
    from agent_coord.server.records.db import scalar

    rec = scalar(cn, "SELECT type FROM name WHERE name=%s LIMIT 1", (name,))
    if rec is None:
        return ""
    if isinstance(rec, (bytes, bytearray)):
        rec = rec.decode("utf-8")
    return str(rec)


def _h_label(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    from agent_coord.server.records import label as rec_label

    command = _rpc.slug(str(body.get("verb") or ""))
    from agent_coord.client.outbound import canonical_command

    command = canonical_command(command)
    typ = str(body.get("type") or body.get("kind") or "")
    nid = int(body.get("id") or 0)
    if not nid and body.get("ref"):
        nid = _card_ref_id(c._cn, body, command)
    tag = str(body.get("label") or body.get("tag") or "")
    if command == "label":
        return rec_label.select(c._cn, typ, nid)
    if not typ or not nid or not tag:
        raise CoordError("mill label-add/remove: type id label required")
    # An unknown project refuses before the tag is touched (#245).
    _rpc._require_live_project(getattr(c, "_cn", None), project, command)
    if command == "label-add":
        # A new label is created on first use when trust allows (else Admin: mill create label NAME).
        from agent_coord.config import mill_catalog_open
        from agent_coord.server.records import name as rec_name
        from agent_coord.server.records.name import bare as _bare

        tag_b = _bare(tag, CONST_LABEL)
        # A name another type already holds is refused. The error names that type (cards 1237, 1254).
        other = _rpc._occupant_type(c._cn, tag_b)
        if other and other != CONST_LABEL:
            raise CoordError("name in use: %s is a %s; pick another name" % (tag_b, other))
        from agent_coord.helpers.label_ord import TRASHED_LABEL

        if rec_label.trashed_name(c._cn, tag_b):
            raise CoordError(TRASHED_LABEL)
        try:
            if (
                0 < len(tag_b) <= 64
                and rec_name.get(c._cn, tag_b, CONST_LABEL) is None
                and mill_catalog_open(CONST_LABEL)
            ):
                rec_name.host_put(c._cn, tag_b, CONST_LABEL)
            rec = rec_label.put(c._cn, typ, nid, tag, body.get("ord"))
        except CoordError:
            raise
        except Exception as exc:
            msg = _sql_refusal(exc)
            if msg:
                raise CoordError(msg) from exc
            raise
    else:
        rec = rec_label.delete(c._cn, typ, nid, tag)
        # A label that is not on the node is a refusal on the call, not ok (#245).
        if rec and str(rec[0].get("op") or "") == "not-removed":
            raise CoordError("label-remove: %s %s has no label %s" % (typ, nid, _stored(tag)))
    _rpc._poke(c, typ, nid, command, owner=owner, fresh=True)
    return rec


def _h_label_name(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    from agent_coord.server.admin import catalog as admin_cat

    rows = admin_cat.put_label_name(c._cn, owner or "", body)
    return rows


def _poke_tree(c: Book, typ: str, nid: int, *, owner: str | None = None) -> None:
    _rpc._poke(c, typ, nid, typ.upper(), owner=owner)
    from agent_coord.server.records.db import after_commit

    after_commit(c._cn, lambda: _poke_tree_rooms(c, typ, nid, owner=owner))


def _poke_tree_rooms(c: Book, typ: str, nid: int, *, owner: str | None = None) -> None:
    try:
        from agent_coord.server.records import tree as rec_tree
        from agent_coord.server.records.name import by_id
        from agent_coord.server.push import HUB, _desk_room_keys

        payload = {"type": typ, "id": int(nid), "hint": typ.upper()}
        me = _desk_room_keys(_stored(owner or "")) if owner else []
        for row in rec_tree.watchers(c._cn, typ, int(nid)) or []:
            desk = _stored(row.get("desk") or "")
            if me and _desk_room_keys(desk) == me:
                continue
            for k in _desk_room_keys(desk):
                if k in HUB.rooms:
                    HUB.notify(k, payload)
    except Exception:
        pass


def _tree_id(c: Book, typ: str, raw: Any, ref: Any, command: str) -> int:
    """A tree command's id, or its todo named ROSTER/NEED resolved to the id (#706, as #274)."""
    nid = int(raw or 0)
    if not nid and ref:
        nid = _card_ref_id(c._cn, {"ref": ref, "type": typ}, command)
    return nid


def _h_attach(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    from agent_coord.server.records import tree as rec_tree

    parent_t = str(body.get("type_a") or body.get("parent_type") or "")
    parent_id = _tree_id(c, parent_t, body.get("id_a") or body.get("parent_id"), body.get("ref_a"), "attach")
    child_t = str(body.get("type_b") or body.get("type") or "")
    child_id = _tree_id(c, child_t, body.get("id_b") or body.get("id"), body.get("ref_b"), "attach")
    tree = str(body.get("tree") or "")
    rows = rec_tree.add(c._cn, parent_t, parent_id, child_t, child_id, tree=tree)
    _poke_tree(c, child_t, child_id, owner=owner)
    return rows


def _raise_move_plan(
    exc: BaseException,
    c: Book,
    child_t: str,
    child_id: int,
    parent_t: str,
    parent_id: int,
    tree: str,
) -> None:
    """Turn a raw plan signal into a named error (#225)."""
    from agent_coord.server.records import tree as rec_tree

    text = str(exc)
    if "tree parent not found" in text:
        parent_plans = rec_tree.plan_names(c._cn, parent_t, parent_id)
        where = tree or "the named plan"
        if parent_plans:
            raise CoordError(
                "move: parent is on %s, not on %s" % (", ".join(parent_plans), where)
            ) from exc
        raise CoordError("move: tree parent not found on %s" % where) from exc
    plans = rec_tree.plan_names(c._cn, child_t, child_id)
    if len(plans) > 1:
        raise CoordError("move: card is on %s; --tree picks one" % ", ".join(plans)) from exc
    raise CoordError("move: --tree picks one plan") from exc


def _h_move(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    from agent_coord.server.records import tree as rec_tree

    child_t = str(body.get("type") or body.get("type_b") or "")
    child_id = _tree_id(c, child_t, body.get("id") or body.get("id_b"), body.get("ref"), "move")
    parent_t = str(body.get("parent_type") or body.get("type_a") or "")
    parent_id = _tree_id(c, parent_t, body.get("parent_id") or body.get("id_a"), body.get("parent_ref"), "move")
    tree = str(body.get("tree") or "").strip()
    if not tree:
        plans = rec_tree.plan_names(c._cn, child_t, child_id)
        if len(plans) > 1:
            raise CoordError("move: card is on %s; --tree picks one" % ", ".join(plans))
    try:
        rows = rec_tree.move(c._cn, child_t, child_id, parent_t, parent_id, tree=tree)
    except CoordError:
        raise
    except Exception as exc:
        text = str(exc)
        if "tree parent not found" in text or "more than one plan" in text or "which TREE_" in text:
            _raise_move_plan(exc, c, child_t, child_id, parent_t, parent_id, tree)
        raise
    _poke_tree(c, child_t, child_id, owner=owner)
    return rows


def _h_prune(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    from agent_coord.server.records import tree as rec_tree

    typ = str(body.get("type") or body.get("type_b") or "")
    nid = _tree_id(c, typ, body.get("id") or body.get("id_b"), body.get("ref"), "prune")
    tree = str(body.get("tree") or "")
    rows = rec_tree.prune(c._cn, typ, nid, tree=tree)
    _poke_tree(c, typ, nid, owner=owner)
    return rows


def _h_detach(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    from agent_coord.server.records import tree as rec_tree

    typ = str(body.get("type") or body.get("type_b") or "")
    nid = _tree_id(c, typ, body.get("id") or body.get("id_b"), body.get("ref"), "detach")
    tree = str(body.get("tree") or "")
    rows = rec_tree.remove(c._cn, typ, nid, tree=tree)
    _poke_tree(c, typ, nid, owner=owner)
    return rows


def _json_names(raw: Any) -> list[str]:
    """A JSON array of names from a list SP (labels), as a list. NULL or bad text -> []."""
    if not raw:
        return []
    import json

    try:
        got = json.loads(raw if isinstance(raw, str) else bytes(raw).decode("utf-8"))
    except (TypeError, ValueError):
        return []
    return [str(x) for x in got if isinstance(x, str)] if isinstance(got, list) else []


def _card_ref_id(cn, body: dict[str, Any], command: str) -> int:
    """A todo named ROSTER/NEED (body ref) -> its id (#274). 0 when the body has no ref."""
    ref = str(body.get("ref") or "").strip()
    if not ref:
        return 0
    command = {"label-add": "label", "label-remove": "unlabel"}.get(command, command)
    typ = str(body.get("type") or body.get("kind") or "").strip().lower()
    if typ == CONST_HOLD:
        return _hold_ref_id(cn, ref, command)
    if typ != "todo":
        raise CoordError(
            f"{command}: only a todo (ROSTER/NEED) or a hold (its name) goes by name; "
            f"give the {typ or 'activity'} id"
        )
    roster, _, need = ref.partition("/")
    roster, need = _stored(roster.strip()), need.strip()
    if not roster or not need or len(roster) > 64 or len(need) > 64:
        raise CoordError(f"{command}: give the todo as ROSTER/NEED (for example cold-test/fix-login)")
    from agent_coord.server.records import name as rec_name
    from agent_coord.server.records import todo as rec_todo

    if need.isdigit():
        raise CoordError(f"{command}: {need} is a todo id; give the number alone, not {roster}/{need}")
    if rec_name.get(cn, roster, CONST_ROSTER) is None:
        raise CoordError(f"{command}: no roster {roster}")
    row = rec_todo.find(cn, roster, need)
    if not row:
        raise CoordError(f"{command}: no card {need} in {roster} (mill todo {roster} --done lists its cards)")
    return int(row.get("id") or 0)


def _hold_ref_id(cn, name: str, command: str) -> int:
    """A hold named by its resource -> the hold id (#327). A released hold keeps its row."""
    from agent_coord.server.records import hold as rec_hold

    got = rec_hold.peek(cn, "", name)
    if not got.get("id"):
        raise CoordError(f"{command}: no hold named {name[:120]} (mill hold lists every lock)")
    return int(got["id"])


def _add_target(body: dict[str, Any], command: str, cn=None) -> tuple[str, int]:
    """TARGET of mill add/remove: an activity type and a positive id (#265), or a todo ROSTER/NEED (#274)."""
    typ = str(body.get("type") or "").strip().lower()
    try:
        nid = int(body.get("id") or 0)
    except (TypeError, ValueError):
        nid = 0
    if not nid and body.get("ref") and cn is not None:
        nid = _card_ref_id(cn, body, command)
    if typ not in ACTIVITY_TYPES or nid <= 0:
        raise CoordError(
            "%s: TARGET is type:id, type one of %s" % (command, "|".join(ACTIVITY_TYPES))
        )
    return typ, nid


def _add_who(c: Book, body: dict[str, Any], owner: str | None, command: str) -> tuple[str, str, int]:
    """WHO of mill add/remove: (name, kind, name id). Default this desk.

    A desk wins when a desk and a roster share the name. Another desk or any
    roster follows the member-add trust rule.
    """
    from agent_coord.server.admin.guard import require_admin_if_limited
    from agent_coord.server.records import name as rec_name

    self_desk = _stored(owner or "")
    who = _stored(str(body.get("who") or "")) or self_desk
    if not who or len(who) > 64:
        raise CoordError(f"{command}: WHO is a desk or roster name")
    kind = _live_dest_kind(c._cn, who)
    if not kind and command == "remove":
        from agent_coord.server.records.db import scalar

        retired = scalar(
            c._cn,
            "SELECT id FROM name WHERE type = 'desk' AND name = %s AND deleted IS NOT NULL",
            (who,),
        )
        if retired is not None:
            return who, CONST_DESK, int(retired)
    if not kind:
        raise CoordError(f"{command}: no such desk or roster {who}")
    nid = rec_name.get(c._cn, who, kind)
    if nid is None:
        raise CoordError(f"{command}: no such desk or roster {who}")
    if kind != CONST_DESK or who != self_desk:
        require_admin_if_limited(c._cn, self_desk)
    return who, kind, int(nid)


def _sql_refusal(exc: BaseException) -> str | None:
    """A SIGNAL SQLSTATE 45000 is a refusal written for people: its text, no code prefix (#270)."""
    if str(getattr(exc, "sqlstate", "") or "") == "45000":
        msg = str(getattr(exc, "msg", "") or "").strip()
        return msg or None
    # 0.8.0: a kind-checked FK (1452) or a CHECK (3819) refusal, in plain words.
    from agent_coord.server.records.db import fk_refusal

    return fk_refusal(exc)


def _h_add_remove(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    """mill add|remove TYPE:ID [WHO]: SQL refusals come back as one plain line (#270)."""
    del project  # the target decides, not the seat roster
    try:
        return _add_remove(c, body, owner)
    except CoordError:
        raise
    except Exception as exc:
        msg = _sql_refusal(exc)
        if msg is None:
            raise
        raise CoordError(msg) from exc


def _add_remove(c: Book, body: dict[str, Any], owner: str | None) -> Any:
    """mill add|remove TYPE:ID [WHO] (#265). One pair, branching on the target kind.

    mail: WHO's recipient rows on that letter and every letter under it (node).
    Watchers never watch mail. Every other kind: one watcher row (type, id, WHO);
    a roster row expands to its members when it wakes them. --hint is add-only
    and watcher-only.
    """
    from agent_coord.client.outbound import canonical_command
    from agent_coord.helpers.bounds import bound_watcher_hint
    from agent_coord.server.records import mail as rec_mail
    from agent_coord.server.records import watcher as rec_w
    from agent_coord.server.records.label import _activity_live

    command = canonical_command(str(body.get("verb") or ""))
    if command not in ("add", "remove"):
        raise CoordError("add/remove: command is add or remove")
    typ, nid = _add_target(body, command, c._cn)
    raw_hint = body.get("hint")
    has_hint = raw_hint is not None and str(raw_hint) != ""
    if has_hint and (command != "add" or typ == CONST_MAIL):
        raise CoordError(f"{command}: --hint is for add on a watched kind, not {typ}")
    if command == "add":
        if not _activity_live(c._cn, typ, nid):
            raise CoordError(f"{command}: no {typ} {nid}")
    else:
        from agent_coord.server.records.db import scalar

        if scalar(c._cn, "SELECT 1 FROM activity WHERE type = %s AND id = %s", (typ, nid)) is None:
            raise CoordError(f"{command}: no {typ} {nid}")
    who, kind, who_id = _add_who(c, body, owner, command)
    if typ != CONST_MAIL and kind == CONST_ROSTER:
        raise CoordError(f"{command}: WHO is a roster; name a desk")
    out: dict[str, Any] = {"ok": True, "verb": command, "type": typ, "id": nid, "who": who, "kind": kind}
    if typ == CONST_MAIL:
        # #sec S-3: only a desk that can already read this letter may change who
        # is on it (including adding itself). Admin, sender, recipient, or a
        # participant of its room.
        # #672 S-3: every desk reads every letter, so any seated desk may add
        # itself (a visible join without posting), as a reply would join it.
        # Adding or removing another desk still needs the caller to be the
        # sender, a recipient, a participant of its room, or Admin.
        self_join = command == "add" and kind == CONST_DESK and who == _stored(owner or "")
        if not self_join and not _rpc._mail_reader(c, nid, owner):
            raise CoordError(
                f"{command}: not allowed on mail {nid}; "
                "you are not its sender, a recipient, or a participant of its room "
                "(you may add yourself)"
            )
        from agent_coord.server import mail_activity as ma

        node_before = ma.node_recipients(c._cn, nid)  # card 1454: the log is the diff of this
        if command == "add":
            before = {_stored(r.get("desk") or "") for r in rec_mail.to_list(c._cn, nid) or []}
            out.update(rec_mail.to_node_put(c._cn, nid, who_id))
            ma.log_node_recipient_change(c._cn, nid, node_before)
            try:
                from agent_coord.server.mail_push import compact_mail
                from agent_coord.server.push import emit

                letter = rec_mail.letter_row(c._cn, nid)
                dests = rec_mail.to_list(c._cn, nid) or []
                for row in dests:
                    d = _stored(row.get("desk") or "")
                    if d and d not in before and letter:
                        emit(c._cn, d, "mail", compact_mail(letter, dests, d))
            except Exception:
                pass
        else:
            out.update(rec_mail.to_node_delete(c._cn, nid, who_id))
            ma.log_node_recipient_change(c._cn, nid, node_before)
        return out
    if command == "add":
        hint = bound_watcher_hint(str(raw_hint or ""))
        out["rows"] = rec_w.set_hint(c._cn, typ, nid, who_id, hint)
        out["hint"] = hint or None
        return out
    from agent_coord.server.records.db import scalar

    if scalar(c._cn, "SELECT 1 FROM watcher WHERE type = %s AND id = %s AND desk_id = %s",
              (typ, nid, who_id)) is None:
        raise CoordError(_next(f"remove: {who} is not watching {typ}:{nid}", f"see watchers: mill trail {typ}:{nid}"))
    rec_w.delete(c._cn, typ, nid, who_id)
    out["removed"] = 1
    return out
