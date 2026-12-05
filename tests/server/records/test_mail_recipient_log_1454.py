"""Card 1454: the mail log has a row for a reply that answers a letter, and for add and remove.

Real book, real procedures. A reply logs unread -> answered, or handled -> answered when the desk had
already read the letter. `mill add mail:ID WHO` logs none -> unread for each desk the add put on the
node. `mill remove mail:ID WHO` logs unread -> removed, or handled -> removed when that desk had read it.
A desk added to a letter below the node arrives already read (sp_mail.sql backfill) and logs nothing.
"""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.sql

from tests import sql_book

from agent_coord.helpers.errors import CoordError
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
    seed_names(c, ("unit", "roster"), ("asker", "desk"), ("other", "desk"), ("third", "desk"))
    yield c
    c.close()


def _log(cn, mid: int, desk: str, reasons: tuple[str, ...]) -> list[tuple[str, str, str]]:
    did = ma.desk_id_for(cn, desk)
    cur = cn.cursor()
    try:
        cur.execute(
            "SELECT from_state, to_state, reason FROM transition"
            " WHERE activity_type = 'mail' AND activity_id = %s AND desk_id = %s"
            " AND reason IN (" + ",".join(["%s"] * len(reasons)) + ") ORDER BY id",
            (int(mid), int(did), *reasons),
        )
        return [(str(a), str(b), str(c)) for a, b, c in cur.fetchall()]
    finally:
        cur.close()


def _send(cn, body: str) -> int:
    got = rpc._h_send(_Book(cn), {"src": "asker", "dst": "other", "body": body}, "unit", "asker")
    return int(got["id"])


def _reply(cn, mid: int, desk: str) -> None:
    rpc._h_reply(_Book(cn), {"mail_id": mid, "body": "ack " + str(mid)}, "unit", desk)


def _add_remove(cn, command: str, mid: int, who: str, owner: str = "asker"):
    return rpc._h_add_remove(_Book(cn), {"verb": command, "type": "mail", "id": mid, "who": who}, "unit", owner)


def test_reply_to_an_unread_letter_logs_unread_to_answered(cn) -> None:
    mid = _send(cn, "answer me unread")
    _reply(cn, mid, "other")
    assert _log(cn, mid, "other", ("answered",)) == [("unread", "answered", "answered")]


def test_reply_to_a_letter_the_desk_already_read_logs_handled_to_answered(cn) -> None:
    mid = _send(cn, "answer me read")
    rpc._h_mark(_Book(cn), {"ids": [mid]}, "unit", "other")
    _reply(cn, mid, "other")
    assert _log(cn, mid, "other", ("answered",)) == [("handled", "answered", "answered")]


def test_add_logs_none_to_unread_and_remove_logs_unread_to_removed(cn) -> None:
    mid = _send(cn, "add and remove an unread desk")
    assert _add_remove(cn, "add", mid, "third")["added"] >= 1
    assert _log(cn, mid, "third", ("add_recipient", "remove_recipient")) == [("none", "unread", "add_recipient")]
    # a second add changes nothing, so it logs nothing
    _add_remove(cn, "add", mid, "third")
    assert _log(cn, mid, "third", ("add_recipient", "remove_recipient")) == [("none", "unread", "add_recipient")]
    _add_remove(cn, "remove", mid, "third")
    assert _log(cn, mid, "third", ("add_recipient", "remove_recipient")) == [
        ("none", "unread", "add_recipient"),
        ("unread", "removed", "remove_recipient"),
    ]
    # a remove that finds nothing is refused and logs nothing
    with pytest.raises(CoordError):
        _add_remove(cn, "remove", mid, "third")
    assert len(_log(cn, mid, "third", ("remove_recipient",))) == 1


def test_remove_of_a_desk_that_read_the_letter_logs_handled_to_removed(cn) -> None:
    mid = _send(cn, "remove a desk that read it")
    _add_remove(cn, "add", mid, "third")
    rpc._h_mark(_Book(cn), {"ids": [mid]}, "unit", "third")
    _add_remove(cn, "remove", mid, "third")
    assert _log(cn, mid, "third", ("remove_recipient",)) == [("handled", "removed", "remove_recipient")]
