"""Card 1456: the 7-day wake roll-up writes its moves in the transition log.

mill_push_expire removes untaken hint, mail and receipt wakes older than 7 days and
keeps one summary wake per desk. Each removed wake now ends `<state> -> expired`
(wake_expire), the summary is born `none -> queued -> missed`, taken rows are left
alone, and the lease-based stale wakes score does not count the roll-up.
"""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.sql

from agent_coord.server.records import push as rec_push
from agent_coord.server.records import score_part1
from tests.server.records.conftest import seed_names


def _desk(cn, name: str) -> int:
    return seed_names(cn, (name, "desk"))[0]


def _age(cn, rid: int, days: int, state: str | None = None) -> None:
    cur = cn.cursor()
    try:
        cur.execute("UPDATE wake SET created = DATE_SUB(NOW(6), INTERVAL %s DAY) WHERE id = %s", (days, rid))
        if state:
            cur.execute("UPDATE wake SET state = %s WHERE id = %s", (state, rid))
        cn.commit()
    finally:
        cur.close()


def _old(cn, desk: str, kind: str, outcome: str, days: int = 40, state: str | None = None) -> int:
    rid = rec_push.row_id(rec_push.put(cn, desk, kind, {"id": 1, "body": "x"}, outcome))
    _age(cn, rid, days, state)
    return rid


def _log(cn, wake_id: int) -> list[tuple[str, str, str]]:
    cur = cn.cursor()
    try:
        cur.execute(
            "SELECT from_state, to_state, reason FROM transition"
            " WHERE activity_type = 'wake' AND activity_id = %s ORDER BY id",
            (int(wake_id),),
        )
        return [(str(a), str(b), str(c)) for a, b, c in cur.fetchall()]
    finally:
        cur.close()


def _exists(cn, wake_id: int) -> bool:
    cur = cn.cursor()
    try:
        cur.execute("SELECT 1 FROM wake WHERE id = %s", (int(wake_id),))
        return cur.fetchone() is not None
    finally:
        cur.close()


def _summary_id(cn, desk_id: int) -> int:
    cur = cn.cursor()
    try:
        cur.execute("SELECT id FROM wake WHERE desk_id = %s AND cause = 'expired'", (desk_id,))
        return int(cur.fetchone()[0])
    finally:
        cur.close()


def test_each_removed_wake_ends_expired_and_the_summary_is_born_queued_then_missed(cn) -> None:
    desk = "wake-rollup-log"
    did = _desk(cn, desk)
    gone = {
        "sent": _old(cn, desk, "hint", "sent"),
        "missed": _old(cn, desk, "mail", "missed"),
        "error": _old(cn, desk, "receipt", "error"),
        "retry_armed": _old(cn, desk, "mail", "error", state="retry_armed"),
        "queued": _old(cn, desk, "hint", "queued"),
    }
    fresh = _old(cn, desk, "hint", "missed", days=1)
    taken = rec_push.row_id(rec_push.put(cn, desk, "hint", {"id": 2}, "sent"))
    cn.commit()
    rec_push.take(cn, desk)
    _age(cn, taken, 40)

    rec_push.expire(cn)

    for state, rid in gone.items():
        assert not _exists(cn, rid)
        assert _log(cn, rid)[-1] == (state, "expired", "wake_expire"), state
        assert [r for r in _log(cn, rid) if r[2] == "wake_expire"] == [(state, "expired", "wake_expire")]
    # Rows the roll-up keeps get no expired row.
    assert _exists(cn, fresh) and "wake_expire" not in [r[2] for r in _log(cn, fresh)]
    assert _exists(cn, taken) and "wake_expire" not in [r[2] for r in _log(cn, taken)]
    # The summary wake has a birth, like every other wake.
    summary = _summary_id(cn, did)
    assert _log(cn, summary) == [("none", "queued", "wake_queue"), ("queued", "missed", "wake_owed")]


def test_a_later_roll_up_updates_the_summary_in_place_and_ends_only_the_new_rows(cn) -> None:
    desk = "wake-rollup-log-later"
    did = _desk(cn, desk)
    first = _old(cn, desk, "hint", "missed")
    rec_push.expire(cn)
    summary = _summary_id(cn, did)
    before = _log(cn, summary)
    second = _old(cn, desk, "mail", "missed")
    rec_push.expire(cn)
    assert _summary_id(cn, did) == summary
    assert _log(cn, summary) == before  # no second birth
    assert _log(cn, first)[-1] == ("missed", "expired", "wake_expire")
    assert [r for r in _log(cn, first) if r[2] == "wake_expire"] == [("missed", "expired", "wake_expire")]
    assert _log(cn, second)[-1] == ("missed", "expired", "wake_expire")


def test_the_roll_up_does_not_move_the_stale_wakes_score(cn) -> None:
    desk = "wake-rollup-log-score"
    did = _desk(cn, desk)
    _old(cn, desk, "hint", "missed")
    _old(cn, desk, "mail", "sent")
    rec_push.expire(cn)
    rows = score_part1._desk_scores(cn, did, "7d", {did})
    stale = next(r for r in rows if r["name"] == "stale_share")
    assert stale["den"] == 0 and stale["num"] == 0


def test_migrate_gives_an_existing_book_the_roll_up_edges_once(cn) -> None:
    from agent_coord.install import migrate

    states = ("queued", "sent", "missed", "error", "retry_armed")
    cur = cn.cursor()
    try:
        cur.execute(
            "DELETE FROM transition_edge WHERE activity_type='wake' AND to_state='expired'"
            " AND reason='wake_expire' AND from_state <> 'lease_live'"
        )
        cn.commit()
    finally:
        cur.close()
    assert migrate._ensure_wake_rollup_edges(cn) == ["transition_edge.wake_rollup_1456"]
    assert migrate._ensure_wake_rollup_edges(cn) == []
    cur = cn.cursor()
    try:
        cur.execute(
            "SELECT from_state FROM transition_edge WHERE activity_type='wake' AND to_state='expired'"
            " AND reason='wake_expire' AND from_state <> 'lease_live'"
        )
        assert {r[0] for r in cur.fetchall()} == set(states)
    finally:
        cur.close()
