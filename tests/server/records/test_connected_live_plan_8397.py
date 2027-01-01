"""remeasure letter 8397: mill connected (live list) reads each live run through the activity index.

The live list behind mill connected (records.doing.live_doings) read each live run's
first hop, start meta and latest state with ORDER BY id LIMIT 1 subqueries. With no
index hint mysql walked the transition primary key for each of them, once per doing
row of every listed desk, so mill connected ran past the 30 s RPC reply wait on the
office book. the subqueries now name idx_type_id_at, which already exists.
"""
from __future__ import annotations

import pytest

from agent_coord.server.records import doing, join
from tests import sql_book

pytestmark = pytest.mark.sql

DESK = "d8397-desk"
OTHER = "d8397-other"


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


def _bulk_finished(cn, desk, n):
    desk_id = _rows(cn, "SELECT id FROM name WHERE type='desk' AND name=%s", (desk,))[0]["id"]
    cur = cn.cursor()
    try:
        for k in range(n):
            cur.execute("INSERT INTO doing (desk_id, roster_id, text) VALUES (%s, 1, 'bash')", (desk_id,))
            gid = cur.lastrowid
            cur.execute(
                "INSERT INTO activity (type, id, desk_id, roster_id, act) VALUES ('doing', %s, %s, 1, 'task')",
                (gid, desk_id),
            )
            key = f"task:{desk}:bulk{k}"
            for frm, to, why in (("none", "active", "tw_start"), ("active", "finished", "tw_finished")):
                cur.execute(
                    "INSERT INTO transition (activity_type, activity_id, from_state, to_state, reason, desk_id, join_key)"
                    " VALUES ('doing', %s, %s, %s, %s, %s, %s)",
                    (gid, frm, to, why, desk_id, key),
                )
        cn.commit()
    finally:
        cur.close()


def _event(cn, desk, wid, kind, **kw):
    doing.task_event(cn, desk, {"watch_id": wid, "desk": desk, "kind": kind, **kw})
    cn.commit()


def test_live_list_reads_run_hops_by_activity_index(book):
    _bulk_finished(book, OTHER, 600)
    _event(book, DESK, "live-a", "start")
    _event(book, DESK, "live-b", "start")
    cur = book.cursor()
    try:
        cur.execute("FLUSH STATUS")
        out = doing.live_doings(book, [DESK])
    finally:
        cur.close()
    h = {r["Variable_name"]: int(r["Value"]) for r in _rows(book, "SHOW SESSION STATUS LIKE 'Handler_read%'")}
    assert out[DESK]["n"] == 2
    assert {d["watch_id"] for d in out[DESK]["doings"]} == {"live-a", "live-b"}
    # two live runs: a few index reads per run, not a primary-key walk per doing row.
    assert h["Handler_read_next"] + h["Handler_read_prev"] < 600, h


def test_live_list_subqueries_name_the_activity_index():
    import inspect

    src = inspect.getsource(doing.live_doings)
    assert src.count("FORCE INDEX (idx_type_id_at)") == 4
