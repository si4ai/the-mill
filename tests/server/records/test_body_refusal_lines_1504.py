"""Card 1504: the replace-body handler turns each office refusal into one line with its cause and next step.

The stored procedure keeps raising the bare body:* codes (its tests match them); the handler is what the
caller reads. Runs on the tip book at both trust levels.
"""
from __future__ import annotations

import json

import pytest

from agent_coord.helpers.errors import CoordError
from agent_coord.server.api.mill.rpc import _h_replace_body
from agent_coord.server.records import todo as rec_todo
from tests.server.records.conftest import book_trust, seed_names

pytestmark = pytest.mark.sql

ROSTER = "b1504"


class _Book:
    def __init__(self, cn):
        self._cn = cn


@pytest.fixture(scope="module", autouse=True)
def _desks(cn):
    seed_names(cn, (ROSTER, "roster"), ("r_ask", "desk"), ("r_peer", "desk"))


def _card(cn, need):
    return int(rec_todo.insert(cn, ROSTER, "r_ask", "open", json.dumps({"slug": need, "detail": "text"}))[0]["id"])


def _stamp(cn, tid):
    cur = cn.cursor(dictionary=True)
    try:
        cur.execute("SELECT IFNULL(body_updated, created) AS s FROM todo WHERE id = %s", (tid,))
        return cur.fetchall()[0]["s"].strftime("%Y-%m-%d %H:%M:%S.%f")
    finally:
        cur.close()
        cn.commit()


def _call(cn, tid, desk, expected, text="changed"):
    body = {"type": "todo", "id": tid, "body": text, "expected": expected}
    return _h_replace_body(_Book(cn), body, ROSTER, desk)


def test_rights_at_limited_trust_names_the_cause_and_who_may_edit(cn):
    tid = _card(cn, "limited-rights")
    with book_trust(cn, "limited"), pytest.raises(CoordError) as err:
        _call(cn, tid, "r_peer", _stamp(cn, tid))
    msg = str(err.value)
    assert msg.startswith("body:rights: ") and "limited trust" in msg and "creator or an Admin" in msg
    assert "\n" not in msg


def test_the_creator_is_allowed_at_limited_trust_and_a_peer_at_high(cn):
    tid = _card(cn, "creator-ok")
    with book_trust(cn, "limited"):
        assert _call(cn, tid, "r_ask", _stamp(cn, tid), "by creator")["op"] == "replaced"
    assert _call(cn, tid, "r_peer", _stamp(cn, tid), "by peer at high")["op"] == "replaced"


def test_missing_and_deleted_items_name_the_cause(cn):
    with pytest.raises(CoordError, match=r"^body:no_such_item: there is no card 987654321 .*Next: "):
        _call(cn, 987654321, "r_ask", "2026-01-01 00:00:00")
    tid = _card(cn, "deleted-one")
    rec_todo.retire(cn, tid, "r_ask")
    with pytest.raises(CoordError, match=r"^body:deleted: card \d+ was deleted.*Next: "):
        _call(cn, tid, "r_ask", _stamp(cn, tid))


def test_unknown_desk_is_no_desk_and_stale_says_reread(cn):
    tid = _card(cn, "no-desk-stale")
    with pytest.raises(CoordError, match=r"^body:no_desk: .*mill connect DESK"):
        _call(cn, tid, "nobody-here", _stamp(cn, tid))
    with pytest.raises(CoordError, match=r"^body:stale: .*read it again"):
        _call(cn, tid, "r_ask", "2001-01-01 00:00:00")
