"""Card 999: a room read never builds a reply over the socket frame limit.

A whole big room used to go out in one frame; the client's websocket closed on
anything over 1 MiB and the read ended 'ws rpc: sitting socket closed'. The
office now cuts a --room page itself (short rows) and refuses any other reply
over the byte limit, naming its size and the next command.
"""
from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest

from agent_coord.helpers.errors import CoordError
from agent_coord.server.api.mill import rpc

ROOM = 300
BODY = "a long build letter line.\n" * 300  # about 7.5 kB, so the room is over 2 MB


class _Room:
    def __init__(self, cn, mid):
        self.mail_id = int(mid)
        self.nodes = [{"id": 100 + i, "lft": 2 * i + 1, "rgt": 2 * i + 2} for i in range(ROOM)]
        self.tree_id = 7


def _patch(monkeypatch, cursor: list):
    monkeypatch.setattr("agent_coord.server.records.mail.get", lambda cn, mid: [{"id": int(mid)}])
    monkeypatch.setattr("agent_coord.server.records.mail.RoomRead", _Room)
    monkeypatch.setattr("agent_coord.server.records.name.get", lambda cn, name, kind="": 3)
    monkeypatch.setattr("agent_coord.server.records.mail.read_cursor", lambda cn, did, tid: 0)
    monkeypatch.setattr(
        "agent_coord.server.records.mail.advance_read_cursor",
        lambda cn, did, tid, tip: cursor.append(tip),
    )
    monkeypatch.setattr("agent_coord.server.records.opened.insert", lambda cn, mid, desk: [])
    monkeypatch.setattr(rpc, "_mark_shown", lambda c, ids, desk: [])
    monkeypatch.setattr(rpc, "_branch_since", lambda pick, mid, last: pick)

    def chain(cn, mid, ids=None, room=None):
        rows = [
            {"id": i, "body": BODY, "sender": {"deskId": "builder"},
             "mail_tos": [{"deskId": "auditor", "receipt": 0}]}
            for i in ids
        ]
        return {"id": mid, "chain": rows, "tree": "build-room", "root_id": 100}

    monkeypatch.setattr("agent_coord.server.records.mail.public_mail_chain", chain)


def _read(body):
    return rpc._h_mail_thread(MagicMock(), dict(body, mail_id=100), "the-mill", "builder")


def test_whole_room_is_over_the_limit_so_the_bug_needs_a_paged_read(monkeypatch):
    _patch(monkeypatch, [])
    # the pre-fix read of this room: every letter, every field, one reply
    whole = {"chain": [{"id": i, "body": BODY, "mail_tos": [1]} for i in range(ROOM)]}
    assert len(json.dumps(whole).encode()) > rpc.MAIL_THREAD_REPLY_BYTES


def test_room_page_one_is_the_newest_letters_and_fits(monkeypatch):
    _patch(monkeypatch, [])
    out = _read({"scope": "room", "room_page": 1})
    ids = [r["id"] for r in out["chain"]]
    assert ids == list(range(100 + ROOM - 50, 100 + ROOM))  # newest 50, oldest first
    assert out["room_page"] == {"n": 1, "of": 6, "size": 50, "letters": ROOM}
    assert out["room_letters"] == ROOM
    assert all(len(r["body"]) <= 256 and r["body_trunc"] for r in out["chain"])
    assert all("mail_tos" not in r for r in out["chain"])
    assert len(json.dumps(out).encode()) < rpc.MAIL_THREAD_REPLY_BYTES


def test_room_page_two_is_the_50_letters_before_page_one(monkeypatch):
    _patch(monkeypatch, [])
    out = _read({"scope": "room", "room_page": 2})
    ids = [r["id"] for r in out["chain"]]
    assert ids == list(range(100 + ROOM - 100, 100 + ROOM - 50))
    assert out["room_page"]["n"] == 2


def test_last_page_may_be_short_and_every_letter_is_reachable(monkeypatch):
    _patch(monkeypatch, [])
    seen: list[int] = []
    for n in range(1, 7):
        seen += [r["id"] for r in _read({"scope": "room", "room_page": n})["chain"]]
    assert sorted(seen) == [100 + i for i in range(ROOM)]


def test_page_past_the_end_is_refused(monkeypatch):
    _patch(monkeypatch, [])
    with pytest.raises(CoordError, match=r"--page 7: 300 letter\(s\) make 6 page\(s\)"):
        _read({"scope": "room", "room_page": 7})


def test_whole_room_over_the_limit_is_refused_with_size_and_next_command(monkeypatch):
    _patch(monkeypatch, [])
    with pytest.raises(CoordError) as err:
        _read({"scope": "room"})
    text = str(err.value)
    assert "bytes (300 of 300 letters)" in text
    assert str(rpc.MAIL_THREAD_REPLY_BYTES) in text
    assert "--room --page 1" in text


def test_refused_full_read_does_not_move_the_read_cursor(monkeypatch):
    cursor: list[int] = []
    _patch(monkeypatch, cursor)
    # a branch read of a 300-letter chain: every letter is on the branch
    monkeypatch.setattr(rpc, "_mail_thread_pick", lambda nodes, mid, scope: [n["id"] for n in nodes])
    with pytest.raises(CoordError, match="over the"):
        _read({"scope": "full"})
    assert cursor == []


def test_a_small_read_still_moves_the_cursor(monkeypatch):
    cursor: list[int] = []
    _patch(monkeypatch, cursor)
    monkeypatch.setattr(rpc, "_mail_thread_pick", lambda nodes, mid, scope: [100])
    out = _read({"scope": "full"})
    assert [r["id"] for r in out["chain"]] == [100]
    assert cursor == [100]


def test_bad_room_page_is_refused(monkeypatch):
    _patch(monkeypatch, [])
    with pytest.raises(CoordError, match="room_page must be a page number"):
        _read({"scope": "room", "room_page": "x"})
