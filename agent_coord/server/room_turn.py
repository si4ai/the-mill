# -*- coding: utf-8 -*-
"""Card 1224 / 1464: the room is a hub the opener steers.

The opener's letter names the desks that answer now. Each named desk has its own
turn, a lease on that letter (mail_to.turn_until, ended by turn_end):

    live      turn_until set, turn_end NULL
    answered  the desk wrote a letter in the room
    expired   the lease lapsed first (the sweep): the opener rings once and the
              desk becomes a copy (asked 0), so nothing rings it again
    superseded the opener gave the same desk a newer turn
    closed    the room was done when the lease lapsed (no ring)

A room is planned when its first letter carries a `done when:` line. Only then
does the opener's letter start leases without --turn (default 30m). --turn starts
them in any named room. A room whose first line says `state: done` refuses letters.
Copies (mail_to.asked 0) hold no lease and are never rung.
"""
from __future__ import annotations

import re
from typing import Any

DEFAULT_S = 30 * 60
CAP_S = 4 * 60 * 60
SWEEP_EVERY_S = 30

_DURATION = re.compile(r"^(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?$")
_DONE = re.compile(r"\bstate:\s*done\b", re.IGNORECASE)
_DONE_WHEN = re.compile(r"(?im)^\s*done when:\s*\S")


class TurnError(ValueError):
    """A refusal the caller prints as one line; nothing was written."""


def parse_duration(text: str) -> tuple[int, bool]:
    """(seconds, capped) for 30m, 2h, 1h30m or 90s. TurnError on anything else.

    More than 4h is cut to 4h and says so (capped True)."""
    raw = str(text or "").strip().lower()
    m = _DURATION.match(raw) if raw else None
    if not m or not any(m.groups()):
        raise TurnError(f"--turn {raw[:20]!r} is not a duration; use 30m, 2h or 90s (at most 4h)")
    h, mi, s = (int(g or 0) for g in m.groups())
    total = h * 3600 + mi * 60 + s
    if total <= 0:
        raise TurnError("--turn must be more than zero")
    if total > CAP_S:
        return CAP_S, True
    return total, False


def is_done_text(body: str) -> bool:
    """True when the first line of a room body says state: done."""
    first = str(body or "").strip().split("\n", 1)[0]
    return bool(_DONE.search(first))


def is_planned_text(body: str) -> bool:
    return bool(_DONE_WHEN.search(str(body or "")))


def room_root(cn, mail_id: int) -> dict[str, Any] | None:
    """{id, tree, sender, body} of the room this letter sits on, or None off a named room."""
    from agent_coord.server.records import mail as rec_mail
    from agent_coord.server.records.tree import is_hidden_tree

    crumbs = rec_mail.tree_crumbs(cn, int(mail_id))
    tree = str((crumbs or {}).get("tree") or "")
    if not tree or is_hidden_tree(tree):
        return None
    rid = int(crumbs.get("root_id") or 0)
    letter = rec_mail.letter_row(cn, rid) if rid else None
    if not letter:
        return None
    return {
        "id": rid,
        "tree": tree,
        "sender": str(letter.get("desk") or ""),
        "body": str(letter.get("body") or ""),
    }


def refusal_if_done(cn, mail_id: int) -> str:
    """The one refusal line when the room under this letter is done, else ''."""
    root = room_root(cn, mail_id)
    if root and is_done_text(root["body"]):
        return (
            f"room {root['tree']} is done (state: done on its first line); "
            f"a new topic gets a new room, or the opener sets state: open with mill replace-body mail {root['id']}"
        )
    return ""


def _room_letter_ids(cn, mail_id: int) -> list[int]:
    cur = cn.cursor()
    try:
        cur.execute(
            "SELECT c.id FROM tree t JOIN tree c ON c.name_id = t.name_id AND c.type = 'mail'"
            " WHERE t.type = 'mail' AND t.id = %s",
            (int(mail_id),),
        )
        return [int(r[0]) for r in cur.fetchall() or []]
    finally:
        cur.close()


def start(cn, mail_id: int, sender: str, seconds: int, *, tree_mail_id: int | None = None) -> int:
    """Start a lease for each desk named (asked 1) on this letter. Returns how many.

    The same desk's older live turns in this room end as superseded first."""
    from agent_coord.server.records.name import get as name_get

    sender_id = name_get(cn, sender, "desk") or 0
    ids = _room_letter_ids(cn, tree_mail_id or mail_id)
    cur = cn.cursor()
    try:
        if ids:
            marks = ",".join(["%s"] * len(ids))
            cur.execute(
                "UPDATE mail_to SET turn_end = 'superseded'"
                " WHERE type = 'mail' AND turn_until IS NOT NULL AND turn_end IS NULL"
                " AND id <> %s AND id IN (" + marks + ")"
                " AND desk_id IN (SELECT desk_id FROM (SELECT desk_id FROM mail_to"
                " WHERE type = 'mail' AND id = %s AND asked = 1) x)",
                (int(mail_id), *ids, int(mail_id)),
            )
        cur.execute(
            "UPDATE mail_to SET turn_until = MILL_NOW() + INTERVAL %s SECOND, turn_end = NULL"
            " WHERE type = 'mail' AND id = %s AND asked = 1 AND desk_id <> %s",
            (int(seconds), int(mail_id), int(sender_id)),
        )
        return int(cur.rowcount or 0)
    finally:
        cur.close()


def answered(cn, mail_id: int, desk: str) -> int:
    """This desk wrote a letter in the room: its live turns there end as answered."""
    from agent_coord.server.records.name import get as name_get

    did = name_get(cn, desk, "desk") or 0
    ids = _room_letter_ids(cn, mail_id)
    if not did or not ids:
        return 0
    marks = ",".join(["%s"] * len(ids))
    cur = cn.cursor()
    try:
        cur.execute(
            "UPDATE mail_to SET turn_end = 'answered'"
            " WHERE type = 'mail' AND desk_id = %s AND turn_until IS NOT NULL AND turn_end IS NULL"
            " AND id IN (" + marks + ")",
            (int(did), *ids),
        )
        return int(cur.rowcount or 0)
    finally:
        cur.close()


def live(cn, mail_id: int) -> list[dict[str, Any]]:
    """The live turns in the room under this letter: [{desk, letter, until, left_s}], soonest first."""
    ids = _room_letter_ids(cn, mail_id)
    if not ids:
        return []
    marks = ",".join(["%s"] * len(ids))
    cur = cn.cursor()
    try:
        cur.execute(
            "SELECT n.name, t.id, t.turn_until,"
            " TIMESTAMPDIFF(SECOND, MILL_NOW(), t.turn_until)"
            " FROM mail_to t JOIN name n ON n.id = t.desk_id"
            " WHERE t.type = 'mail' AND t.turn_until IS NOT NULL AND t.turn_end IS NULL"
            " AND t.id IN (" + marks + ") ORDER BY t.turn_until, n.name",
            tuple(ids),
        )
        rows = cur.fetchall() or []
    finally:
        cur.close()
    return [
        {
            "desk": str(r[0]),
            "letter": int(r[1]),
            "until": str(r[2]),
            "left_s": max(0, int(r[3] or 0)),
        }
        for r in rows
    ]


def body_version(cn, root_id: int, stamp: Any = None) -> int:
    """v1 is the first text; each replace-body adds one. With a stamp: the version that stood then."""
    from agent_coord.server.records.db import scalar_done

    if stamp is None:
        n = scalar_done(
            cn,
            "SELECT COUNT(*) FROM activity_history WHERE type = 'mail' AND activity_id = %s",
            (int(root_id),),
        )
    else:
        n = scalar_done(
            cn,
            "SELECT COUNT(*) FROM activity_history WHERE type = 'mail' AND activity_id = %s"
            " AND old_updated < %s",
            (int(root_id), stamp),
        )
    return 1 + int(n or 0)


def status(cn, root_id: int, tree: str, mail_id: int) -> dict[str, Any]:
    """What a desk reads about the room: state, opener, body version, live turns and one line.

    `mail_id` is any letter of the room; the line is `turn: DESK until HH:MM UTC (vN)`."""
    from agent_coord.server.records import mail as rec_mail

    letter = rec_mail.letter_row(cn, int(root_id)) or {}
    body = str(letter.get("body") or "")
    version = body_version(cn, int(root_id))
    turns = live(cn, mail_id)
    state = "done" if is_done_text(body) else "open"
    out: dict[str, Any] = {
        "room": tree,
        "opener": str(letter.get("desk") or ""),
        "state": state,
        "body_version": version,
        "turn": turns,
    }
    if turns:
        parts = [f"{t['desk']} until {str(t['until'])[11:16]} UTC" for t in turns]
        out["line"] = f"turn: {'; '.join(parts)} (body v{version})"
    else:
        out["line"] = f"turn: none (body v{version}, state {state})"
    return out


def sweep(cn) -> list[dict[str, Any]]:
    """End every lapsed live turn once. Each ring the opener once (never the expired desk).

    The UPDATE that ends a turn is the one that wins it, so two sweeps never ring twice.
    Returns [{desk, letter, room, opener, rang}] for the turns this call ended."""
    cur = cn.cursor()
    try:
        cur.execute(
            "SELECT t.id, t.desk_id, n.name FROM mail_to t JOIN name n ON n.id = t.desk_id"
            " JOIN (SELECT MILL_NOW() AS n) clk"
            " WHERE t.type = 'mail' AND t.turn_until IS NOT NULL AND t.turn_end IS NULL"
            " AND t.turn_until <= clk.n ORDER BY t.turn_until, t.id LIMIT 200"
        )
        due = [(int(a), int(b), str(c)) for a, b, c in cur.fetchall() or []]
    finally:
        cur.close()
    out: list[dict[str, Any]] = []
    for mid, did, desk in due:
        root = room_root(cn, mid)
        closed = bool(root and is_done_text(root["body"]))
        cur = cn.cursor()
        try:
            cur.execute(
                "UPDATE mail_to JOIN (SELECT MILL_NOW() AS n) clk"
                " SET turn_end = %s, asked = IF(%s, asked, 0)"
                " WHERE type = 'mail' AND id = %s AND desk_id = %s"
                " AND turn_until IS NOT NULL AND turn_end IS NULL AND turn_until <= clk.n",
                ("closed" if closed else "expired", 1 if closed else 0, mid, did),
            )
            won = int(cur.rowcount or 0) == 1
        finally:
            cur.close()
        if not won:
            continue
        rec = {"desk": desk, "letter": mid, "room": (root or {}).get("tree", ""),
               "opener": (root or {}).get("sender", ""), "rang": False}
        if root and not closed and root["sender"] and root["sender"] != desk:
            rec["rang"] = _ring_opener(cn, root, desk, mid)
        out.append(rec)
    try:
        cn.commit()
    except Exception:
        pass
    return out


def _ring_opener(cn, root: dict[str, Any], desk: str, letter: int) -> bool:
    """One hint to the opener: `turn expired: DESK`. False when it could not be handed over."""
    from agent_coord.server.push import emit

    try:
        emit(
            cn,
            root["sender"],
            "hint",
            {
                "kind": "hint",
                "type": "mail",
                "id": int(root["id"]),
                "hint": f"turn expired: {desk}",
                "detail": {"room": root["tree"], "desk": desk, "letter": int(letter)},
            },
        )
        return True
    except Exception:
        return False


def run_sweep() -> dict[str, Any]:
    """The server's periodic pass, on its own book connection. Never raises."""
    from agent_coord.server.records.db import connect

    cn = None
    try:
        cn = connect()
        ended = sweep(cn)
        return {"ok": True, "ended": len(ended), "rang": sum(1 for e in ended if e["rang"])}
    except Exception as e:
        return {"ok": False, "error": type(e).__name__}
    finally:
        if cn is not None:
            try:
                cn.close()
            except Exception:
                pass
