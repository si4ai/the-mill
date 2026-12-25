# -*- coding: utf-8 -*-
"""Desk-local last read of a letter or card body (card 1125).

The office compares the stamp this desk last read (body_updated, or created
when the text was never edited). The file is per acting desk, so a later
command with --desk finds the same stamp. A missing key is never-read, which
refuses before the office is called. A stored created time is a real read.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

UNCHANGED = (
    "body:unchanged: replace did nothing: the new text is the same as the current text"
)


def stamp_text(value: Any) -> str:
    """Datetime text the office can compare. Empty when there is no stamp."""
    if value is None or value == "":
        return ""
    if hasattr(value, "isoformat"):
        try:
            text = value.isoformat(sep=" ")
        except TypeError:
            text = value.isoformat()
    else:
        text = str(value).strip()
    if not text or text.lower() == "none":
        return ""
    text = text.replace("T", " ", 1)
    if text.endswith("Z"):
        text = text[:-1]
    plus = text.find("+", 10)
    if plus > 0:
        text = text[:plus]
    # Card 1008: a printed stamp can carry a negative offset (-HH:MM) too.
    minus = text.find("-", 10)
    if minus > 0:
        text = text[:minus]
    return text.strip()


def read_hint(kind: str, item_id: int, roster: str = "") -> str:
    """The command that reads this item whole."""
    if kind == "mail":
        return f"mill mail-thread {int(item_id)} --full"
    who = str(roster or "").strip() or "ROSTER"
    return f"mill todo {who} {int(item_id)}"


def never_read(kind: str, item_id: int, desk: str = "", roster: str = "", *, file: bool = True) -> str:
    """The read-first refusal (card 1504): the desk and the stamp file it checked, and the next step.

    With no desk known it says so (no sitting connect) instead of naming a file that was never looked at.
    """
    noun = "letter" if kind == "mail" else "card"
    read = read_hint(kind, item_id, roster)
    if not str(desk or "").strip():
        return (
            f"replace-body: no connected desk, so no saved read of {noun} {int(item_id)} could be checked. "
            "Nothing was written. Next: run it in the shell that started mill connect DESK, "
            f"or pass --desk DESK, then read it ({read}) and run replace-body again"
        )
    path = _desk_file(desk) if file else None
    where = f" (checked {path})" if path is not None else ""
    note = " (ROSTER is the card's roster)" if kind == "todo" and not str(roster or "").strip() else ""
    return (
        f"replace-body: read it first: {read}{note}. "
        f"No read of {noun} {int(item_id)} is saved for desk {desk}{where}. Nothing was written"
    )


def acting_desk(body: dict[str, Any], *, wait: bool = True) -> str:
    """The desk whose read stamps this command uses (card 1504).

    A borrowed seat names it (sender_desk); a sitting connect found at parse time names it (owner).
    When the connect was still starting at parse time (`mill connect DESK & mill CMD`) both are empty,
    so ask the sitting connect now, the same way the call itself does, instead of saving under no desk.
    """
    desk = str(body.get("sender_desk") or body.get("owner") or "").strip()
    if desk or not wait:
        return desk
    try:
        from agent_coord.client.ws import wait_for_sitting_desk

        return str(wait_for_sitting_desk() or "").strip()
    except Exception:
        return ""


_NOUN = {"mail": "letter", "todo": "card"}


def refusal_line(code: str, kind: str, item_id: int, roster: str = "") -> str:
    """One line for a bare body:* refusal: the cause, that nothing was written, and the next step (card 1504)."""
    noun = _NOUN.get(kind, "letter or card")
    n = int(item_id) if item_id else 0
    read = read_hint(kind, n, roster) if kind in _NOUN and n else "mill todo ROSTER N"
    lines = {
        "body:rights": (
            f"body:rights: this office is at limited trust, so only the {noun}'s creator or an Admin desk "
            f"may replace its text. Nothing was written. Next: ask its creator or an Admin desk, "
            f"or have an Admin run mill trust high"
        ),
        "body:no_desk": (
            "body:no_desk: no desk is connected for this command. Nothing was written. "
            "Next: run it in the shell that started mill connect DESK, or pass --desk DESK"
        ),
        "body:no_such_item": (
            f"body:no_such_item: there is no {noun} {n} in this office. Nothing was written. "
            f"Next: check the id and the office ({read})"
        ),
        "body:deleted": (
            f"body:deleted: {noun} {n} was deleted. Nothing was written. Next: an Admin desk can restore it, "
            "then read it again and replace its text"
        ),
        "body:type": (
            "body:type: replace-body works on a letter or a card. Nothing was written. "
            "Next: mill replace-body mail ID TEXT or mill replace-body todo ID TEXT"
        ),
        "body:no_text": (
            "body:no_text: the new text is empty. Nothing was written. "
            "Next: pass the new text, or --body-file PATH with a non-empty file"
        ),
    }
    return lines.get(code, code)


_STALE_BY = re.compile(r"^body:stale by (\S+) at (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)$")


def stale_line(kind: str, item_id: int, roster: str = "", by: str = "", at: str = "", me: str = "") -> str:
    """The stale refusal (card 1288): who edited it, when (UTC), nothing written, the next step.

    With no editor or time it is the reread line alone; it never guesses a name.
    """
    read = read_hint(kind, item_id, roster)
    if not by or not at:
        return f"body:stale: read it again: {read}"
    who = "this desk (another session)" if me and by == me else by
    noun = "letter" if kind == "mail" else "card"
    return (
        f"body:stale: {noun} {int(item_id)} changed after your read: {who} edited it at {at} UTC. "
        f"Nothing was written. Next: read it again ({read}), put your edit on top of that text, "
        f"then run replace-body again. Their old text: mill replace-body {kind} {int(item_id)} --history"
    )


def map_refusal(
    msg: str | None, kind: str, item_id: int, roster: str = "", me: str = ""
) -> str | None:
    """Every bare body:* code becomes one line with its cause and next step; stale names the editor too.

    body:unchanged and body:order already carry their sentence and stay as the office wrote them.
    """
    if msg == "body:stale":
        return stale_line(kind, item_id, roster)
    hit = _STALE_BY.match(msg or "")
    if hit:
        return stale_line(kind, item_id, roster, hit.group(1), hit.group(2), me)
    if msg:
        line = refusal_line(msg, kind, item_id, roster)
        if line != msg:
            return line
    return msg


def _desk_file(desk: str) -> Path | None:
    who = str(desk or "").strip()
    if not who or len(who) > 64:
        return None
    ok = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._-"
    if any(ch not in ok for ch in who):
        return None
    from agent_coord.config import mill_home

    return mill_home() / "body-read" / f"{who}.json"


def _load(path: Path) -> dict[str, Any]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {}
    return raw if isinstance(raw, dict) else {}


def load_stamp(desk: str, kind: str, item_id: int) -> str:
    path = _desk_file(desk)
    if path is None or not path.is_file() or kind not in ("mail", "todo"):
        return ""
    bucket = _load(path).get(kind)
    if not isinstance(bucket, dict):
        return ""
    try:
        key = str(int(item_id))
    except (TypeError, ValueError):
        return ""
    return stamp_text(bucket.get(key))


def save_stamp(desk: str, kind: str, item_id: Any, stamp: Any) -> None:
    path = _desk_file(desk)
    text = stamp_text(stamp)
    if path is None or kind not in ("mail", "todo") or not text:
        return
    try:
        item = int(item_id)
    except (TypeError, ValueError):
        return
    if item < 1:
        return
    data = _load(path) if path.is_file() else {}
    bucket = data.get(kind)
    if not isinstance(bucket, dict):
        bucket = {}
        data[kind] = bucket
    bucket[str(item)] = text
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")


def stamp_from_row(row: Any) -> str:
    """The stamp a read just showed: the edit stamp, else the created time."""
    if not isinstance(row, dict):
        return ""
    for key in ("body_stamp", "body_updated"):
        text = stamp_text(row.get(key))
        if text:
            return text
    return stamp_text(row.get("created"))


def prepare_replace(body: dict[str, Any]) -> None:
    """Fill expected from the last read, or refuse before the office is called.

    --history does not need a stamp and does not send one.
    """
    from agent_coord.helpers.errors import CoordError

    if str(body.get("verb") or "") != "replace-body" or body.get("history"):
        return
    kind = str(body.get("type") or "")
    try:
        item_id = int(body.get("id") or 0)
    except (TypeError, ValueError):
        item_id = 0
    if kind not in ("mail", "todo") or item_id < 1:
        return
    desk = acting_desk(body)
    stamp = load_stamp(desk, kind, item_id)
    if not stamp:
        raise CoordError(never_read(kind, item_id, desk))
    body["expected"] = stamp


def remember(desk: str, args: Any, row: Any) -> None:
    """Store stamps from a full read or a replace that landed. A short preview does not count."""
    if not isinstance(row, dict) or row.get("ok") is not True:
        return
    cmd = str(getattr(args, "cmd", "") or "")
    result = row.get("result")
    if not str(desk or "").strip() and cmd in ("mail-thread", "todo", "replace-body"):
        # Card 1504: the connect was still starting when the command parsed its args, so the read had no
        # desk to save under and the later replace-body refused "read it first". The call has since found it.
        desk = acting_desk({})
    if not str(desk or "").strip():
        return
    if cmd == "mail-thread":
        chain = result.get("chain") if isinstance(result, dict) else None
        if not isinstance(chain, list):
            return
        for letter in chain:
            if not isinstance(letter, dict) or letter.get("body_trunc"):
                continue
            save_stamp(desk, "mail", letter.get("id"), stamp_from_row(letter))
        return
    if cmd == "todo" and str(getattr(args, "need", "") or "").strip():
        cards = result if isinstance(result, list) else None
        if isinstance(result, dict) and isinstance(result.get("cards"), list):
            cards = result["cards"]
        if not isinstance(cards, list):
            return
        for card in cards:
            if isinstance(card, dict):
                save_stamp(desk, "todo", card.get("id"), stamp_from_row(card))
        return
    if cmd == "replace-body" and not bool(getattr(args, "history", False)):
        if not isinstance(result, dict):
            return
        save_stamp(
            desk,
            str(result.get("type") or ""),
            result.get("id"),
            result.get("body_updated"),
        )
