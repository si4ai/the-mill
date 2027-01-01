"""Daily-bucket rollups in score_evidence: parity, cold-start backfill, purge, and O(30) reads."""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest

from agent_coord.server import wake_lease
from agent_coord.server.api.mill import rpc
from agent_coord.server.records import doing, join, score
from agent_coord.server.records import push as rec_push
from agent_coord.server.records.doing import daily_buckets, time_scores

pytestmark = [pytest.mark.sql, pytest.mark.fresh_schema]

T0 = 1_800_000_000_000


def _handler_read_next(cn) -> int:
    cur = cn.cursor()
    try:
        cur.execute("SHOW SESSION STATUS LIKE 'Handler_read_next'")
        row = cur.fetchone()
        return int(row[1]) if row else 0
    finally:
        cur.close()


def _measure_reads(cn, fn):
    before = _handler_read_next(cn)
    result = fn()
    after = _handler_read_next(cn)
    return result, after - before


def _desk(cn, monkeypatch):
    name = "roll-" + uuid4().hex[:8]
    join.upsert(cn, "Office", name, "", "a" * 64)
    monkeypatch.setattr("agent_coord.server.wake.post_desk", lambda *a, **k: None)
    cur = cn.cursor()
    try:
        cur.execute("SELECT id FROM name WHERE type = 'desk' AND name = %s", (name,))
        desk_id = int(cur.fetchone()[0])
    finally:
        cur.close()
    return name, desk_id


def _event(cn, desk, wid, kind, **kw):
    return rpc._h_tw_event(SimpleNamespace(_cn=cn), {"watch_id": wid, "kind": kind, **kw}, "Office", desk)


def test_empty_history_returns_empty_and_hides_internal_scores(cn, monkeypatch):
    desk, desk_id = _desk(cn, monkeypatch)
    assert doing.command_rollup(cn, desk_id) == []
    assert doing.token_rollup(cn, desk_id) == {"tokens": 0, "runs": 0, "reported": 0, "na": 0, "missing": 0}
    assert time_scores.time_shares(cn, desk_id) is None
    assert time_scores.wake_round_trip(cn, desk_id) == {}
    # Internal desk_id = 0 rollup anchor rows must never appear in roster score.select.
    kpis = {str(r["kpi"]) for r in score.select(cn, "Office")}
    assert not any(k.startswith("rollup.") for k in kpis)


def test_cold_start_upgrade_backfill_multi_day_cutoff_and_purge(cn, monkeypatch):
    desk, desk_id = _desk(cn, monkeypatch)
    card = 500000 + int(uuid4().hex[:4], 16)
    pr = 600000 + int(uuid4().hex[:4], 16)
    # Simulate 3 runs on different days (today, 10 days ago, 35 days ago).
    _event(cn, desk, "d0", "start", cmd="pytest", card=card, pr=pr, ts_ms=T0)
    _event(cn, desk, "d0", "exit", exit_code=0, ts_ms=T0 + 1000, bytes_in=10, bytes_out=100, tokens=300)
    _event(cn, desk, "d10", "start", cmd="pytest", card=card, pr=pr, ts_ms=T0)
    _event(cn, desk, "d10", "exit", exit_code=0, ts_ms=T0 + 2500, bytes_in=20, bytes_out=200, tokens=450)
    _event(cn, desk, "d35", "start", cmd="git", card=card, pr=pr, ts_ms=T0)
    _event(cn, desk, "d35", "exit", exit_code=0, ts_ms=T0 + 9999, bytes_in=99, bytes_out=999, tokens=9999)

    # Shift d10 to 10 days ago and d35 to 35 days ago, then wipe score_evidence to simulate pre-0.9.7 upgrade.
    cur = cn.cursor()
    try:
        cur.execute("UPDATE transition SET at = at - INTERVAL 10 DAY WHERE join_key = %s", (f"task:{desk}:d10",))
        cur.execute("UPDATE transition SET at = at - INTERVAL 35 DAY WHERE join_key = %s", (f"task:{desk}:d35",))
    finally:
        cur.close()
    daily_buckets.invalidate_rollups(cn, desk_id)
    cn.commit()

    # First read triggers one-time backfill; d35 (35d old) is excluded, d0 + d10 are summed.
    assert doing.command_rollup(cn, desk_id) == [{"command": "pytest", "runs": 2, "ms": 3500}]
    assert doing.token_rollup(cn, desk_id) == {"tokens": 750, "runs": 2, "reported": 2, "na": 0, "missing": 0}
    by_card = [r for r in doing.run_rollup(cn, "card", limit=1000) if r["card"] == card]
    assert len(by_card) == 1
    assert (by_card[0]["runs"], by_card[0]["bytes_in"], by_card[0]["bytes_out"]) == (2, 30, 300)
    by_pr = [r for r in doing.run_rollup(cn, "pr", limit=1000) if r["pr"] == pr]
    assert len(by_pr) == 1
    assert (by_pr[0]["runs"], by_pr[0]["bytes_in"], by_pr[0]["bytes_out"]) == (2, 30, 300)

    # A new live run after backfill increments today's bucket in O(1) without losing d10.
    _event(cn, desk, "dnew", "start", cmd="rg", card=card, pr=pr, ts_ms=T0)
    _event(cn, desk, "dnew", "exit", exit_code=0, ts_ms=T0 + 500, bytes_in=5, bytes_out=50, tokens=100)
    assert doing.command_rollup(cn, desk_id) == [
        {"command": "pytest", "runs": 2, "ms": 3500},
        {"command": "rg", "runs": 1, "ms": 500},
    ]
    assert doing.token_rollup(cn, desk_id) == {"tokens": 850, "runs": 3, "reported": 3, "na": 0, "missing": 0}
    by_card = [r for r in doing.run_rollup(cn, "card", limit=1000) if r["card"] == card]
    assert (by_card[0]["runs"], by_card[0]["bytes_in"], by_card[0]["bytes_out"]) == (3, 35, 350)

    # mill_score_evidence_purge keeps the 1970-01-01 sentinel and <=30d buckets, and purges >30d buckets.
    cur = cn.cursor()
    try:
        cur.execute("SELECT id FROM score WHERE desk_id = 0 AND kpi = %s", (daily_buckets.cmd_kpi(desk_id),))
        sid = int(cur.fetchone()[0])
        cur.execute(
            "INSERT INTO score_evidence (score_id, `timestamp`, value, taken)"
            " VALUES (%s, DATE_SUB(DATE(UTC_TIMESTAMP(6)), INTERVAL 45 DAY), '{}', CURDATE())",
            (sid,),
        )
        cur.callproc("mill_score_evidence_purge", [None])
        cur.execute("SELECT COUNT(*) FROM score_evidence WHERE score_id = %s AND `timestamp` = '1970-01-01 00:00:00'", (sid,))
        assert int(cur.fetchone()[0]) == 1
        cur.execute("SELECT COUNT(*) FROM score_evidence WHERE score_id = %s AND `timestamp` = DATE_SUB(DATE(UTC_TIMESTAMP(6)), INTERVAL 45 DAY)", (sid,))
        assert int(cur.fetchone()[0]) == 0
    finally:
        cur.close()


def test_wake_done_and_taken_update_daily_bucket(cn, monkeypatch):
    desk, desk_id = _desk(cn, monkeypatch)
    frame = {"kind": "hint", "type": "todo", "id": 42}
    wake_id = rec_push.row_id(rec_push.put(cn, desk, "hint", frame, "missed"))
    token = uuid4().hex[:12]
    assert wake_lease.record_ring(cn, desk, token, wake_id) == wake_id
    _event(cn, desk, "w1", "start", wake_lease=token)
    _event(cn, desk, "w1", "exit", exit_code=0)
    assert wake_lease.record_end(cn, token, "done", meta={"wasted": 1})
    taken = rec_push.take(cn, desk)
    assert len(taken) >= 1
    got = time_scores.wake_round_trip(cn, desk_id)
    assert "round_trip_ms" in got and got["round_trip_ms"] >= 0
    assert got["empty_share"] == 100


def test_bounded_handler_read_next_with_many_raw_transitions(cn, monkeypatch):
    """With 500 completed tw runs (1,000+ raw transitions), every 30-day rollup reads O(30) bucket rows."""
    desk, desk_id = _desk(cn, monkeypatch)
    card = 700000 + int(uuid4().hex[:4], 16)
    pr = 800000 + int(uuid4().hex[:4], 16)

    # Seed 500 runs (1,000 transition rows) spread across 25 days directly in transition.
    cur = cn.cursor()
    try:
        cur.execute("SELECT UTC_TIMESTAMP(6)")
        now_utc = cur.fetchone()[0]
        act_rows = []
        start_rows = []
        end_rows = []
        for i in range(500):
            aid = 900000 + i
            day_off = i % 25
            at_s = now_utc - timedelta(days=day_off, seconds=60)
            at_e = at_s + timedelta(seconds=2)
            jk = f"task:{desk}:bulk{i}"
            cmd = "pytest" if i % 2 == 0 else "rg"
            smeta = json.dumps({"cmd": cmd, "card": card, "pr": pr, "ts_ms": T0})
            emeta = json.dumps({"ts_ms": T0 + 2000, "bytes_in": 10, "bytes_out": 20, "tokens": 5})
            act_rows.append(("doing", aid, at_s, desk_id))
            start_rows.append(("doing", aid, "idle", "active", "tw_start", desk_id, "actor", jk, at_s, smeta))
            end_rows.append(("doing", aid, "active", "finished", "tw_finished", desk_id, "actor", jk, at_e, emeta))
        cur.executemany(
            "INSERT INTO activity (type, id, updated, desk_id) VALUES (%s,%s,%s,%s)",
            act_rows,
        )
        ins = (
            "INSERT INTO transition (activity_type, activity_id, from_state, to_state, reason,"
            " desk_id, role, join_key, at, meta) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"
        )
        cur.executemany(ins, start_rows)
        cur.executemany(ins, end_rows)
    finally:
        cur.close()
    cn.commit()

    # Clear any prior module-shared sentinel so this simulates an upgrade backfill.
    daily_buckets.invalidate_rollups(cn, desk_id)
    cn.commit()

    # Warm up one-time backfill on each rollup.
    assert doing.command_rollup(cn, desk_id)[0]["runs"] == 250
    assert doing.token_rollup(cn, desk_id)["runs"] == 500
    assert [r for r in doing.run_rollup(cn, "card", limit=1000) if r["card"] == card][0]["runs"] == 500
    assert [r for r in doing.run_rollup(cn, "pr", limit=1000) if r["pr"] == pr][0]["runs"] == 500
    assert time_scores.time_shares(cn, desk_id) is not None
    assert isinstance(time_scores.wake_round_trip(cn, desk_id), dict)
    cn.commit()

    # Steady-state reads must scan O(30) score_evidence rows, NEVER the 1,000 raw transition rows.
    cmd_res, cmd_reads = _measure_reads(cn, lambda: doing.command_rollup(cn, desk_id))
    tok_res, tok_reads = _measure_reads(cn, lambda: doing.token_rollup(cn, desk_id))
    card_res, card_reads = _measure_reads(cn, lambda: doing.run_rollup(cn, "card", limit=1000))
    pr_res, pr_reads = _measure_reads(cn, lambda: doing.run_rollup(cn, "pr", limit=1000))
    time_res, time_reads = _measure_reads(cn, lambda: time_scores.time_shares(cn, desk_id))
    wake_res, wake_reads = _measure_reads(cn, lambda: time_scores.wake_round_trip(cn, desk_id))

    assert cmd_res == [
        {"command": "pytest", "runs": 250, "ms": 500000},
        {"command": "rg", "runs": 250, "ms": 500000},
    ]
    assert tok_res == {"tokens": 2500, "runs": 500, "reported": 500, "na": 0, "missing": 0}
    assert [r for r in card_res if r["card"] == card][0]["runs"] == 500
    assert [r for r in pr_res if r["pr"] == pr][0]["runs"] == 500
    assert time_res is not None
    assert isinstance(wake_res, dict)

    # Each steady-state 30d rollup reads at most ~31 daily bucket rows (+1 sentinel).
    for label, n in (
        ("command_rollup", cmd_reads),
        ("token_rollup", tok_reads),
        ("run_rollup(card)", card_reads),
        ("run_rollup(pr)", pr_reads),
        ("time_shares", time_reads),
        ("wake_round_trip", wake_reads),
    ):
        assert n <= 40, f"{label} Handler_read_next={n} (expected <= 40 for O(30) buckets)"
