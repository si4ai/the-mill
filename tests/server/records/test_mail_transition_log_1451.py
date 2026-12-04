"""Card 1451: the mail transition log matches mail_to.

A whole-letter mail-thread read stamps mail_to.opened, so it logs one
unread -> handled (thread_read). A mark of a letter the desk already read logs
handled -> handled (mark), not a second unread -> handled.
"""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.sql

from tests import sql_book

from agent_coord.server import mail_activity as ma
from agent_coord.server.api.mill import rpc
from tests.server.records.conftest import seed_names


class _Book:
    def __init__(self, cn):
        self._cn = cn


@pytest.fixture(scope="module")
def cn():
    try:
        c = sql_book.connect_shared(reset=True)
    except Exception as e:
        pytest.skip(f"mysql mill records: {e}")
    seed_names(c, ("unit", "roster"), ("asker", "desk"), ("other", "desk"))
    yield c
    c.close()


def _log(cn, mid: int, desk: str) -> list[tuple[str, str, str]]:
    did = ma.desk_id_for(cn, desk)
    cur = cn.cursor()
    try:
        cur.execute(
            "SELECT from_state, to_state, reason FROM transition"
            " WHERE activity_type = 'mail' AND activity_id = %s AND desk_id = %s"
            " AND reason IN ('mark', 'thread_read') ORDER BY id",
            (int(mid), int(did)),
        )
        return [(str(a), str(b), str(c)) for a, b, c in cur.fetchall()]
    finally:
        cur.close()


def _send(cn, body: str) -> int:
    got = rpc._h_send(_Book(cn), {"src": "asker", "dst": "other", "body": body}, "unit", "asker")
    return int(got["id"])


def test_thread_read_logs_one_unread_to_handled_and_a_later_mark_logs_handled_to_handled(cn) -> None:
    book = _Book(cn)
    mid = _send(cn, "read me whole")
    assert _log(cn, mid, "other") == []
    rpc._h_mail_thread(book, {"mail_id": mid}, "unit", "other")
    assert _log(cn, mid, "other") == [("unread", "handled", "thread_read")]
    # A second whole read stamps nothing new, so it logs nothing new.
    rpc._h_mail_thread(book, {"mail_id": mid}, "unit", "other")
    assert _log(cn, mid, "other") == [("unread", "handled", "thread_read")]
    rpc._h_mark(book, {"ids": [mid]}, "unit", "other")
    assert _log(cn, mid, "other") == [
        ("unread", "handled", "thread_read"),
        ("handled", "handled", "mark"),
    ]
    # The log is the sender's too: nothing was written for the desk that did not read.
    assert _log(cn, mid, "asker") == []


def test_mark_of_an_unread_letter_is_unread_to_handled_and_a_re_mark_is_handled_to_handled(cn) -> None:
    book = _Book(cn)
    mid = _send(cn, "mark me")
    rpc._h_mark(book, {"ids": [mid]}, "unit", "other")
    assert _log(cn, mid, "other") == [("unread", "handled", "mark")]
    rpc._h_mark(book, {"ids": [mid]}, "unit", "other")
    assert _log(cn, mid, "other") == [("unread", "handled", "mark"), ("handled", "handled", "mark")]


def test_one_mark_of_unread_and_read_letters_logs_each_from_its_own_state(cn) -> None:
    book = _Book(cn)
    a, b = _send(cn, "a"), _send(cn, "b")
    rpc._h_mail_thread(book, {"mail_id": a}, "unit", "other")
    rpc._h_mark(book, {"ids": [a, b]}, "unit", "other")
    assert _log(cn, a, "other")[-1] == ("handled", "handled", "mark")
    assert _log(cn, b, "other") == [("unread", "handled", "mark")]


def test_the_same_id_twice_in_one_mark_logs_the_second_as_a_re_mark(cn) -> None:
    mid = _send(cn, "twice")
    rpc._h_mark(_Book(cn), {"ids": [mid, mid]}, "unit", "other")
    assert _log(cn, mid, "other") == [("unread", "handled", "mark"), ("handled", "handled", "mark")]
