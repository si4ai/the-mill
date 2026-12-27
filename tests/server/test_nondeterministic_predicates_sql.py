"""Behavior of the reads that no longer call a NOT DETERMINISTIC function in a predicate.

Each site resolves the name (or the clock) once and compares the indexed column to
that value. The rows must stay what the old predicate returned, including a name the
book does not hold (NULL: no rows, or 0 for join.seen) and a retired name (SIGNAL).
"""
from __future__ import annotations

import pytest

from agent_coord.client.tokens import token_hash
from agent_coord.server.records import activity as rec_activity
from agent_coord.server.records import join as rec_join
from agent_coord.server.records import score as rec_score
from agent_coord.server.records.db import call
from agent_coord.server.records.mail import rows as mail_rows
from tests.server.records.conftest import seed_names

pytestmark = pytest.mark.sql

ROSTER = "nd-ros"
OTHER = "nd-other"
A = "nd-a"
B = "nd-b"
GONE = "nd-gone"


def _rows(cn, sql, args=()):
    cur = cn.cursor(dictionary=True)
    try:
        cur.execute(sql, args)
        return list(cur.fetchall())
    finally:
        cur.close()


def _exec(cn, sql, args=()):
    cur = cn.cursor()
    try:
        cur.execute(sql, args)
        rid = cur.lastrowid
    finally:
        cur.close()
    return rid


def _id(cn, kind, name):
    return int(_rows(cn, "SELECT id FROM name WHERE type=%s AND name=%s", (kind, name))[0]["id"])


@pytest.fixture
def book(cn):
    seed_names(cn, (ROSTER, "roster"), (OTHER, "roster"), (A, "desk"), (B, "desk"))
    for ros, d in ((ROSTER, A), (ROSTER, B), (OTHER, B)):
        rec_join.upsert(cn, ros, d, "", token_hash("nd-" + d))
    cn.commit()
    return cn


def _activity(cn, ros, desk, n):
    rid, did = _id(cn, "roster", ros), _id(cn, "desk", desk)
    _exec(
        cn,
        "INSERT INTO activity (type, id, desk_id, roster_id, act) VALUES ('todo', %s, %s, %s, 'create')",
        (n, did, rid),
    )


def test_activity_buckets_keep_rows_and_missing_roster_is_empty(book):
    cn = book
    _activity(cn, ROSTER, A, 90001)
    _activity(cn, ROSTER, B, 90002)
    _activity(cn, OTHER, B, 90003)
    cn.commit()
    got = rec_activity.buckets(cn, ROSTER, "day")
    assert sorted((r["desk"], r["items"]) for r in got) == [(A, 1), (B, 1)]
    assert all(r["roster"] == ROSTER for r in got)
    assert rec_activity.buckets(cn, "nd-no-such-roster", "day") == []
    assert rec_activity.buckets(cn, "office", "day") == rec_activity.buckets(cn, "Office", "day")


def test_inbox_label_page_keeps_rows_and_missing_desk_is_empty(book):
    cn = book
    seed_names(cn, ("nd-lab", "label"))
    lab = _id(cn, "label", "nd-lab")
    ids = []
    for i in range(3):
        rows = mail_rows.insert(cn, ROSTER, B, A, f"nd letter {i}")
        ids.append(int(rows[0]["id"]))
    cn.commit()
    for mid in ids[:2]:
        _exec(cn, "INSERT INTO label (type, id, name_id) VALUES ('mail', %s, %s)", (mid, lab))
    cn.commit()
    got = mail_rows.inbox(cn, A, all_mail=True, label_sets=[[lab]])
    assert sorted(int(r["id"]) for r in got) == sorted(ids[:2])
    assert mail_rows.inbox(cn, "nd-no-such-desk", all_mail=True, label_sets=[[lab]]) == []
    gone = GONE + "-inbox"
    seed_names(cn, (gone, "desk"))
    _exec(cn, "UPDATE name SET deleted = NOW(6) WHERE type='desk' AND name=%s", (gone,))
    cn.commit()
    with pytest.raises(Exception, match="retired"):
        mail_rows.inbox(cn, gone, all_mail=True, label_sets=[[lab]])
    cn.rollback()


def test_join_seen_keeps_project_visibility(book):
    cn = book
    ids = [_id(cn, "desk", A), _id(cn, "desk", B)]
    assert set(rec_join.seen(cn, ROSTER, ids)) == set(ids)
    assert set(rec_join.seen(cn, OTHER, ids)) == {ids[1]}
    assert rec_join.seen(cn, "nd-no-such-roster", ids) == {}


def test_score_runs_unknown_roster_is_empty(book):
    cn = book
    assert rec_score.runs(cn, "nd-no-such-roster") == []
    assert isinstance(rec_score.runs(cn, ROSTER), list)


def test_score_delete_locks_caller_seat_by_resolved_id(book):
    cn = book
    sid = int(rec_score.upsert(cn, ROSTER, A, "nd.kpi", "1", "", "")[0]["id"])
    cn.commit()
    rec_score.delete(cn, sid, A)
    cn.commit()
    row = _rows(cn, "SELECT deleted FROM activity WHERE type='score' AND id=%s", (sid,))
    assert row and row[0]["deleted"] is not None


def _doing(cn, desk, card=None, ended=False):
    did = _id(cn, "desk", desk)
    gid = _exec(cn, "INSERT INTO doing (desk_id, roster_id, text) VALUES (%s, %s, '')", (did, _id(cn, "roster", ROSTER)))
    _exec(
        cn,
        "INSERT INTO activity (type, id, desk_id, roster_id, act) VALUES ('doing', %s, %s, %s, 'task')",
        (gid, did, _id(cn, "roster", ROSTER)),
    )
    meta = "{}" if card is None else '{"card": %d}' % card
    _exec(
        cn,
        "INSERT INTO transition (activity_type, activity_id, desk_id, from_state, to_state, reason, meta)"
        " VALUES ('doing', %s, %s, 'idle', 'active', 'tw_start', %s)",
        (gid, did, meta),
    )
    if ended:
        _exec(
            cn,
            "INSERT INTO transition (activity_type, activity_id, desk_id, from_state, to_state, reason, meta)"
            " VALUES ('doing', %s, %s, 'active', 'finished', 'tw_end', '{}')",
            (gid, did),
        )
    return gid


def test_doing_n_counts_live_runs_only(book):
    cn = book
    _doing(cn, A)
    _doing(cn, A)
    _doing(cn, A, ended=True)
    cn.commit()
    seats = call(cn, "mill_join_select", [ROSTER])
    by = {r["desk"]: int(r["doing_n"] or 0) for r in seats}
    assert by[A] == 2, by
    assert by[B] == 0, by
    part = call(cn, "mill_floor_part", ["lan", "", "agents"])
    assert isinstance(part, list)
