"""Card 1454: a wake row that armed a retry is later taken, and the log row for it is an allowed edge.

Real MySQL book, real stored procedures. Nothing is faked: the row goes queued -> error through
`mill_push_mark`, error -> retry_armed through the server's own `_record_wake_retry`, and the desk's
take (`mill_push_take`, as `mill connect` and `mill inbox` call it) writes the final row.
Not covered here: the webhook POST that fails in production (it needs a live desk URL).
"""
from __future__ import annotations

import pytest

from agent_coord.install.migrate import _ensure_wake_retry_taken_edge
from agent_coord.server import transition as tr
from agent_coord.server import wake as wake_mod
from agent_coord.server.records import push as rec_push
from agent_coord.server.transition_enums import ActivityType, Reason, State
from tests.server.records.conftest import seed_names

pytestmark = pytest.mark.sql

DESK = "rt1454d"
ROSTER = "rt1454"


def _edges(cn, wid: int) -> list[tuple[str, str, str]]:
    cur = cn.cursor()
    try:
        cur.execute(
            "SELECT from_state, to_state, reason FROM transition"
            " WHERE activity_type='wake' AND activity_id=%s ORDER BY id",
            (wid,),
        )
        return [tuple(r) for r in cur.fetchall()]
    finally:
        cur.close()


def _state(cn, wid: int) -> str:
    cur = cn.cursor()
    try:
        cur.execute("SELECT state FROM wake WHERE id=%s", (wid,))
        return str(cur.fetchone()[0])
    finally:
        cur.close()


def test_a_retried_wake_is_taken_by_an_allowed_edge(cn) -> None:
    seed_names(cn, (ROSTER, "roster"), (DESK, "desk"))
    cn.commit()
    wid = rec_push.row_id(rec_push.put(cn, DESK, "mail", {"kind": "mail", "id": 14541}, "queued"))
    cn.commit()
    assert rec_push.mark(cn, wid, "error") >= 0
    cn.commit()
    wake_mod._record_wake_retry(cn, DESK, wid)
    cn.commit()
    assert _state(cn, wid) == "retry_armed"

    rec_push.take(cn, DESK)
    cn.commit()

    assert _state(cn, wid) == "taken"
    got = _edges(cn, wid)
    assert got[-3:] == [
        ("queued", "error", "wake_fail"),
        ("error", "retry_armed", "wake_retry"),
        ("retry_armed", "taken", "wake_deliver"),
    ], got
    # the row `mill_push_take` wrote must be one the allow-list names
    tr.check_edge(ActivityType.wake, State.retry_armed, State.taken, Reason.wake_deliver)


def test_old_book_gets_the_edge_back_and_a_second_run_changes_nothing(cn) -> None:
    cur = cn.cursor()
    try:
        cur.execute(
            "DELETE FROM transition_edge WHERE activity_type='wake' AND from_state='retry_armed'"
            " AND to_state='taken' AND reason='wake_deliver'"
        )
    finally:
        cur.close()
    cn.commit()
    assert _ensure_wake_retry_taken_edge(cn) == ["transition_edge.wake_retry_taken_1454"]
    assert _ensure_wake_retry_taken_edge(cn) == []
