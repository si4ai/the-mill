"""Card 1469: replace-body on a handled letter logs the un-read.

notify_replaced_readers clears mail_to.opened for each desk that had read the
letter, so the letter is unread again. That move is now one handled -> unread
(body_replace) transition row per desk, committed with the un-read. A desk that
never read the letter, and the editor, get no row.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.sql

from agent_coord.server import mail_activity as ma
from agent_coord.server.api.mill import rpc
from agent_coord.server.records import mail as rec_mail
from tests.server.records.conftest import book_trust, seed_names

ROSTER = "b1469"


@pytest.fixture(scope="module", autouse=True)
def _desks(cn):
    seed_names(cn, (ROSTER, "roster"), ("r_ask", "desk"), ("r_reader", "desk"), ("r_waiting", "desk"))


def _q(cn, sql, args=()):
    cur = cn.cursor(dictionary=True)
    try:
        cur.execute(sql, args)
        return cur.fetchall()
    finally:
        cur.close()
        cn.commit()


def _log(cn, mid: int, desk: str) -> list[tuple[str, str, str]]:
    did = ma.desk_id_for(cn, desk)
    rows = _q(
        cn,
        "SELECT from_state, to_state, reason FROM transition"
        " WHERE activity_type = 'mail' AND activity_id = %s AND desk_id = %s AND reason = 'body_replace'"
        " ORDER BY id",
        (int(mid), int(did)),
    )
    return [(r["from_state"], r["to_state"], r["reason"]) for r in rows]


def _opened(cn, mid: int, desk: str):
    did = ma.desk_id_for(cn, desk)
    return _q(cn, "SELECT opened FROM mail_to WHERE type = 'mail' AND id = %s AND desk_id = %s", (mid, did))[0]["opened"]


def _letter(cn, dst: str = "r_reader") -> int:
    rows = rec_mail.insert(cn, ROSTER, "r_ask", dst, "first text")
    return int(rows[0]["id"])


def _replace(cn, mid: int, text: str) -> None:
    row = _q(cn, "SELECT body_updated, created FROM mail WHERE id = %s", (mid,))[0]
    stamp = row["body_updated"] or row["created"]
    with book_trust(cn, "high"):
        rpc._h_replace_body(SimpleNamespace(_cn=cn), {"type": "mail", "id": mid, "body": text, "expected": stamp}, ROSTER, "r_ask")


def test_replace_of_a_handled_letter_logs_one_handled_to_unread_for_the_reader_only(cn) -> None:
    mid = _letter(cn)
    rpc._h_mark(SimpleNamespace(_cn=cn), {"ids": [mid]}, ROSTER, "r_reader")
    assert _opened(cn, mid, "r_reader") is not None
    assert _log(cn, mid, "r_reader") == []

    _replace(cn, mid, "second text")

    assert _opened(cn, mid, "r_reader") is None
    assert _log(cn, mid, "r_reader") == [("handled", "unread", "body_replace")]
    assert _log(cn, mid, "r_ask") == []


def test_replace_of_a_letter_nobody_read_logs_nothing(cn) -> None:
    mid = _letter(cn, "r_waiting")
    _replace(cn, mid, "second text")
    assert _opened(cn, mid, "r_waiting") is None
    assert _log(cn, mid, "r_waiting") == []
    assert _log(cn, mid, "r_ask") == []


def test_a_later_replace_logs_again_only_after_the_desk_read_it_again(cn) -> None:
    mid = _letter(cn)
    rpc._h_mark(SimpleNamespace(_cn=cn), {"ids": [mid]}, ROSTER, "r_reader")
    _replace(cn, mid, "second text")
    _replace(cn, mid, "third text")  # the desk has not read since: opened is already empty, no new row
    assert _log(cn, mid, "r_reader") == [("handled", "unread", "body_replace")]
    rpc._h_mark(SimpleNamespace(_cn=cn), {"ids": [mid]}, ROSTER, "r_reader")
    _replace(cn, mid, "fourth text")
    assert _log(cn, mid, "r_reader") == [("handled", "unread", "body_replace")] * 2


def test_migrate_gives_an_existing_book_the_edge_once(cn) -> None:
    from agent_coord.install import migrate

    _q(cn, "DELETE FROM transition_edge WHERE activity_type='mail' AND reason='body_replace'")
    assert migrate._ensure_mail_body_replace_edge(cn) == ["transition_edge.mail_body_replace_1469"]
    assert migrate._ensure_mail_body_replace_edge(cn) == []
    got = _q(
        cn,
        "SELECT from_state, to_state FROM transition_edge WHERE activity_type='mail' AND reason='body_replace'",
    )
    assert [(r["from_state"], r["to_state"]) for r in got] == [("handled", "unread")]
