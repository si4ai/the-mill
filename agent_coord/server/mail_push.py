"""MAIL pushes. No watcher. Recipients hear the mail. A receipt returns to the sender.

A replace of a letter uses the same path for desks that already opened it.
"""

from __future__ import annotations

from agent_coord.server.records import mail as rec_mail


def _nm(value: object) -> str:
    """Stored desk name."""
    return str(value or "").strip()

# A typical letter arrives whole; a letter is at most 4096 characters, so a
# connect sync of many missed letters stays bounded (#584).
BODY_CAP = 1024
# Addressed live wakes carry the whole letter (card 902); letters cap at 4096.
LETTER_CAP = 4096


def cut_marker(mail_id: int, remaining: int) -> str:
    """Visible ASCII tail when a body is cut (card 902). Counts inside the cap."""
    return f"... [cut: {int(remaining)} more chars, mill mail-thread {int(mail_id)}]"


def clip_body(raw: object, mail_id: int, cap: int) -> dict:
    """The body, whole when it fits. A cut ends with a visible tail inside cap."""
    text = str(raw or "")
    limit = int(cap)
    if limit < 1:
        limit = BODY_CAP
    if len(text) <= limit:
        return {"body": text}
    # Tail counts inside the cap. Remaining digit width can shift length; settle.
    rem = len(text)
    prefix = 0
    tail = cut_marker(mail_id, rem)
    for _ in range(12):
        tail = cut_marker(mail_id, rem)
        prefix = max(0, limit - len(tail))
        rem2 = len(text) - prefix
        if rem2 == rem and prefix + len(tail) <= limit:
            break
        rem = rem2
    else:
        tail = cut_marker(mail_id, rem)
        prefix = max(0, limit - len(tail))
        rem = len(text) - prefix
        tail = cut_marker(mail_id, rem)
        prefix = max(0, limit - len(tail))
        rem = len(text) - prefix
        tail = cut_marker(mail_id, rem)
        prefix = max(0, limit - len(tail))
    return {
        "body": text[:prefix] + tail,
        "body_trunc": True,
        "body_chars": len(text),
        "read": f"mill mail-thread {int(mail_id)}",
    }


def _body(raw: object, mail_id: int, *, reason: str | None = None) -> dict:
    """Preview cap for room/replay; whole letter for addressed (card 902)."""
    cap = LETTER_CAP if (reason or "").strip().lower() == "addressed" else BODY_CAP
    return clip_body(raw, mail_id, cap)


def compact_mail(
    letter: dict,
    dest_rows: list[dict],
    for_desk: str,
    *,
    reason: str | None = None,
) -> dict:
    """Short mail for one mail_to desk."""
    want = _nm(for_desk)
    tos: list[str] = []
    mine: dict = {}
    for row in dest_rows or []:
        desk = _nm(row.get("desk"))
        if desk:
            tos.append(desk)
        if desk == want:
            mine = row
    mid = int(letter.get("id") or 0)
    return {
        "kind": "mail",
        "id": mid,
        "created": letter.get("created"),
        "from": _nm(letter.get("desk") or letter.get("sender")),
        "sender": _nm(letter.get("desk") or letter.get("sender")),
        "mail_tos": tos,
        "to": list(tos),
        "roster_id": letter.get("sender_roster"),
        "opened": mine.get("opened"),
        "receipt": int(mine.get("receipt") or 0),
        **_body(letter.get("body"), mid, reason=reason),
    }


def compact_receipt(row: dict) -> dict:
    """Open of a receipt-flagged mail, for the sender."""
    mid = int(row.get("id") or row.get("mail_id") or 0)
    return {
        "kind": "receipt",
        "id": mid,
        "created": row.get("created"),
        **_body(row.get("body"), mid),
        "mail_to": _nm(row.get("desk") or row.get("opener")),
        "opened": row.get("opened") or row.get("updated"),
    }


def _room_name(cn, mail_id: int) -> str | None:
    """The letter's room name, or None off a room or on a minted thread tree (#627)."""
    from agent_coord.server.records.tree import is_hidden_tree

    try:
        name = str((rec_mail.tree_crumbs(cn, int(mail_id)) or {}).get("tree") or "")
    except Exception:
        return None
    return name if name and not is_hidden_tree(name) else None

def wake_reason_for_dest(row: dict, room_members: set[str]) -> str:
    """Wake reason for one mail_to row.

    A receipt-required dest is always addressed (card 1093): room-copy quiet
    and --wake-on addressed must not suppress it. Named dests stay addressed;
    ordinary room copies stay room.
    """
    desk = str(row.get("desk") or "").strip()
    if int(row.get("receipt") or 0) == 1:
        return "addressed"
    return "room" if desk in room_members else "addressed"


def counts_as_waiting(
    *, pending: int = 0, unread: bool = False, unopened_receipt: bool = False
) -> bool:
    """True when a wake still has work (card 1093 / item 5 empty-skip hook).

    An unopened receipt letter is never skippable as empty. Item 5 calls this
    (or has_unopened_receipt) before logging skipped reason=empty.
    """
    return bool(int(pending or 0)) or bool(unread) or bool(unopened_receipt)


def has_unopened_receipt(cn, desk: str) -> bool:
    """True when this desk has a receipt=1 mail_to with opened still NULL.

    Item 5's empty-wake skip and owed/ring paths must treat this as waiting work
    until the dest opens (mark/reply/thread) or the letter expires.
    """
    from agent_coord.const import CONST_DESK
    from agent_coord.server.records.name import bare, get as name_get

    who = bare(str(desk or "").strip(), CONST_DESK)
    if not who:
        return False
    did = name_get(cn, who, CONST_DESK)
    if not did:
        return False
    cur = cn.cursor()
    try:
        cur.execute(
            "SELECT 1 FROM mail_to t"
            " WHERE t.type='mail' AND t.desk_id=%s AND t.receipt=1"
            " AND t.opened IS NULL LIMIT 1",
            (int(did),),
        )
        row = cur.fetchone()
        if not row:
            return False
        # MagicMock cn yields a truthy row whose int() is 1; require a real scalar.
        val = row[0]
        if not isinstance(val, (int, str, bytes, bytearray)):
            return False
        try:
            return int(val) == 1
        except (TypeError, ValueError):
            return False
    except Exception:
        return False
    finally:
        cur.close()


def push_mail(
    cn,
    mail_id: int,
    *,
    room_only: set[str] | None = None,
    desks: set[str] | None = None,
) -> None:
    """Async MAIL item to every mail_to desk. Does not plant a watcher.

    room_only (#627): dests that get this letter as room members (reply-all);
    their wake says reason room. Every other dest was named: addressed.
    A receipt-required dest is always addressed (card 1093), even as a room copy.
    desks, when passed, limits that to those recipient names (card 1236).
    """
    from agent_coord.server.push import emit

    letter = rec_mail.letter_row(cn, int(mail_id))
    if not letter:
        return
    dests = rec_mail.to_list(cn, int(mail_id))
    room = _room_name(cn, int(mail_id))
    members = set(room_only or ())
    # None means every recipient. An empty set means none.
    only = None if desks is None else {str(d).strip() for d in desks if str(d or "").strip()}
    for row in dests:
        desk = str(row.get("desk") or "")
        if not desk:
            continue
        if only is not None and desk not in only:
            continue
        reason = wake_reason_for_dest(row, members)
        emit(
            cn,
            desk,
            "mail",
            compact_mail(letter, dests, desk, reason=reason),
            reason=reason,
            room=room,
        )


def _opened_set(value: object) -> bool:
    """True when this mail_to row was read. Inbox unread is a null opened."""
    return value not in (None, "")


def notify_replaced_readers(cn, mail_id: int, actor: str) -> list[str]:
    """One mail notice to each recipient who already opened this letter.

    Clears opened for those desks so the letter is unread in inbox again.
    Receipt stays. History stays. The acting desk is not told, and neither
    is a recipient whose opened mark is still empty. A later replace tells
    a desk again once that desk has opened the letter.
    """
    from agent_coord.const import CONST_DESK
    from agent_coord.server.records.db import commit as db_commit
    from agent_coord.server.records.name import bare

    mid = int(mail_id)
    dests = rec_mail.to_list(cn, mid)
    who = bare(str(actor or ""), CONST_DESK) if str(actor or "").strip() else ""
    names: list[str] = []
    ids: list[int] = []
    for row in dests or []:
        desk = str(row.get("desk") or "").strip()
        if not desk or (who and desk == who):
            continue
        if not _opened_set(row.get("opened")):
            continue
        try:
            did = int(row.get("desk_id") or 0)
        except (TypeError, ValueError):
            did = 0
        if did < 1:
            continue
        names.append(desk)
        ids.append(did)
    if not names:
        return []
    marks = ",".join(["%s"] * len(ids))
    cur = cn.cursor()
    try:
        cur.execute(
            "UPDATE mail_to SET opened = NULL"
            " WHERE type = 'mail' AND id = %s AND opened IS NOT NULL"
            " AND desk_id IN (" + marks + ")",
            (mid, *ids),
        )
    finally:
        cur.close()
    # Card 1469: one handled -> unread row per desk, on this connection after the UPDATE, so the un-read
    # and its log row commit together (the transition write commits the open UPDATE with it).
    try:
        from agent_coord.server import mail_activity as ma

        for did in ids:
            ma.emit_body_replace(cn, mail_id=mid, desk_id=did)
    except Exception:
        pass
    db_commit(cn)
    push_mail(cn, mid, desks=set(names))
    return names


def push_receipt(cn, row: dict) -> None:
    """Async receipt to the sender when this open is the first and receipt is set."""
    from agent_coord.server.push import emit

    if int(row.get("push_receipt") or 0) != 1:
        return
    sender = str(row.get("sender") or "")
    if not sender:
        return
    emit(cn, sender, "receipt", compact_receipt(row))
