"""Public mail formatting, lean body truncation, and mail chains."""

from __future__ import annotations

import agent_coord.server.records.mail as _mail


def public_mail_tos(dest_rows: list[dict]) -> list[dict]:
    """Agent-facing mail_to cast: [{deskId, receipt}, ...] (+ opened when receipt=1).

    mail_to has no roster column; roster lives on the letter (mail.roster_id).
    Card 1093: receipt dests carry opened so the Wall HR chip clears once opened.
    """
    out: list[dict] = []
    for r in dest_rows or []:
        desk = str(r.get("desk") or "").strip()
        if not desk:
            continue
        receipt = int(r.get("receipt") or 0)
        entry: dict = {"deskId": desk, "receipt": receipt}
        if receipt == 1:
            entry["opened"] = r.get("opened")
        out.append(entry)
    return out


def public_sender(row: dict) -> dict:
    """Sender identity: {deskId, roster}. Roster is the project or role name."""
    existing = row.get("sender")
    if isinstance(existing, dict):
        desk = str(existing.get("deskId") or existing.get("desk") or "").strip()
        aff_raw = existing.get("roster")
        aff = str(aff_raw).strip() if aff_raw else None
        return {"deskId": desk, "roster": aff or None}

    sender_raw = existing or row.get("desk") or row.get("src") or ""
    desk = str(sender_raw).strip() if sender_raw else ""
    aff_raw = (
        row.get("sender_roster")
        if row.get("sender_roster") is not None
        else row.get("sender_aff")
    )
    # Do NOT use row["roster"] - that is dest roster on join rows.
    aff = str(aff_raw).strip() if aff_raw else None
    return {"deskId": desk, "roster": aff or None}


def room_cast(pub_or_sender, mail_tos: list[dict] | None = None) -> list[dict]:
    """Visibility cast = sender union mail_tos (deskId + roster; no receipt on sender).

    Every room includes the sender and all mail_to dests.
    """
    if isinstance(pub_or_sender, dict) and "mail_tos" in pub_or_sender:
        sender = pub_or_sender.get("sender") or {}
        tos = list(pub_or_sender.get("mail_tos") or [])
    else:
        sender = pub_or_sender if isinstance(pub_or_sender, dict) else {}
        tos = list(mail_tos or [])
    out: list[dict] = []
    seen: set[str] = set()
    desk = ""
    aff = None
    if isinstance(sender, dict):
        desk = str(sender.get("deskId") or sender.get("desk") or "")
        aff = sender.get("roster")
    elif sender:
        desk = str(sender)
    if desk and desk not in seen:
        seen.add(desk)
        out.append({"deskId": desk, "roster": aff if aff else None})
    for t in tos:
        d = str((t or {}).get("deskId") or (t or {}).get("desk") or "")
        if not d or d in seen:
            continue
        seen.add(d)
        out.append(
            {
                "deskId": d,
                "roster": (t or {}).get("roster") or None,
            }
        )
    return out


MAIL_BODY_LIST_MAX = 256


def lean_body(
    text: str | None,
    n: int = MAIL_BODY_LIST_MAX,
    *,
    mail_id: int | None = None,
) -> tuple[str, bool]:
    """Truncate letter body for list/poll. Returns (body, truncated).

    When cut, the body ends with a visible ASCII tail (card 902). The tail
    counts inside the cap. mail_id fills the mill mail-thread tip when known.
    """
    body = text if isinstance(text, str) else ("" if text is None else str(text))
    limit = int(n) if n and int(n) > 0 else _mail.MAIL_BODY_LIST_MAX
    if len(body) <= limit:
        return body, False
    mid = int(mail_id or 0)
    rem = len(body)
    prefix = 0
    tail = ""
    for _ in range(12):
        if mid:
            tail = f"... [cut: {rem} more chars, mill mail-thread {mid}]"
        else:
            tail = f"... [cut: {rem} more chars]"
        prefix = max(0, limit - len(tail))
        rem2 = len(body) - prefix
        if rem2 == rem and prefix + len(tail) <= limit:
            break
        rem = rem2
    else:
        if mid:
            tail = f"... [cut: {rem} more chars, mill mail-thread {mid}]"
        else:
            tail = f"... [cut: {rem} more chars]"
        prefix = max(0, limit - len(tail))
        rem = len(body) - prefix
        if mid:
            tail = f"... [cut: {rem} more chars, mill mail-thread {mid}]"
        else:
            tail = f"... [cut: {rem} more chars]"
        prefix = max(0, limit - len(tail))
    return body[:prefix] + tail, True


def _to_desk(t) -> str:
    if isinstance(t, dict):
        return str(t.get("deskId") or t.get("desk") or "").strip()
    return str(t or "").strip()


def public_mail(
    row: dict,
    dest_rows: list[dict] | None = None,
    *,
    crumbs: dict | None = None,
    lean: bool = False,
    lean_n: int = MAIL_BODY_LIST_MAX,
) -> dict:
    """Public MAIL: id, created, from, sender, body, mail_tos (+ crumbs).

    `from` is the sender desk name, the one key every letter row carries
    (short rows and push arrivals too, card 837); `sender` adds its roster.
    `to` is the recipient desk names on every full letter and push arrival.

    lean=True (list/poll): truncate body to lean_n and set body_trunc when clipped.
    """
    mid = int(row.get("id") or 0)
    sender = _mail.public_sender(row)

    created = row.get("created")
    if created is None:
        created = row.get("updated")
    if hasattr(created, "isoformat"):
        try:
            created = created.isoformat(sep=" ")
        except TypeError:
            created = created.isoformat()
    elif created is not None:
        created = str(created)

    if dest_rows is not None:
        mail_tos = _mail.public_mail_tos(dest_rows)
    else:
        mail_tos = list(row.get("mail_tos") or [])

    body = row.get("body") or ""
    trunc = False
    body_chars = len(body) if isinstance(body, str) else len(str(body or ""))
    if lean:
        body, trunc = _mail.lean_body(body, lean_n, mail_id=mid)

    out: dict = {
        "id": mid,
        "created": created,
        "from": sender["deskId"],
        "sender": sender,
        "body": body,
        "mail_tos": mail_tos,
        # The plain recipient list, as `from` is the plain sender (card 837).
        "to": [d for d in (_mail._to_desk(t) for t in mail_tos) if d],
    }
    if trunc:
        out["body_trunc"] = True
        out["body_chars"] = body_chars
        out["read"] = f"mill mail-thread {mid}"
    # Card 1224: the desks this letter reached with no ring (mail_to.asked 0). The rest of `to` were named.
    if dest_rows:
        copied = [
            str(d.get("desk") or "") for d in dest_rows
            if d.get("asked") is not None and int(d.get("asked") or 0) == 0 and d.get("desk")
        ]
        if copied:
            out["copied"] = copied
    if row.get("body_updated") not in (None, ""):
        from agent_coord.client.body_read import stamp_text

        when = stamp_text(row.get("body_updated"))
        if when:
            out["body_updated"] = when
            who = str(row.get("body_updater") or "").strip()
            if who:
                out["body_updater"] = who
                out["edited"] = f"edited by {who} at {when}"
    if crumbs:
        for k in ("tree", "root_id", "root_type", "parent_id", "parent_type"):
            if k in crumbs and crumbs[k] is not None and crumbs[k] != "":
                out[k] = crumbs[k]
    return out


def public_mail_chain(
    cn, mail_id: int, ids: list[int] | None = None, room: "RoomRead | None" = None
) -> dict:
    """TREE/chain for one mail id as lean MAIL rows.

    ids=None: off-tree mail => chain of [self]; on-tree => every mail node on
    that TREE in nested-set order, each with crumbs. ids given: only those
    letters, in the given order (branch / subtree / summary reads).
    Does not expose opened.
    """
    mid = int(mail_id)
    r = room if room is not None and room.mail_id == mid else _mail.RoomRead(cn, mid)
    crumbs = r.crumbs

    if ids is not None:
        mail_ids = [int(i) for i in ids if int(i or 0)]
    else:
        mail_ids = r.ids()

    letters = _mail.letters_by_id(cn, mail_ids)
    dests = _mail.tos_by_id(cn, mail_ids)
    crumbs_by = r.crumbs_for(cn, mail_ids)

    chain: list[dict] = []
    for nid in mail_ids:
        letter = letters.get(nid)
        if not letter:
            # Fallback: join row from mill_mail_get (may lack sender_roster pre-migrate)
            mrows = _mail.get(cn, nid)
            if not mrows:
                continue
            letter = mrows[0]
        chain.append(
            _mail.public_mail(letter, dests.get(nid, []), crumbs=crumbs_by.get(nid) or None)
        )

    out: dict = {"id": mid, "chain": chain}
    if crumbs:
        for k in ("tree", "root_id", "root_type", "parent_id", "parent_type"):
            if k in crumbs and crumbs[k] is not None and crumbs[k] != "":
                out[k] = crumbs[k]
    return out


def public_chain(cn, mail_id: int) -> dict:
    """Alias for public_mail_chain (lean TREE/chain)."""
    return _mail.public_mail_chain(cn, mail_id)
