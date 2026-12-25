"""Card 1479: two desks deleting letters addressed to each other do not deadlock.

mill_mail_delete locks every seat it touches (the deleting desk and each desk of a
wake of the letter) exclusive, in ascending desk id, before the letter and the wakes.
Before, it locked only its own seat, then a wake, and the wake's transition write read
that wake's desk seat: two desks deleting letters to each other each held their own
seat and waited on the other's (MySQL 1213).

The race calls the procedure directly on two sessions, with no retry, as the card 1113
lock-order races do. Only 1213 or 1205 fails it.
"""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.sql

from agent_coord.server.records import mail as rec_mail
from tests import sql_book
from tests.server.records.conftest import seed_names
from tests.server.records.test_lock_order_wake_mail_1113 import _call, _race, _wakes


@pytest.fixture(scope="module")
def cn():
    try:
        c = sql_book.connect_shared(reset=True)
    except Exception as e:
        pytest.skip(f"mysql mill records: {e}")
    seed_names(c, ("unit", "roster"), ("a", "desk"), ("b", "desk"), ("c", "desk"))
    cur = c.cursor()
    cur.execute("UPDATE seat SET token_hash = REPEAT('0', 64)"
                " WHERE desk_id IN (SELECT id FROM name WHERE type = 'desk' AND name IN ('a', 'b', 'c'))")
    cur.close()
    c.commit()
    yield c
    c.close()


ROUNDS = 8


def test_cross_mail_deletes_do_not_deadlock(cn) -> None:
    errs: list[BaseException] = []
    for r in range(ROUNDS):
        to_b = [int(rec_mail.insert(cn, "unit", "a", "b", f"cross a {r}.{k}")[0]["id"]) for k in range(6)]
        to_a = [int(rec_mail.insert(cn, "unit", "b", "a", f"cross b {r}.{k}")[0]["id"]) for k in range(6)]
        cn.commit()
        _wakes(cn, "b", "mail", to_b)
        _wakes(cn, "a", "mail", to_a)

        def dele_a(c, ids=to_b) -> None:
            for m in ids:
                _call(c, "mill_mail_delete", [m, "a"])

        def dele_b(c, ids=to_a) -> None:
            for m in ids:
                _call(c, "mill_mail_delete", [m, "b"])

        errs += _race([dele_a, dele_b])
    assert not errs, errs


def test_sender_delete_still_removes_the_letter_and_takes_its_wakes(cn) -> None:
    mid = int(rec_mail.insert(cn, "unit", "a", "b", "plain delete 1479")[0]["id"])
    cn.commit()
    _wakes(cn, "b", "mail", [mid])
    _call(cn, "mill_mail_delete", [mid, "a"])
    cur = cn.cursor()
    try:
        cur.execute("SELECT COUNT(*) FROM mail WHERE id = %s", (mid,))
        assert cur.fetchone()[0] == 0
        cur.execute(
            "SELECT COUNT(*) FROM wake WHERE cause IN ('mail', 'receipt') AND cause_id = %s AND state <> 'taken'",
            (mid,),
        )
        assert cur.fetchone()[0] == 0
    finally:
        cur.close()
