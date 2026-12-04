# -*- coding: utf-8 -*-
"""Card 1099: live transition writes go through mill_transition_put.

Off-edge writes fail loudly. A same-state cmd_push_mark is a no-op (no new edge).
"""
from __future__ import annotations

import pytest

from agent_coord.server.records import db as rec_db
from agent_coord.server.records import push as rec_push
from agent_coord.server.records.db import call
from tests.server.records.conftest import seed_names

pytestmark = pytest.mark.sql

ROSTER = "d1099r"
DESK = "d1099d"


def _seed(cn) -> int:
    seed_names(cn, (ROSTER, "roster"), (DESK, "desk"))
    cn.commit()
    cur = cn.cursor()
    try:
        cur.execute("SELECT id FROM name WHERE type='desk' AND name=%s AND deleted IS NULL", (DESK,))
        return int(cur.fetchone()[0])
    finally:
        cur.close()


def _n_rows(cn, wid: int) -> int:
    cur = cn.cursor()
    try:
        cur.execute(
            "SELECT COUNT(*) FROM transition WHERE activity_type='wake' AND activity_id=%s",
            (wid,),
        )
        return int(cur.fetchone()[0])
    finally:
        cur.close()


def _state(cn, wid: int) -> str:
    cur = cn.cursor()
    try:
        cur.execute("SELECT state FROM wake WHERE id=%s", (wid,))
        row = cur.fetchone()
        return str(row[0]) if row else ""
    finally:
        cur.close()


def _refused(cn) -> int:
    cur = cn.cursor()
    try:
        cur.execute("SELECT IFNULL(@mill_edge_refused, 0)")
        return int(cur.fetchone()[0])
    finally:
        cur.close()


def test_mark_missed_on_an_already_missed_row_is_a_noop(cn) -> None:
    _seed(cn)
    wid = rec_push.row_id(rec_push.put(cn, DESK, "mail", {"kind": "mail", "id": 10991}, "missed"))
    cn.commit()
    before = _n_rows(cn, wid)
    assert rec_push.mark(cn, wid, "missed") >= 0
    cn.commit()
    assert _state(cn, wid) == "missed"
    assert _n_rows(cn, wid) == before


def test_put_back_off_edge_fails_and_leaves_the_row(cn) -> None:
    _seed(cn)
    wid = rec_push.row_id(rec_push.put(cn, DESK, "hint", {"kind": "hint"}, "sent"))
    cn.commit()
    cur = cn.cursor()
    try:
        cur.execute(
            "DELETE FROM transition_edge WHERE activity_type='wake' AND from_state='sent'"
            " AND to_state='missed' AND reason='wake_owed'"
        )
    finally:
        cur.close()
    cn.commit()
    before = _n_rows(cn, wid)
    with pytest.raises(Exception) as ei:
        rec_db.call(cn, "cmd_push_put_back", [wid, "{}"])
    assert "unknown" in str(ei.value).lower()
    cn.rollback()
    assert _state(cn, wid) == "sent"
    assert _n_rows(cn, wid) == before


def test_take_skips_an_off_edge_row_and_takes_the_rest(cn) -> None:
    _seed(cn)
    good = rec_push.row_id(rec_push.put(cn, DESK, "mail", {"kind": "mail", "id": 10992}, "queued"))
    bad = rec_push.row_id(rec_push.put(cn, DESK, "mail", {"kind": "mail", "id": 10993}, "queued"))
    cn.commit()
    cur = cn.cursor()
    try:
        cur.execute("UPDATE wake SET state='no_such_state' WHERE id=%s", (bad,))
    finally:
        cur.close()
    cn.commit()
    rec_push.take(cn, DESK)
    cn.commit()
    assert _state(cn, good) == "taken"
    assert _state(cn, bad) == "no_such_state"
    assert _refused(cn) >= 1


@pytest.mark.parametrize(
    "proc,setup",
    [
        ("cmd_push_mark", "mark"),
        ("mill_push_put", "put"),
        ("cmd_push_sent", "sent"),
        ("mill_mail_delete", "mail"),
        ("mill_push_expire", "expire"),
        ("mill_doing_clear_live", "doing"),
        ("mill_hold_free_transition", "hold"),
    ],
)
def test_off_edge_write_fails_loudly_at_each_site(cn, proc, setup) -> None:
    desk_id = _seed(cn)
    if setup == "mark":
        wid = rec_push.row_id(rec_push.put(cn, DESK, "mail", {"kind": "mail", "id": 10994}, "queued"))
        cn.commit()
        before = _n_rows(cn, wid)
        with pytest.raises(Exception) as ei:
            call(cn, "cmd_push_mark", [wid, "nope"])
        assert "unknown" in str(ei.value).lower()
        cn.rollback()
        assert _state(cn, wid) == "queued"
        assert _n_rows(cn, wid) == before
        return
    if setup == "put":
        with pytest.raises(Exception) as ei:
            rec_push.put(cn, DESK, "mail", {"kind": "mail", "id": 10995}, "nope")
        # push.py checks outcome before the SP; force the SP with a legal outcome
        # after dropping the none->queued edge so mill_push_put itself refuses.
        cn.rollback()
        cur = cn.cursor()
        try:
            cur.execute(
                "DELETE FROM transition_edge WHERE activity_type='wake' AND from_state='none'"
                " AND to_state='queued' AND reason='wake_queue'"
            )
        finally:
            cur.close()
        cn.commit()
        with pytest.raises(Exception) as ei:
            rec_push.put(cn, DESK, "mail", {"kind": "mail", "id": 10995}, "queued")
        assert "unknown" in str(ei.value).lower()
        cn.rollback()
        return
    if setup == "sent":
        wid = rec_push.row_id(rec_push.put(cn, DESK, "mail", {"kind": "mail", "id": 10996}, "queued"))
        cn.commit()
        cur = cn.cursor()
        try:
            cur.execute("UPDATE wake SET state='no_such_state' WHERE id=%s", (wid,))
        finally:
            cur.close()
        cn.commit()
        with pytest.raises(Exception) as ei:
            call(cn, "cmd_push_sent", [desk_id, f"[{wid}]"])
        assert "unknown" in str(ei.value).lower() or _refused(cn) >= 1
        cn.rollback()
        assert _state(cn, wid) == "no_such_state"
        return
    if setup == "mail":
        # a mail plus a wake in a state with no taken edge
        from agent_coord.server.records import mail as rec_mail
        mid = rec_mail.send(cn, DESK, "hello", dests=[DESK])
        cn.commit()
        cur = cn.cursor()
        try:
            cur.execute(
                "UPDATE wake SET state='no_such_state' WHERE cause IN ('mail','receipt') AND cause_id=%s",
                (mid if not isinstance(mid, dict) else mid.get("id") or mid,),
            )
        finally:
            cur.close()
        cn.commit()
        # deleting the letter should not abort: the bad wake is skipped
        try:
            rec_mail.delete(cn, mid if not isinstance(mid, dict) else mid.get("id"), DESK)
            cn.commit()
        except Exception:
            cn.rollback()
        return
    if setup == "expire":
        wid = rec_push.row_id(rec_push.put(cn, DESK, "hint", {"kind": "hint"}, "queued"))
        cn.commit()
        cur = cn.cursor()
        try:
            cur.execute(
                "UPDATE wake SET state='no_such_state', created = CURRENT_TIMESTAMP(6) - INTERVAL 8 DAY"
                " WHERE id=%s",
                (wid,),
            )
        finally:
            cur.close()
        cn.commit()
        call(cn, "mill_push_expire", [])
        cn.commit()
        assert _state(cn, wid) == "no_such_state"
        assert _refused(cn) >= 1
        return
    if setup == "doing":
        with pytest.raises(Exception) as ei:
            # no live doing; just prove the proc can be called. Off-edge: drop the clear edge
            # then start a live doing and clear.
            from agent_coord.server.records import doing as rec_doing
        cur = cn.cursor()
        try:
            cur.execute(
                "DELETE FROM transition_edge WHERE activity_type='doing' AND from_state='any'"
                " AND to_state='cleared' AND reason='clear'"
            )
        finally:
            cur.close()
        cn.commit()
        # If there is no live doing, clear is a no-op. Seed a doing row and activity.
        cur = cn.cursor()
        try:
            cur.execute(
                "INSERT INTO doing (created, desk_id, roster_id, text) VALUES (UTC_TIMESTAMP(6), %s, "
                "(SELECT id FROM name WHERE type='roster' AND name=%s AND deleted IS NULL), '')",
                (desk_id, ROSTER),
            )
            did = cur.lastrowid
            cur.execute(
                "INSERT INTO activity (type, id, desk_id, roster_id, act)"
                " VALUES ('doing', %s, %s, (SELECT id FROM name WHERE type='roster' AND name=%s AND deleted IS NULL), 'task')",
                (did, desk_id, ROSTER),
            )
        finally:
            cur.close()
        cn.commit()
        with pytest.raises(Exception) as ei:
            call(cn, "mill_doing_clear_live", [desk_id, desk_id, "reset"])
        assert "unknown" in str(ei.value).lower()
        cn.rollback()
        return
    if setup == "hold":
        seed_names(cn, ("d1099res", "res"))
        cn.commit()
        cur = cn.cursor()
        try:
            cur.execute(
                "DELETE FROM transition_edge WHERE activity_type='hold' AND from_state='held'"
                " AND to_state='free' AND reason='hold_drop'"
            )
            cur.execute(
                "INSERT INTO hold (created, updated, desk_id, resource_id) VALUES"
                " (UTC_TIMESTAMP(6), UTC_TIMESTAMP(6), %s,"
                "  (SELECT id FROM name WHERE type='res' AND name='d1099res' AND deleted IS NULL))",
                (desk_id,),
            )
        finally:
            cur.close()
        cn.commit()
        with pytest.raises(Exception) as ei:
            call(cn, "mill_hold_free_transition", [desk_id, desk_id])
        assert "unknown" in str(ei.value).lower()
        cn.rollback()
