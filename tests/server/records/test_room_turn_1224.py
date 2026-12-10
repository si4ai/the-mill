# -*- coding: utf-8 -*-
"""Card 1224 / 1464: the room is a hub the opener steers (copy at open, turn lease, done room)."""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.sql

from agent_coord.helpers.errors import CoordError
from agent_coord.server import push, room_turn, wake
from agent_coord.server.api.mill import rpc
from agent_coord.server.records import body as rec_body
from agent_coord.server.records import mail as rec_mail
from tests.server.records.conftest import seed_names

DESKS = ("opener", "auditor", "builder", "gardener", "validator")


class _Book:
    def __init__(self, cn):
        self._cn = cn


@pytest.fixture
def rings(cn, monkeypatch):
    """Every desk is a webhook desk; each POST (ring) is recorded as (desk, reason)."""
    seed_names(cn, ("unit", "roster"), *[(d, "desk") for d in DESKS])
    posts: list[tuple[str, str]] = []
    monkeypatch.setattr(push, "_webhook_delivery", lambda cn_, desk: True)
    monkeypatch.setattr(
        wake, "post_desk", lambda cn_, desk, frame, **k: posts.append((desk, str(k.get("reason")))) or "sent"
    )
    return posts


def _send(cn, src, to, body, **extra):
    return rpc._h_send(
        _Book(cn), {"project": "unit", "src": src, "mail_tos": list(to), "body": body, **extra}, "unit", src
    )


def _reply(cn, mid, src, body, to=None, **extra):
    b = {"project": "unit", "mail_id": mid, "body": body, **extra}
    if to:
        b["mail_tos"] = list(to)
    return rpc._h_reply(_Book(cn), b, "unit", src)


def _stamp(cn, mid):
    cur = cn.cursor()
    cur.execute("SELECT IFNULL(body_updated, created) FROM mail WHERE id=%s", (int(mid),))
    st = cur.fetchone()[0]
    cur.close()
    return st


def _rows(cn, mid):
    cur = cn.cursor()
    cur.execute(
        "SELECT n.name, t.asked, t.turn_until IS NOT NULL, t.turn_end FROM mail_to t"
        " JOIN name n ON n.id = t.desk_id WHERE t.type='mail' AND t.id=%s ORDER BY n.name",
        (int(mid),),
    )
    out = {r[0]: (int(r[1]), bool(r[2]), r[3]) for r in cur.fetchall()}
    cur.close()
    return out


def test_copy_desk_at_open_is_a_member_with_no_ring(cn, rings) -> None:
    rec = _send(cn, "opener", ["auditor"], "topic", name="r-copy", copy_desks=["builder", "gardener"])
    assert _rows(cn, rec["id"]) == {"auditor": (1, False, None), "builder": (0, False, None), "gardener": (0, False, None)}
    assert rings == [("auditor", "addressed")]
    assert "copied (no ring): builder, gardener" in rec["note"]


def test_a_named_desk_stays_named_and_a_copy_needs_a_room(cn, rings) -> None:
    rec = _send(cn, "opener", ["auditor"], "t", name="r-named", copy_desks=["auditor", "builder"])
    assert _rows(cn, rec["id"])["auditor"][0] == 1
    with pytest.raises(CoordError, match="needs a room|is for a room letter"):
        _send(cn, "opener", ["auditor"], "plain", copy_desks=["builder"])
    with pytest.raises(CoordError, match="not a live desk"):
        _send(cn, "opener", ["auditor"], "t", name="r-bad", copy_desks=["nobody"])


def test_unread_copy_is_never_a_reason_to_ring_again(cn, rings) -> None:
    rec = _send(cn, "opener", ["auditor"], "topic", name="r-unread", copy_desks=["builder"])
    mid = int(rec["id"])
    def mine(desk):
        return [f["id"] for f in push.unread_mail_frames(cn, desk) if int(f["id"]) == mid]  # the db is shared

    assert mine("auditor") == [mid]
    assert mine("builder") == []
    # a receipt copy still rings
    cur = cn.cursor()
    cur.execute("UPDATE mail_to SET receipt=1 WHERE id=%s AND desk_id=(SELECT id FROM name WHERE name='builder')", (mid,))
    cur.close()
    assert mine("builder") == [mid]


def test_done_room_refuses_letters_and_reopens_by_body(cn, rings) -> None:
    root = _send(cn, "opener", ["auditor"], "state: open\ndone when: agreed", name="r-done")
    rid = int(root["id"])
    _reply(cn, rid, "auditor", "my view", to=["opener"])
    stamp = _stamp(cn, rid)
    rec_body.replace(cn, "mail", rid, "opener", "state: done\ndone when: agreed", stamp)
    with pytest.raises(CoordError, match="room r-done is done"):
        _reply(cn, rid, "auditor", "late", to=["opener"])
    stamp = _stamp(cn, rid)
    rec_body.replace(cn, "mail", rid, "opener", "state: open\ndone when: agreed", stamp)
    assert _reply(cn, rid, "auditor", "again", to=["opener"])["id"]


def test_turn_lease_default_cap_and_who_may_give_it(cn, rings) -> None:
    root = _send(cn, "opener", ["auditor", "builder"], "state: open\ndone when: agreed", name="r-turn")
    rid = int(root["id"])
    assert _rows(cn, rid) == {"auditor": (1, True, None), "builder": (1, True, None)}
    live = room_turn.live(cn, rid)
    assert {t["desk"] for t in live} == {"auditor", "builder"}
    assert all(1700 <= t["left_s"] <= 1800 for t in live)
    # a named desk that answers ends its own lease
    _reply(cn, rid, "auditor", "done from me", to=["opener"])
    assert _rows(cn, rid)["auditor"][2] == "answered" and _rows(cn, rid)["builder"][2] is None
    # --turn: set per turn, capped at 4h with a note; only the opener gives turns
    turn = _reply(cn, rid, "opener", "builder next", to=["builder"], turn="9h")
    assert "turn: capped at 4h" in turn["note"]
    left = {t["desk"]: t["left_s"] for t in room_turn.live(cn, rid)}
    assert 4 * 3600 - 60 <= left["builder"] <= 4 * 3600
    with pytest.raises(CoordError, match="only the opener"):
        _reply(cn, rid, "auditor", "me too", to=["opener"], turn="10m")
    with pytest.raises(CoordError, match="not a duration"):
        _reply(cn, rid, "opener", "x", to=["builder"], turn="soon")
    with pytest.raises(CoordError, match="named room"):
        _send(cn, "opener", ["auditor"], "plain", turn="10m")


def test_a_new_turn_to_the_same_desk_supersedes_the_old_one(cn, rings) -> None:
    root = _send(cn, "opener", ["auditor"], "t", name="r-super", turn="10m")
    rid = int(root["id"])
    nxt = _reply(cn, rid, "opener", "again", to=["auditor"], turn="20m")
    assert _rows(cn, rid)["auditor"][2] == "superseded"
    assert _rows(cn, nxt["id"])["auditor"] == (1, True, None)
    assert len(room_turn.live(cn, rid)) == 1


def _lapse(cn, mid, desk):
    cur = cn.cursor()
    cur.execute(
        "UPDATE mail_to SET turn_until = MILL_NOW() - INTERVAL 5 SECOND WHERE type='mail' AND id=%s"
        " AND desk_id=(SELECT id FROM name WHERE name=%s)",
        (int(mid), desk),
    )
    cur.close()


def test_expiry_rings_the_opener_once_and_never_the_desk_again(cn, rings, monkeypatch) -> None:
    root = _send(cn, "opener", ["auditor"], "t", name="r-exp", copy_desks=["builder"], turn="10m")
    rid = int(root["id"])
    rings.clear()
    sent: list[tuple] = []
    monkeypatch.setattr(push, "emit", lambda cn_, desk, kind, payload, **k: sent.append((desk, kind, payload["hint"])))
    assert room_turn.sweep(cn) == []  # not lapsed yet
    _lapse(cn, rid, "auditor")
    ended = room_turn.sweep(cn)
    assert [(e["desk"], e["rang"]) for e in ended] == [("auditor", True)]
    assert sent == [("opener", "hint", "turn expired: auditor")]
    assert _rows(cn, rid)["auditor"] == (0, True, "expired")  # a copy now: no ring, no waiting on it
    assert room_turn.sweep(cn) == [] and len(sent) == 1  # once
    assert _rows(cn, rid)["builder"] == (0, False, None)  # a copy never held a lease
    assert [f for f in push.unread_mail_frames(cn, "auditor") if int(f["id"]) == rid] == []  # the db is shared


def test_a_lapsed_turn_in_a_done_room_ends_with_no_ring(cn, rings, monkeypatch) -> None:
    root = _send(cn, "opener", ["auditor"], "state: done\ndone when: x", name="r-closed", turn="10m")
    rid = int(root["id"])
    sent: list = []
    monkeypatch.setattr(push, "emit", lambda *a, **k: sent.append(a))
    _lapse(cn, rid, "auditor")
    assert [e["desk"] for e in room_turn.sweep(cn)] == ["auditor"]
    assert sent == [] and _rows(cn, rid)["auditor"][2] == "closed"


def test_mail_thread_prints_turn_version_and_named_vs_copied(cn, rings) -> None:
    root = _send(cn, "opener", ["auditor"], "state: open\ndone when: ok", name="r-read", copy_desks=["builder"])
    rid = int(root["id"])
    rep = _reply(cn, rid, "builder", "a copy speaks", to=["opener"])  # a copy answering ends no lease
    stamp = _stamp(cn, rid)
    rec_body.replace(cn, "mail", rid, "opener", "state: open\ndone when: ok\nsummary v2", stamp)
    got = rpc._h_mail_thread(_Book(cn), {"scope": "room", "mail_id": rid, "full": True}, "unit", "opener")
    room = got["room"]
    assert room["state"] == "open" and room["opener"] == "opener" and room["body_version"] == 2
    assert room["turn"] and room["turn"][0]["desk"] == "auditor"  # the planned room's default lease
    assert room["line"].startswith("turn: auditor until ") and room["line"].endswith("(body v2)")
    by_id = {int(m["id"]): m for m in got["chain"]}
    assert by_id[rid]["copied"] == ["builder"] and "copied" not in by_id[int(rep["id"])]
    assert by_id[int(rep["id"])]["answers"] == "v1 (now v2)"


def test_parse_duration() -> None:
    assert room_turn.parse_duration("30m") == (1800, False)
    assert room_turn.parse_duration("1h30m") == (5400, False)
    assert room_turn.parse_duration("90s") == (90, False)
    assert room_turn.parse_duration("4h") == (14400, False)
    assert room_turn.parse_duration("4h1s") == (14400, True)
    for bad in ("", "0m", "m", "30", "1d", "-5m"):
        with pytest.raises(room_turn.TurnError):
            room_turn.parse_duration(bad)


# Card 1464 D (with 1448 Part A: one socket runs a desk's calls at the same time, so two children of one
# desk can reply while the opener replaces the room body). The replace lands between the reply's read of
# the room body and its write: the reply must stay tied to the text it read.
def test_a_reply_racing_replace_body_stays_tied_to_the_text_it_read(cn, rings, monkeypatch) -> None:
    root = _send(cn, "opener", ["auditor"], "state: open\ndone when: ok\nv1 text", name="r-race")
    rid = int(root["id"])
    real_insert = rec_mail.insert
    fired = []

    def insert_after_a_replace(*a, **k):
        if not fired:
            fired.append(1)
            rec_body.replace(cn, "mail", rid, "opener", "state: open\ndone when: ok\nv2 text", _stamp(cn, rid))
        return real_insert(*a, **k)

    monkeypatch.setattr(rec_mail, "insert", insert_after_a_replace)
    rep = _reply(cn, rid, "auditor", "answer to what I read", to=["opener"])
    stamp = rec_mail.read_stamps(cn, [int(rep["id"])])[int(rep["id"])]
    assert "v1 text" in rec_mail.text_at_stamp(cn, rid, stamp)  # still resolves to the text it answered
    got = rpc._h_mail_thread(_Book(cn), {"scope": "room", "mail_id": rid}, "unit", "opener")
    by_id = {int(m["id"]): m for m in got["chain"]}
    assert by_id[int(rep["id"])]["answers"] == "v1 (now v2)"


def test_two_children_of_one_desk_reach_the_opener_once_each(cn, rings) -> None:
    root = _send(cn, "opener", ["auditor", "builder"], "state: open\ndone when: ok", name="r-kids", copy_desks=["gardener"])
    rid = int(root["id"])
    rings.clear()
    first = _reply(cn, rid, "builder", "child one", to=["opener"])
    second = _reply(cn, rid, "builder", "child two", to=["opener"])
    for letter in (first, second):
        assert _rows(cn, letter["id"]) == {"opener": (1, False, None)}  # one row per desk per letter
    assert rings == [("opener", "addressed"), ("opener", "addressed")]  # one ring per letter, none for the copy
