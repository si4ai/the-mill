# -*- coding: utf-8 -*-
"""Card 1109: per-desk scores for tw time share, waiting share, idle share and the wake round trip."""
from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest

from agent_coord.server import wake_lease
from agent_coord.server.api.mill import rpc
from agent_coord.server.records import join
from agent_coord.server.records import push as rec_push
from agent_coord.server.records import score
from agent_coord.server.records.doing import time_scores

pytestmark = [pytest.mark.sql, pytest.mark.fresh_schema]


def _scores(cn, desk):
    return {r["kpi"]: r["value"] for r in score.select(cn, "Office")
            if desk in (str(r.get("owner") or ""), str(r.get("desk") or ""))}


def _shift(cn, desk_id, key, seconds):
    cur = cn.cursor()
    try:
        cur.execute("UPDATE transition SET at = at + INTERVAL %s SECOND WHERE desk_id = %s AND join_key = %s"
                    + (" AND reason = %s" if len(key) == 3 else ""),
                    (seconds, desk_id, key[0], *key[1:]))
    finally:
        cur.close()


def test_time_shares_and_wake_round_trip_are_written_per_desk(cn, monkeypatch):
    desk = "builder-" + uuid4().hex[:8]
    join.upsert(cn, "Office", desk, "", "a" * 64)
    monkeypatch.setattr("agent_coord.server.wake.post_desk", lambda *a, **k: None)
    cur = cn.cursor()
    cur.execute("SELECT id FROM name WHERE type = %s AND name = %s", ("desk", desk))
    desk_id = int(cur.fetchone()[0])
    cur.close()

    frame = {"kind": "hint", "type": "todo", "id": 1109}
    wake_id = rec_push.row_id(rec_push.put(cn, desk, "hint", frame, "missed"))
    token = uuid4().hex[:12]
    assert wake_lease.record_ring(cn, desk, token, wake_id) == wake_id

    def event(wid, kind, **kw):
        return rpc._h_tw_event(SimpleNamespace(_cn=cn), {"watch_id": wid, "kind": kind, **kw}, "Office", desk)

    event("run1", "start", wake_lease=token)
    event("run1", "stall", cause="quiet")
    event("run1", "resume")
    event("run1", "exit", exit_code=0)

    # lay the run out on the clock: start at -100 s, stall at -80 s, resume at -70 s, end at -50 s.
    # one base instant for every row: a separate UTC_TIMESTAMP(6) per UPDATE drifts by the
    # time between statements (a few hundred us, sometimes over 1 ms), which made wait_ms 10001.
    key = f"task:{desk}:run1"
    cur = cn.cursor()
    cur.execute("SELECT UTC_TIMESTAMP(6)")
    base = cur.fetchone()[0]
    cur.close()
    for reason, secs in (("tw_start", -100), ("tw_wait", -80), ("tw_resume", -70), ("tw_finished", -50)):
        cur = cn.cursor()
        cur.execute("UPDATE transition SET at = %s + INTERVAL %s SECOND"
                    " WHERE join_key = %s AND reason = %s AND activity_type = 'doing'", (base, secs, key, reason))
        cur.close()
    cur = cn.cursor()
    cur.execute("UPDATE transition SET at = %s - INTERVAL 104 SECOND"
                " WHERE activity_type = 'wake' AND to_state = 'lease_live' AND desk_id = %s", (base, desk_id))
    cur.close()
    from agent_coord.server.records.doing import daily_buckets

    daily_buckets.invalidate_rollups(cn, desk_id)
    cn.commit()

    shares = time_scores.time_shares(cn, desk_id)
    # span 50 s: active 20 + 20 = 40 s (80%), waiting 10 s (20%), idle 0
    assert shares == {"tw_share": 80, "wait_share": 20, "idle_share": 0, "wait_ms": 10000}
    trip = time_scores.wake_round_trip(cn, desk_id)
    assert abs(trip["round_trip_ms"] - 4000) <= 5

    time_scores.write_time_scores(cn, desk, desk_id)
    got = _scores(cn, desk)
    assert got["doing.task.tw_share"] == "80"
    assert got["doing.task.wait_share"] == "20"
    assert got["doing.task.idle_share"] == "0"
    assert abs(int(got["wake.round_trip_ms"]) - 4000) <= 5


def test_ended_run_writes_the_time_scores(cn, monkeypatch):
    import time

    desk = "builder-" + uuid4().hex[:8]
    join.upsert(cn, "Office", desk, "", "a" * 64)
    monkeypatch.setattr("agent_coord.server.wake.post_desk", lambda *a, **k: None)

    def event(wid, kind, **kw):
        return rpc._h_tw_event(SimpleNamespace(_cn=cn), {"watch_id": wid, "kind": kind, **kw}, "Office", desk)

    event("a", "start")
    time.sleep(0.05)
    event("a", "exit", exit_code=0)
    time.sleep(0.05)
    event("b", "start")
    time.sleep(0.05)
    event("b", "exit", exit_code=0)
    got = _scores(cn, desk)
    assert "doing.task.tw_share" in got and "doing.task.idle_share" in got
    assert int(got["doing.task.tw_share"]) + int(got["doing.task.wait_share"]) + int(got["doing.task.idle_share"]) in (99, 100, 101)
