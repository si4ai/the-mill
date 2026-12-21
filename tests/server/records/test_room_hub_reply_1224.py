# -*- coding: utf-8 -*-
"""Card 1224: a named room is a hub. A member's plain reply goes to the opener only.

Before this change a plain reply in a room reached every room participant (reply-all):
the parent's sender was named and rang, every other member got a copy. Now a member's
reply with no --to-desk goes to the opener alone, and the opener steers each round
with --to-desk. Rings are counted as webhook POSTs of the real send and reply code.
"""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.sql

from agent_coord.helpers.errors import CoordError
from agent_coord.server.records import body as rec_body
from tests.server.records.test_room_turn_1224 import (  # noqa: F401  (rings fixture)
    DESKS,
    _Book,
    _reply,
    _rows,
    _send,
    _stamp,
    rings,
)

ROOT = "state: open\ndone when: agreed\nnow: auditor"


def _open(cn, name, to, copies=()):
    extra = {"copy_desks": list(copies)} if copies else {}
    return int(_send(cn, "opener", list(to), ROOT, name=name, **extra)["id"])


def test_member_plain_reply_reaches_and_wakes_only_the_opener(cn, rings) -> None:
    rid = _open(cn, "hub-a", ["auditor"], ["builder", "gardener", "validator"])
    rings.clear()
    r = _reply(cn, rid, "auditor", "my view")
    assert set(_rows(cn, r["id"])) == {"opener"}
    assert _rows(cn, r["id"])["opener"][0] == 1
    assert rings == [("opener", "addressed")]


def test_member_plain_reply_to_another_members_letter_goes_to_the_opener(cn, rings) -> None:
    rid = _open(cn, "hub-b", ["auditor", "builder"], ["gardener"])
    a = _reply(cn, rid, "auditor", "view a", to=["opener"])
    rings.clear()
    r = _reply(cn, int(a["id"]), "builder", "building on that")
    assert set(_rows(cn, r["id"])) == {"opener"}
    assert rings == [("opener", "addressed")]


def test_copied_member_plain_reply_goes_to_the_opener(cn, rings) -> None:
    rid = _open(cn, "hub-c", ["auditor"], ["builder", "gardener"])
    rings.clear()
    r = _reply(cn, rid, "builder", "one thing")
    assert set(_rows(cn, r["id"])) == {"opener"}
    assert rings == [("opener", "addressed")]


def test_opener_steering_wakes_only_the_named(cn, rings) -> None:
    rid = _open(cn, "hub-d", ["auditor"], ["builder", "gardener", "validator"])
    _reply(cn, rid, "auditor", "my view")
    rings.clear()
    t = _reply(cn, rid, "opener", "turn: builder. body v2; answer item 2", to=["builder"], turn="30m")
    assert set(_rows(cn, t["id"])) == {"builder"}
    assert rings == [("builder", "addressed")]
    rings.clear()
    r = _reply(cn, int(t["id"]), "builder", "done item 2")
    assert set(_rows(cn, r["id"])) == {"opener"}
    assert rings == [("opener", "addressed")]


def test_opener_plain_reply_rings_no_member(cn, rings) -> None:
    rid = _open(cn, "hub-e", ["auditor"], ["builder", "gardener"])
    rings.clear()
    _reply(cn, rid, "opener", "note to the room")
    assert rings == []


def test_room_without_done_when_keeps_reply_all(cn, rings) -> None:
    rid = int(_send(cn, "opener", ["auditor", "builder"], "chat room", name="hub-plain")["id"])
    r = _reply(cn, rid, "auditor", "hi")
    assert set(_rows(cn, r["id"])) == {"opener", "builder"}


def test_feedback_room_is_one_round_to_everyone_named(cn, rings) -> None:
    rid = _open(cn, "hub-vote", ["auditor", "builder", "gardener", "validator"])
    assert sorted(rings) == sorted((d, "addressed") for d in ("auditor", "builder", "gardener", "validator"))
    rings.clear()
    for d in ("auditor", "builder", "gardener"):
        _reply(cn, rid, d, f"{d}: yes")
    _reply(cn, rid, "validator", "pass")
    assert rings == [("opener", "addressed")] * 4
    rec_body.replace(cn, "mail", rid, "opener", "state: done\ndone when: agreed\nvote: 3 yes, 1 pass", _stamp(cn, rid))
    rings.clear()
    with pytest.raises(CoordError, match="room hub-vote is done"):
        _reply(cn, rid, "auditor", "late")
    assert rings == []


def test_done_room_refuses_plain_replies_and_rings_no_one(cn, rings) -> None:
    rid = _open(cn, "hub-done", ["auditor"], ["builder"])
    rec_body.replace(cn, "mail", rid, "opener", "state: done\ndone when: agreed", _stamp(cn, rid))
    rings.clear()
    for who in ("auditor", "opener", "builder"):
        with pytest.raises(CoordError, match="room hub-done is done"):
            _reply(cn, rid, who, "late")
    with pytest.raises(CoordError, match="room hub-done is done"):
        _reply(cn, rid, "opener", "late", to=["auditor"])
    assert rings == []


def test_hidden_thread_keeps_reply_all(cn, rings) -> None:
    first = _send(cn, "opener", ["auditor", "builder"], "plain mail, no room")
    rings.clear()
    r = _reply(cn, int(first["id"]), "auditor", "reply")
    assert set(_rows(cn, r["id"])) == {"opener", "builder"}
