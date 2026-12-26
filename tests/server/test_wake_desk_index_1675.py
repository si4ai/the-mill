"""Card 1675: sync peek and waiting resolve the desk id once.

Comparing wake.desk_id to MILL_NAME_GET(...) in WHERE makes MySQL skip
idx_desk and idx_desk_state. peek then scans the wake table. waiting walks
idx_id backwards and still examines the desk's rows only after that scan.
"""
from __future__ import annotations

import json

import pytest

from agent_coord.server.records import push as rec_push
from tests.server.records.conftest import seed_names

pytestmark = pytest.mark.sql

DESK = "wk1675d"
OTHER = "wk1675o"


def _id(cn, name: str) -> int:
    cur = cn.cursor()
    try:
        cur.execute("SELECT id FROM name WHERE type='desk' AND name=%s", (name,))
        return int(cur.fetchone()[0])
    finally:
        cur.close()


def _put(cn, desk_id: int, cause: str, state: str, payload: dict) -> int:
    cur = cn.cursor()
    try:
        cur.execute(
            "INSERT INTO wake (desk_id, cause, state, payload) VALUES (%s, %s, %s, %s)",
            (desk_id, cause, state, json.dumps(payload)),
        )
        rid = int(cur.lastrowid)
    finally:
        cur.close()
    cn.commit()
    return rid


def _explain(cn, sql: str, args: tuple) -> dict:
    cur = cn.cursor()
    try:
        cur.execute("EXPLAIN " + sql, args)
        cols = list(cur.column_names)
        row = dict(zip(cols, cur.fetchone()))
    finally:
        cur.close()
    return row


def test_peek_and_waiting_keep_their_rows(cn):
    seed_names(cn, (DESK, "desk"), (OTHER, "desk"))
    desk_id = _id(cn, DESK)
    other_id = _id(cn, OTHER)
    kept = _put(cn, desk_id, "hint", "missed", {"id": 11, "route": "mail"})
    _put(cn, desk_id, "mail", "taken", {"id": 12})
    newer = _put(cn, desk_id, "mail", "error", {"id": 13})
    _put(cn, other_id, "hint", "missed", {"id": 99})

    held = rec_push.peek(cn, DESK)
    assert kept in held.ids
    assert newer in held.ids
    assert all(i != 99 for i in held.ids)

    got = rec_push.waiting(cn, DESK)
    assert got is not None
    assert int(got["id"]) == newer

    assert rec_push.peek(cn, "no-such-desk-1675").ids == ()
    assert rec_push.waiting(cn, "no-such-desk-1675") is None


def test_wake_reads_use_desk_index(cn):
    seed_names(cn, (DESK, "desk"))
    desk_id = _id(cn, DESK)
    for i in range(40):
        _put(cn, desk_id, "hint", "taken", {"id": i})
    _put(cn, desk_id, "hint", "missed", {"id": 100})

    peek = _explain(cn, rec_push._PEEK_SQL, (desk_id,))
    assert peek["key"] in ("idx_desk", "idx_desk_state"), peek
    assert peek["type"] != "ALL", peek

    waiting = _explain(cn, rec_push._WAITING_SQL, (desk_id,))
    assert waiting["key"] in ("idx_desk", "idx_desk_state"), waiting
    assert waiting["type"] != "ALL", waiting

    # The old predicate is the one that loses the desk indexes.
    old = rec_push._PEEK_SQL.replace("p.desk_id = %s", "p.desk_id = MILL_NAME_GET('desk', %s)")
    bad = _explain(cn, old, (DESK,))
    assert bad["type"] == "ALL" or bad["key"] not in ("idx_desk", "idx_desk_state"), bad
