"""Cards 1676 and 1677: doing history, doing now and the task lookup keep indexed plans.

1676: mill_doing_history read each run's end hop with a scan of the transition primary key
(ORDER BY e.id LIMIT 1), once per row, and mill_doing_now called MILL_DOING_LIVE once per
doing row. 1677: mill_doing_task compared the ascii_bin transition.join_key with a utf8mb4
parameter, so its FOR UPDATE lookup scanned the transition primary key backwards and locked
every row it read, which deadlocked with concurrent transition inserts from other desks.
"""
from __future__ import annotations

import pytest

from agent_coord.server.records import doing, join
from agent_coord.server.records.db import call
from tests import sql_book

pytestmark = pytest.mark.sql

DESK = "d1676-desk"
OTHER = "d1676-other"


@pytest.fixture
def book(cn):
    sql_book.reset_data(cn)
    join.upsert(cn, "Office", DESK, "", "a" * 64)
    join.upsert(cn, "Office", OTHER, "", "b" * 64)
    return cn


def _rows(cn, sql, args=()):
    cur = cn.cursor(dictionary=True)
    try:
        cur.execute(sql, args)
        return list(cur.fetchall())
    finally:
        cur.close()


def _handler(cn) -> dict[str, int]:
    return {r["Variable_name"]: int(r["Value"]) for r in _rows(cn, "SHOW SESSION STATUS LIKE 'Handler_read%'")}


def _event(cn, desk, wid, kind, **kw):
    meta = {"watch_id": wid, "desk": desk, "kind": kind, **kw}
    doing.task_event(cn, desk, meta)
    cn.commit()


def _bulk_transitions(cn, desk, n):
    """n finished runs for desk, so a primary-key scan of transition is visible in handler counts."""
    desk_id = _rows(cn, "SELECT id FROM name WHERE type='desk' AND name=%s", (desk,))[0]["id"]
    cur = cn.cursor()
    try:
        for k in range(n):
            cur.execute("INSERT INTO doing (desk_id, roster_id, text) VALUES (%s, 1, '')", (desk_id,))
            gid = cur.lastrowid
            cur.execute(
                "INSERT INTO activity (type, id, desk_id, roster_id, act) VALUES ('doing', %s, %s, 1, 'task')",
                (gid, desk_id),
            )
            key = f"task:{desk}:bulk{k}"
            cur.execute(
                "INSERT INTO transition (activity_type, activity_id, from_state, to_state, reason, desk_id, join_key)"
                " VALUES ('doing', %s, 'idle', 'active', 'tw_start', %s, %s)",
                (gid, desk_id, key),
            )
            cur.execute(
                "INSERT INTO transition (activity_type, activity_id, from_state, to_state, reason, desk_id, join_key)"
                " VALUES ('doing', %s, 'active', 'finished', 'tw_finished', %s, %s)",
                (gid, desk_id, key),
            )
        cn.commit()
    finally:
        cur.close()


def test_task_lookup_parameter_matches_join_key_charset(book):
    rows = _rows(
        book,
        "SELECT CHARACTER_SET_NAME, COLLATION_NAME FROM information_schema.parameters"
        " WHERE specific_schema=DATABASE() AND specific_name='mill_doing_task' AND parameter_name='p_join_key'",
    )
    assert rows == [{"CHARACTER_SET_NAME": "ascii", "COLLATION_NAME": "ascii_bin"}]
    col = _rows(
        book,
        "SELECT CHARACTER_SET_NAME, COLLATION_NAME FROM information_schema.columns"
        " WHERE table_schema=DATABASE() AND table_name='transition' AND column_name='join_key'",
    )
    assert rows == col


def test_task_lookup_does_not_scan_transition_backwards(book):
    _bulk_transitions(book, OTHER, 3000)
    desk_id = _rows(book, "SELECT id FROM name WHERE type='desk' AND name=%s", (DESK,))[0]["id"]
    cur = book.cursor()
    try:
        cur.execute("FLUSH STATUS")
        cur.callproc("mill_doing_task", [DESK, f"task:{DESK}:missing", None, 0])
        while cur.nextset():
            pass
    finally:
        cur.close()
    locks = _rows(
        book,
        "SELECT INDEX_NAME, COUNT(*) AS n FROM performance_schema.data_locks"
        " WHERE object_schema=DATABASE() AND lock_type='RECORD' AND object_name='transition'"
        " AND engine_transaction_id=(SELECT trx_id FROM information_schema.innodb_trx"
        " WHERE trx_mysql_thread_id=CONNECTION_ID()) GROUP BY INDEX_NAME",
    )
    book.rollback()
    by_index = {r["INDEX_NAME"]: int(r["n"]) for r in locks}
    # The old plan walked the transition primary key and locked every row it read.
    assert by_index.get("PRIMARY", 0) < 50, by_index
    assert desk_id


def test_history_page_reads_end_hops_by_activity_index(book):
    _bulk_transitions(book, OTHER, 400)
    _event(book, DESK, "live", "start")
    _event(book, DESK, "done", "start")
    _event(book, DESK, "done", "exit", exit_code=0)
    cur = book.cursor()
    try:
        cur.execute("FLUSH STATUS")
        rows = call(book, "mill_doing_history", [DESK, None, 1, 50, "", None])
    finally:
        cur.close()
    h = _handler(book)
    by_end = sorted((r["ended_by"] or "") for r in rows)
    assert by_end == ["", "finished"]
    # Two runs on the page: an index read per run, not a primary-key scan per run.
    assert h["Handler_read_next"] < 400, h


def test_history_for_one_card_keeps_only_that_card_runs(book):
    from agent_coord.server.records import todo

    card = todo.insert(book, "Office", DESK, body="card 1676")[0]["id"]
    _event(book, DESK, "on-card", "start", card=card)
    _event(book, DESK, "on-card", "exit", exit_code=0)
    _event(book, DESK, "no-card", "start")
    _event(book, OTHER, "other-card", "start", card=card)
    rows = call(book, "mill_doing_history", ["", None, 1, 50, "todo", card])
    runs = [r for r in rows if r["src"] == "doing"]
    assert len(runs) == 2
    assert all(r["on_type"] == "todo" and int(r["on_id"]) == card for r in runs)
    assert {r["ended_by"] for r in runs} == {"finished", None}


def test_doing_now_counts_live_runs_only(book):
    _event(book, DESK, "a", "start")
    _event(book, DESK, "b", "start")
    _event(book, DESK, "b", "exit", exit_code=0)
    _event(book, OTHER, "c", "start")
    _event(book, OTHER, "c", "crash")
    rows = call(book, "mill_doing_now", ["", "", 1])
    counts = {r["desk"]: int(r["doing_n"] or 0) for r in rows}
    assert counts[DESK] == 1
    assert counts[OTHER] == 0
