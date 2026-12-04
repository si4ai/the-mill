# -*- coding: utf-8 -*-
"""Card 1464 A: replay the card 1223 room (task-wrapper room, letters 6360 to 6372).

The letters below are the 12 real ones: sender, every recipient and body length (the text
itself is not kept). BEFORE replays them as sent: every recipient named, so every delivery
is a ring (an upper bound: the design doc derives 23 named and 14 copies by hand for the
reply-all rule). AFTER replays the same decisions as a planned room: the opener posts the
room with the later desks copied, names one desk per round, folds each answer into the room
body, and marks it done. Rings are counted as webhook POSTs of the real send and reply code.
"""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.sql

from agent_coord.helpers.errors import CoordError
from agent_coord.server import push, room_turn, wake
from agent_coord.server.api.mill import rpc
from agent_coord.server.records import body as rec_body
from tests.server.records.conftest import seed_names

DESKS = ("grok-tui", "auditor", "builder", "gardener", "validator", "wall-ui")
FIVE = ("auditor", "builder", "gardener", "validator", "wall-ui")

# (letter id, sender, recipients, body chars), in the order they were written.
REAL = (
    (6360, "grok-tui", FIVE, 3850),
    (6361, "auditor", ("builder", "grok-tui"), 3258),
    (6362, "builder", ("auditor", "gardener", "grok-tui", "validator", "wall-ui"), 1178),
    (6363, "auditor", ("builder", "grok-tui"), 947),
    (6364, "auditor", ("builder", "gardener"), 1085),
    (6366, "gardener", ("auditor", "builder"), 692),
    (6370, "builder", ("auditor", "gardener", "grok-tui", "validator", "wall-ui"), 383),
    (6365, "builder", ("auditor", "gardener", "grok-tui", "validator", "wall-ui"), 808),
    (6367, "auditor", ("builder", "grok-tui"), 717),
    (6369, "auditor", ("builder",), 437),
    (6371, "builder", ("auditor", "gardener", "grok-tui", "validator", "wall-ui"), 390),
    (6372, "gardener", ("builder",), 540),
)

# Ceilings the card asks for. A change that goes above them fails this test.
AFTER_LETTERS, AFTER_DELIVERIES, AFTER_NAMED, AFTER_COPIES, AFTER_WAKES = 6, 10, 6, 4, 6


class _Book:
    def __init__(self, cn):
        self._cn = cn


@pytest.fixture
def office(cn, monkeypatch):
    seed_names(cn, ("unit", "roster"), *[(d, "desk") for d in DESKS])
    posts: list[str] = []
    monkeypatch.setattr(push, "_webhook_delivery", lambda cn_, desk: True)
    monkeypatch.setattr(wake, "post_desk", lambda cn_, desk, frame, **k: posts.append(desk) or "sent")
    return cn, posts


def _measure(cn, ids) -> dict:
    marks = ",".join(["%s"] * len(ids))
    cur = cn.cursor()
    cur.execute(
        "SELECT COUNT(*), SUM(t.asked = 1), SUM(t.asked = 0), SUM(CHAR_LENGTH(m.body))"
        " FROM mail_to t JOIN mail m ON m.type = t.type AND m.id = t.id"
        " WHERE t.type = 'mail' AND t.id IN (" + marks + ")",
        tuple(ids),
    )
    n, named, copies, chars = cur.fetchone()
    cur.close()
    return {"letters": len(ids), "deliveries": int(n), "named": int(named), "copies": int(copies or 0), "chars": int(chars)}


def _replay_before(cn) -> list[int]:
    book = _Book(cn)
    ids: list[int] = []
    root = None
    for _lid, sender, to, size in REAL:
        text = "x" * size
        if root is None:
            rec = rpc._h_send(
                book, {"project": "unit", "src": sender, "mail_tos": list(to), "body": text, "name": "tw-1223-before"},
                "unit", sender,
            )
            root = int(rec["id"])
        else:
            rec = rpc._h_reply(book, {"project": "unit", "mail_id": root, "mail_tos": list(to), "body": text}, "unit", sender)
        ids.append(int(rec["id"]))
    return ids


def _stamp(cn, mid):
    cur = cn.cursor()
    cur.execute("SELECT IFNULL(body_updated, created) FROM mail WHERE id=%s", (int(mid),))
    st = cur.fetchone()[0]
    cur.close()
    return st


def _replay_after(cn, name: str = "tw-1223-after") -> tuple[list[int], int]:
    """The same decisions as a planned room. Returns (letter ids, final room body version)."""
    book = _Book(cn)
    head = "room: tw-1223  opener: grok-tui  kind: problem-solve  state: open  now: auditor\n"
    head += "done when: notes 1-7 reviewed; part D wording agreed; E and F can start\n"
    ids: list[int] = []

    def pad(n: int, text: str = "") -> str:
        return (text + "x" * n)[:n]

    root = rpc._h_send(
        book,
        {"project": "unit", "src": "grok-tui", "mail_tos": ["auditor"], "name": name,
         "copy_desks": ["builder", "gardener", "validator", "wall-ui"], "body": pad(3850, head)},
        "unit", "grok-tui",
    )
    rid = int(root["id"])
    ids.append(rid)
    rooms = [head + "summary v2: review in", head + "summary v3: answers in", head.replace("state: open", "state: done") + "summary v4"]

    def turn_reply(to: str, size: int, new_body: str):
        # the named desk answers the opener; the opener folds it in; then steers on
        r = rpc._h_reply(book, {"project": "unit", "mail_id": rid, "mail_tos": ["grok-tui"], "body": "x" * size}, "unit", to)
        ids.append(int(r["id"]))
        rec_body.replace(cn, "mail", rid, "grok-tui", new_body, _stamp(cn, rid))

    turn_reply("auditor", 3258, rooms[0])
    for desk, size, nb in (("builder", 1178, rooms[1]), ("gardener", 692, rooms[2])):
        t = rpc._h_reply(
            book, {"project": "unit", "mail_id": rid, "mail_tos": [desk], "turn": "30m",
                   "body": f"turn: {desk}. room body is the live plan; answer the open items."},
            "unit", "grok-tui",
        )
        ids.append(int(t["id"]))
        turn_reply(desk, size, nb)
    return ids, room_turn.body_version(cn, rid)


def test_the_1223_room_before_and_after(office, capsys) -> None:
    cn, posts = office
    before_ids = _replay_before(cn)
    before = _measure(cn, before_ids)
    rings_before = len(posts)
    assert (before["letters"], before["deliveries"], before["named"]) == (12, 37, 37)
    assert rings_before == 37
    assert before["chars"] == 47420  # the doc counts 47,430 bytes: two non-ASCII characters in the real bodies

    posts.clear()
    after_ids, version = _replay_after(cn)
    after = _measure(cn, after_ids)
    wakes = {d: posts.count(d) for d in sorted(set(posts))}
    print(f"\nREPLAY 1223 before: {before} rings={rings_before}")
    print(f"REPLAY 1223 after : {after} wakes={len(posts)} per desk={wakes} body versions={version}")
    # the card's target: 6 letters, 10 deliveries (6 named plus 4 copies), 6 wakes
    assert after["letters"] <= AFTER_LETTERS
    assert after["deliveries"] <= AFTER_DELIVERIES
    assert (after["named"], after["copies"]) == (AFTER_NAMED, AFTER_COPIES)
    assert len(posts) <= AFTER_WAKES
    assert wakes == {"auditor": 1, "builder": 1, "gardener": 1, "grok-tui": 3}  # validator and wall-ui never rung
    assert after["chars"] < before["chars"] // 1.5
    assert version == 4


def test_the_done_room_refuses_a_late_letter(office) -> None:
    cn, _posts = office
    ids, _v = _replay_after(cn, "tw-1223-late")
    with pytest.raises(CoordError, match="is done"):
        rpc._h_reply(_Book(cn), {"project": "unit", "mail_id": ids[0], "mail_tos": ["grok-tui"], "body": "late"}, "unit", "validator")
