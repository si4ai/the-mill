"""Card 1332: a claim on a card this desk already holds writes no open->claimed row."""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.sql

from agent_coord.server.api.mill import rpc
from agent_coord.server.records import todo as rec_todo
from tests.server.records.conftest import seed_names


class _Book:
    def __init__(self, cn):
        self._cn = cn


@pytest.fixture
def book(cn):
    seed_names(cn, ("unit", "roster"), ("a", "desk"), ("b", "desk"), ("c", "desk"))
    return _Book(cn)


def _rows(cn, tid):
    cur = cn.cursor()
    try:
        cur.execute(
            "SELECT from_state, to_state, reason FROM transition"
            " WHERE activity_type='todo' AND activity_id=%s ORDER BY id",
            (tid,),
        )
        return list(cur.fetchall())
    finally:
        cur.close()


def test_self_reclaim_writes_no_second_claim_row(cn, book) -> None:
    rpc._h_open(book, {"need": "c1332"}, "unit", "a")
    rpc._h_claim(book, {"need": "c1332"}, "unit", "b")
    again = rpc._h_claim(book, {"need": "c1332", "eta": "2h"}, "unit", "b")
    assert again["status"] == "claimed"
    tid = rec_todo.find(cn, "unit", "c1332")["id"]
    claims = [r for r in _rows(cn, tid) if r[2] == "claim"]
    assert claims == [("open", "claimed", "claim")]


def test_claim_after_unclaim_writes_a_new_claim_row(cn, book) -> None:
    rpc._h_open(book, {"need": "c1332b"}, "unit", "a")
    rpc._h_claim(book, {"need": "c1332b"}, "unit", "b")
    rpc._h_yield(book, {"need": "c1332b"}, "unit", "b")
    rpc._h_claim(book, {"need": "c1332b"}, "unit", "b")
    tid = rec_todo.find(cn, "unit", "c1332b")["id"]
    claims = [r for r in _rows(cn, tid) if r[2] == "claim"]
    assert len(claims) == 2
