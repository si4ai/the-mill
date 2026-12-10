# -*- coding: utf-8 -*-
"""Card 1099: the per-row reads that decide a transition are locking reads.

Two connections. B opens its snapshot first (a request's first plain read does the same, before
any lock wait), then A changes the rows and commits, then B runs the procedure. A plain SELECT
after the row lock would read B's snapshot: a second ack, a mark on a taken row, or a clear
that misses a doing (or hold) started meanwhile. A locking read sees A's commit.
"""
from __future__ import annotations

import json

import pytest

from agent_coord.server.records.db import call
from tests.server.test_direct_put_1099 import _desk, _doing, _hold, _q, _wake

pytestmark = pytest.mark.sql


def _second(cn):
    import mysql.connector

    from agent_coord.server.records.db import conn_kwargs

    db = _q(cn, "SELECT DATABASE()")[0][0]
    kw = conn_kwargs()
    kw.update(database=db, autocommit=False, use_pure=True)
    other = mysql.connector.connect(**kw)
    cur = other.cursor()
    cur.execute("SET SESSION innodb_lock_wait_timeout = 20")
    cur.close()
    return other


def _snapshot(b) -> None:
    cur = b.cursor()
    cur.execute("START TRANSACTION WITH CONSISTENT SNAPSHOT")
    cur.close()


def _taken_rows(cn, wid: int) -> int:
    return int(_q(cn, "SELECT COUNT(*) FROM transition WHERE activity_type='wake' AND activity_id=%s"
                      " AND to_state='taken'", (wid,))[0][0])


def _wake_rows(cn, wid: int) -> list[tuple[str, str]]:
    return [(str(r[0]), str(r[1])) for r in _q(
        cn, "SELECT from_state, to_state FROM transition WHERE activity_type='wake' AND activity_id=%s ORDER BY id", (wid,))]


@pytest.fixture
def b(cn):
    other = _second(cn)
    try:
        yield other
    finally:
        try:
            other.rollback()
        finally:
            other.close()


def test_double_ack_logs_one_take(cn, b) -> None:
    desk, did = _desk(cn, "r1")
    w = _wake(cn, desk, 1)
    _snapshot(b)
    call(cn, "cmd_push_sent", [did, json.dumps([w])])
    cn.commit()
    out = call(b, "cmd_push_sent", [did, json.dumps([w])])
    assert int(out[0]["sent"]) == 0
    b.commit()
    cn.commit()
    assert _taken_rows(cn, w) == 1, _wake_rows(cn, w)


def test_ack_racing_a_take_logs_one_take(cn, b) -> None:
    desk, did = _desk(cn, "r2")
    w = _wake(cn, desk, 2)
    _snapshot(b)
    call(cn, "mill_push_take", [desk])
    cn.commit()
    out = call(b, "cmd_push_sent", [did, json.dumps([w])])
    b.commit()
    cn.commit()
    assert int(out[0]["sent"]) == 0
    assert _taken_rows(cn, w) == 1, _wake_rows(cn, w)


def test_mark_racing_a_take_leaves_the_taken_row(cn, b) -> None:
    desk, did = _desk(cn, "r3")
    w = _wake(cn, desk, 3)
    _snapshot(b)
    call(cn, "mill_push_take", [desk])
    cn.commit()
    out = call(b, "cmd_push_mark", [w, "missed"])
    b.commit()
    cn.commit()
    assert _q(cn, "SELECT state FROM wake WHERE id=%s", (w,))[0][0] == "taken"
    assert ("queued", "missed") not in _wake_rows(cn, w), _wake_rows(cn, w)
    assert out and int(list(out[0].values())[0] or 0) == 0


def _cleared(cn, did_row: int) -> int:
    return int(_q(cn, "SELECT COUNT(*) FROM transition WHERE activity_type='doing' AND activity_id=%s"
                      " AND to_state='cleared'", (did_row,))[0][0])


def test_doing_clear_sees_a_doing_started_after_the_snapshot(cn, b) -> None:
    desk, did = _desk(cn, "r4")
    old = _doing(cn, did)
    _snapshot(b)
    new = _doing(cn, did)
    call(b, "mill_doing_clear_live", [did, did, "reset"])
    b.commit()
    cn.commit()
    assert _cleared(cn, old) == 1
    assert _cleared(cn, new) == 1, "the list is the current rows, not B's snapshot"


def test_doing_clear_skips_a_doing_that_ended_after_the_snapshot(cn, b) -> None:
    desk, did = _desk(cn, "r5")
    done = _doing(cn, did)
    _snapshot(b)
    cur = cn.cursor()
    cur.execute("INSERT INTO transition (activity_type, activity_id, from_state, to_state, reason, desk_id, role)"
                " VALUES ('doing', %s, 'active', 'finished', 'tw_end', %s, 'actor')", (done, did))
    cur.close()
    cn.commit()
    call(b, "mill_doing_clear_live", [did, did, "reset"])
    b.commit()
    cn.commit()
    assert _cleared(cn, done) == 0, "a finished doing is not cleared too"


def _freed(cn, hid: int) -> int:
    return int(_q(cn, "SELECT COUNT(*) FROM transition WHERE activity_type='hold' AND activity_id=%s"
                      " AND to_state='free'", (hid,))[0][0])


def test_hold_free_sees_holds_taken_and_handed_off_after_the_snapshot(cn, b) -> None:
    desk, did = _desk(cn, "r6")
    _other, oid = _desk(cn, "r6o")
    moved = _hold(cn, did, "d1099res-r6-moved")
    _snapshot(b)
    new = _hold(cn, did, "d1099res-r6-new")
    cur = cn.cursor()
    cur.execute("UPDATE hold SET desk_id=%s WHERE id=%s", (oid, moved))
    cur.close()
    cn.commit()
    call(b, "mill_hold_free_transition", [did, did])
    b.commit()
    cn.commit()
    assert _freed(cn, new) == 1, "a hold taken meanwhile is logged"
    assert _freed(cn, moved) == 0, "a hold handed to another desk meanwhile is not"
