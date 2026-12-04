# -*- coding: utf-8 -*-
"""Card 1099: every live transition write goes through mill_transition_put.

An off-edge write fails loudly or is counted, never silent. Set-based sites skip a refused
row and take the rest (wake sites) or fail the whole call (doing, hold). A same-state
cmd_push_mark is a no-op (no new edge).
"""
from __future__ import annotations

import contextlib
import json
from types import SimpleNamespace

import pytest

from agent_coord.server.api.mill import rpc
from agent_coord.server.records import db as rec_db
from agent_coord.server.records import join as rec_join
from agent_coord.server.records import push as rec_push
from agent_coord.server.records.db import call
from tests.server.records.conftest import seed_names

pytestmark = pytest.mark.sql

ROSTER = "d1099r"
BAD = "no_such_state"


def _q(cn, sql, args=()):
    cur = cn.cursor()
    try:
        cur.execute(sql, args)
        return cur.fetchall() if cur.with_rows else []
    finally:
        cur.close()


def _x(cn, sql, args=()):
    cur = cn.cursor()
    try:
        cur.execute(sql, args)
    finally:
        cur.close()
    cn.commit()


def _desk(cn, tag: str) -> tuple[str, int]:
    name = f"d1099-{tag}"
    seed_names(cn, (ROSTER, "roster"), (name, "desk"))
    cn.commit()
    return name, int(_q(cn, "SELECT id FROM name WHERE type='desk' AND name=%s AND deleted IS NULL", (name,))[0][0])


def _wake(cn, desk: str, n: int, outcome: str = "queued", kind: str = "mail") -> int:
    wid = rec_push.row_id(rec_push.put(cn, desk, kind, {"kind": kind, "id": n}, outcome))
    cn.commit()
    return wid


def _state(cn, wid: int) -> str:
    rows = _q(cn, "SELECT state FROM wake WHERE id=%s", (wid,))
    return str(rows[0][0]) if rows else ""


def _n_rows(cn, wid: int) -> int:
    return int(_q(cn, "SELECT COUNT(*) FROM transition WHERE activity_type='wake' AND activity_id=%s", (wid,))[0][0])


def _reasons(cn, wid: int) -> list[str]:
    return [str(r[0]) for r in _q(cn, "SELECT reason FROM transition WHERE activity_type='wake' AND activity_id=%s ORDER BY id", (wid,))]


def _refused(cn) -> int:
    return int(_q(cn, "SELECT IFNULL(@mill_edge_refused, 0)")[0][0])


@contextlib.contextmanager
def _without_edge(cn, edge: tuple[str, str, str, str]):
    """Delete one seed edge for the block and put it back after (the book is shared by the module)."""
    sql = "SELECT COUNT(*) FROM transition_edge WHERE activity_type=%s AND from_state=%s AND to_state=%s AND reason=%s"
    assert int(_q(cn, sql, edge)[0][0]) == 1, edge
    _x(cn, "DELETE FROM transition_edge WHERE activity_type=%s AND from_state=%s AND to_state=%s AND reason=%s", edge)
    try:
        yield
    finally:
        cn.rollback()
        _x(cn, "INSERT IGNORE INTO transition_edge (activity_type, from_state, to_state, reason) VALUES (%s,%s,%s,%s)", edge)


def _unknown(exc: BaseException) -> bool:
    return "unknown" in str(exc).lower()


# cmd_push_mark and cmd_push_put_back: ROW_COUNT after a skipped IF is 0, never -1.

def test_mark_missed_on_an_already_missed_row_is_a_noop_that_returns_zero(cn) -> None:
    desk, _ = _desk(cn, "m1")
    wid = _wake(cn, desk, 10991, "missed")
    before = _n_rows(cn, wid)
    assert rec_push.mark(cn, wid, "missed") == 0
    cn.commit()
    assert _state(cn, wid) == "missed"
    assert _n_rows(cn, wid) == before


def test_mark_returns_one_when_it_moves_the_row_and_zero_when_it_does_not(cn) -> None:
    desk, _ = _desk(cn, "m2")
    wid = _wake(cn, desk, 10992, "queued")
    assert rec_push.mark(cn, wid, "sent") == 1
    cn.commit()
    assert _state(cn, wid) == "sent"
    assert _reasons(cn, wid)[-1] == "wake_sent"
    rows = call(cn, "cmd_push_mark", [wid, "missed"])  # sent is not queued or missed: nothing to do
    cn.commit()
    assert int(rows[0]["marked"]) == 0
    rows = call(cn, "cmd_push_mark", [987654321, "sent"])  # no such row
    cn.commit()
    assert int(rows[0]["marked"]) == 0


def test_put_back_returns_one_for_a_sent_row_and_zero_otherwise(cn) -> None:
    desk, _ = _desk(cn, "pb")
    wid = _wake(cn, desk, 10993, "sent", kind="hint")
    rows = call(cn, "cmd_push_put_back", [wid, json.dumps({"kind": "hint", "idem": "k"})])
    cn.commit()
    assert int(rows[0]["marked"]) == 1
    assert _state(cn, wid) == "missed"
    rows = call(cn, "cmd_push_put_back", [wid, "{}"])  # now missed: not sent
    cn.commit()
    assert int(rows[0]["marked"]) == 0
    rows = call(cn, "cmd_push_put_back", [987654321, "{}"])
    cn.commit()
    assert int(rows[0]["marked"]) == 0


# One test per site: an off-edge write fails loudly (or is counted) and writes nothing.

def test_site_put_back_fails_loudly_off_edge(cn) -> None:
    desk, _ = _desk(cn, "s1")
    wid = _wake(cn, desk, 10994, "sent", kind="hint")
    before = _n_rows(cn, wid)
    with _without_edge(cn, ("wake", "sent", "missed", "wake_owed")):
        with pytest.raises(Exception) as ei:
            call(cn, "cmd_push_put_back", [wid, "{}"])
        assert _unknown(ei.value)
        cn.rollback()
    assert _state(cn, wid) == "sent" and _n_rows(cn, wid) == before


def test_site_mark_fails_loudly_off_edge(cn) -> None:
    desk, _ = _desk(cn, "s2")
    wid = _wake(cn, desk, 10995, "queued")
    before = _n_rows(cn, wid)
    with pytest.raises(Exception) as ei:
        call(cn, "cmd_push_mark", [wid, "nope"])  # queued -> nope has no edge
    assert _unknown(ei.value)
    cn.rollback()
    assert _state(cn, wid) == "queued" and _n_rows(cn, wid) == before


@pytest.mark.parametrize("edge,outcome", [
    (("wake", "none", "queued", "wake_queue"), "queued"),
    (("wake", "queued", "sent", "wake_sent"), "sent"),
    (("wake", "queued", "missed", "wake_owed"), "missed"),
    (("wake", "queued", "error", "wake_fail"), "error"),
])
def test_site_put_fails_loudly_off_edge_and_stores_no_wake(cn, edge, outcome) -> None:
    desk, _ = _desk(cn, "s3")
    n0 = int(_q(cn, "SELECT COUNT(*) FROM wake")[0][0])
    with _without_edge(cn, edge):
        with pytest.raises(Exception) as ei:
            rec_push.put(cn, desk, "mail", {"kind": "mail", "id": 10996}, outcome)
        assert _unknown(ei.value)
        cn.rollback()
    assert int(_q(cn, "SELECT COUNT(*) FROM wake")[0][0]) == n0, "the refused put rolled back its wake row"


def test_site_sent_fails_loudly_when_every_row_is_refused(cn) -> None:
    desk, did = _desk(cn, "s4")
    wid = _wake(cn, desk, 10997)
    _x(cn, "UPDATE wake SET state=%s WHERE id=%s", (BAD, wid))
    with pytest.raises(Exception) as ei:
        call(cn, "cmd_push_sent", [did, f"[{wid}]"])
    assert _unknown(ei.value)
    cn.rollback()
    assert _state(cn, wid) == BAD


def test_site_take_fails_loudly_when_every_row_is_refused(cn) -> None:
    desk, _ = _desk(cn, "s5")
    wid = _wake(cn, desk, 10998)
    _x(cn, "UPDATE wake SET state=%s WHERE id=%s", (BAD, wid))
    with pytest.raises(Exception) as ei:
        rec_push.take(cn, desk)
    assert _unknown(ei.value)
    cn.rollback()
    assert _state(cn, wid) == BAD


def test_site_doing_fails_the_whole_call_off_edge(cn) -> None:
    desk, did = _desk(cn, "s6")
    ids = [_doing(cn, did), _doing(cn, did)]
    with _without_edge(cn, ("doing", "any", "cleared", "clear")):
        with pytest.raises(Exception) as ei:
            call(cn, "mill_doing_clear_live", [did, did, "reset"])
        assert _unknown(ei.value)
        cn.rollback()
    for i in ids:
        assert _q(cn, "SELECT COUNT(*) FROM transition WHERE activity_type='doing' AND activity_id=%s", (i,))[0][0] == 0


def test_site_hold_fails_the_whole_call_off_edge(cn) -> None:
    desk, did = _desk(cn, "s7")
    holds = [_hold(cn, did, f"d1099res-s7-{i}") for i in range(2)]
    with _without_edge(cn, ("hold", "held", "free", "hold_drop")):
        with pytest.raises(Exception) as ei:
            call(cn, "mill_hold_free_transition", [did, did])
        assert _unknown(ei.value)
        cn.rollback()
    for h in holds:
        assert _q(cn, "SELECT COUNT(*) FROM transition WHERE activity_type='hold' AND activity_id=%s", (h,))[0][0] == 0


# Partial batches.

def test_sent_takes_the_good_rows_counts_the_bad_one_and_reports_it(cn) -> None:
    desk, did = _desk(cn, "p1")
    good1, bad, good2 = _wake(cn, desk, 11001), _wake(cn, desk, 11002), _wake(cn, desk, 11003)
    _x(cn, "UPDATE wake SET state=%s WHERE id=%s", (BAD, bad))
    rows = call(cn, "cmd_push_sent", [did, json.dumps([good2, bad, good1])])
    cn.commit()
    assert (int(rows[0]["sent"]), int(rows[0]["refused"])) == (2, 1)
    assert _state(cn, good1) == "taken" and _state(cn, good2) == "taken" and _state(cn, bad) == BAD
    assert _reasons(cn, bad) == ["wake_queue"], "the refused row wrote no transition"
    assert _reasons(cn, good1)[-1] == _reasons(cn, good2)[-1] == "wake_deliver"
    # the ids are taken in ascending order, whatever order the caller listed them
    last = [int(r[0]) for r in _q(cn, "SELECT id FROM transition WHERE reason='wake_deliver' AND activity_id IN (%s,%s) ORDER BY id", (good1, good2))]
    assert [int(r[0]) for r in _q(cn, "SELECT activity_id FROM transition WHERE id IN (%s,%s) ORDER BY id", tuple(last))] == [good1, good2]


def test_ack_logs_the_refused_count_for_the_wall_counter(cn, tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("MILL_HOME", str(tmp_path))
    desk, _ = _desk(cn, "p2")
    good, bad = _wake(cn, desk, 11011), _wake(cn, desk, 11012)
    _x(cn, "UPDATE wake SET state=%s WHERE id=%s", (BAD, bad))
    assert rec_push.ack(cn, desk, [good, bad]) == 1
    cn.commit()
    from agent_coord.config import mill_home
    from agent_coord.server.score_tick import KPI_EDGE_REFUSED, measure
    from datetime import datetime, timedelta, timezone
    log = (mill_home() / "mill-backchannel.log").read_text(encoding="utf-8")
    assert "transition refused proc=cmd_push_sent n=1" in log
    got = measure(dest=mill_home(), window_s=3600, now=datetime.now(timezone.utc) + timedelta(seconds=5))
    assert got[KPI_EDGE_REFUSED] >= 1


def test_take_hands_over_only_the_rows_it_took(cn) -> None:
    desk, _ = _desk(cn, "p3")
    good1, bad, good2 = _wake(cn, desk, 11021), _wake(cn, desk, 11022), _wake(cn, desk, 11023)
    _x(cn, "UPDATE wake SET state=%s WHERE id=%s", (BAD, bad))
    items = rec_push.take(cn, desk)
    cn.commit()
    assert [i.get("id") for i in items] == [11021, 11023], "the skipped row is not in the result"
    assert [i["outcome"] for i in items] == ["queued", "queued"], "the state it had when handed over"
    assert _state(cn, good1) == "taken" and _state(cn, good2) == "taken" and _state(cn, bad) == BAD
    assert _refused(cn) == 1
    # With only the bad row left every row is refused: the call fails loudly, the row stays.
    with pytest.raises(Exception) as ei:
        rec_push.take(cn, desk)
    assert _unknown(ei.value)
    cn.rollback()
    assert _state(cn, bad) == BAD


def test_mail_delete_takes_the_good_wake_and_counts_the_bad_one(cn) -> None:
    desk, did = _desk(cn, "p4")
    other, _ = _desk(cn, "p4b")
    good = _wake(cn, desk, 11031)
    bad = _wake(cn, other, 11031)
    _x(cn, "UPDATE wake SET state=%s WHERE id=%s", (BAD, bad))
    call(cn, "mill_mail_delete", [11031, desk])
    cn.commit()
    assert _refused(cn) == 1
    assert _state(cn, good) == "taken"
    assert _reasons(cn, good)[-1] == "wake_deliver"
    assert _state(cn, bad) == BAD, "the refused wake stays as it was"
    assert _reasons(cn, bad) == ["wake_queue"]


def test_expire_rolls_up_the_good_rows_and_keeps_the_refused_one(cn) -> None:
    desk, _ = _desk(cn, "p5")
    good, bad = _wake(cn, desk, 11041), _wake(cn, desk, 11042, kind="hint")
    _x(cn, "UPDATE wake SET created = CURRENT_TIMESTAMP(6) - INTERVAL 8 DAY WHERE id IN (%s,%s)", (good, bad))
    _x(cn, "UPDATE wake SET state=%s WHERE id=%s", (BAD, bad))
    out = rec_push.expire(cn)
    cn.commit()
    assert _state(cn, good) == "", "the good row was rolled up (deleted) and logged expired first"
    assert _state(cn, bad) == BAD, "the refused row stays"
    assert out["refused"] == 1
    assert _q(cn, "SELECT reason FROM transition WHERE activity_type='wake' AND activity_id=%s ORDER BY id DESC LIMIT 1", (good,))[0][0] == "wake_expire"
    assert out["deleted"] >= 1


def _doing(cn, desk_id: int, join_key: str | None = None) -> int:
    """A live doing row (no terminal transition) and its activity row."""
    cur = cn.cursor()
    try:
        cur.execute("INSERT INTO doing (desk_id) VALUES (%s)", (desk_id,))
        aid = cur.lastrowid
        cur.execute(
            "INSERT INTO activity (type, id, desk_id, roster_id, act)"
            " VALUES ('doing', %s, %s, (SELECT id FROM name WHERE type='roster' AND name=%s AND deleted IS NULL), 'task')",
            (aid, desk_id, ROSTER),
        )
        if join_key:
            cur.execute(
                "INSERT INTO transition (activity_type, activity_id, from_state, to_state, reason, desk_id, role, join_key)"
                " VALUES ('doing', %s, 'idle', 'active', 'tw_start', %s, 'actor', %s)",
                (aid, desk_id, join_key),
            )
    finally:
        cur.close()
    cn.commit()
    return int(aid)


def test_doing_clear_keeps_each_rows_own_join_key_and_meta(cn) -> None:
    desk, did = _desk(cn, "p6")
    keyed = _doing(cn, did, join_key=f"task:{desk}:recipe")
    plain = _doing(cn, did)  # no task: key; must not inherit the keyed row's
    call(cn, "mill_doing_clear_live", [did, did, "reset"])
    cn.commit()
    rows = {
        int(r[0]): (r[1], r[2])
        for r in _q(cn, "SELECT activity_id, join_key, meta FROM transition WHERE activity_type='doing' AND reason='clear' AND activity_id IN (%s,%s)", (keyed, plain))
    }
    assert rows[keyed][0] == f"task:{desk}:recipe"
    assert rows[plain][0] is None, "v_jk is reset for each row"
    meta = json.loads(rows[plain][1])
    assert meta["cause"] == "reset" and int(meta["by"]) == did
    ids = [int(r[0]) for r in _q(cn, "SELECT activity_id FROM transition WHERE activity_type='doing' AND reason='clear' AND activity_id IN (%s,%s) ORDER BY id", (keyed, plain))]
    assert ids == sorted(ids)


def _hold(cn, desk_id: int, res: str) -> int:
    seed_names(cn, (res, "res"))
    cn.commit()
    rid = int(_q(cn, "SELECT id FROM name WHERE type='res' AND name=%s AND deleted IS NULL", (res,))[0][0])
    cur = cn.cursor()
    try:
        cur.execute("INSERT INTO hold (desk_id, resource_id) VALUES (%s, %s)", (desk_id, rid))
        hid = cur.lastrowid
        cur.execute(
            "INSERT INTO activity (type, id, desk_id, roster_id, act) VALUES ('hold', %s, %s, 1, 'hold')",
            (hid, desk_id),
        )
    finally:
        cur.close()
    cn.commit()
    return int(hid)


@pytest.mark.parametrize("forced", [False, True])
def test_hold_free_writes_join_key_meta_and_reason(cn, forced) -> None:
    desk, did = _desk(cn, f"p7{int(forced)}")
    by_desk, by = _desk(cn, "p7by")
    holds = [_hold(cn, did, f"d1099res-p7{int(forced)}-{i}") for i in range(2)]
    call(cn, "mill_hold_free_transition", [did, by if forced else did])
    cn.commit()
    for h in holds:
        row = _q(cn, "SELECT reason, join_key, meta, desk_id FROM transition WHERE activity_type='hold' AND activity_id=%s", (h,))[0]
        assert row[0] == ("hold_force" if forced else "hold_drop")
        assert row[1] == f"hold:{h}:{did}"
        assert (json.loads(row[2])["by"] == by) if forced else (row[2] is None)
        assert int(row[3]) == did
    ids = [int(r[0]) for r in _q(cn, "SELECT activity_id FROM transition WHERE activity_type='hold' AND activity_id IN (%s,%s) ORDER BY id", tuple(holds))]
    assert ids == sorted(ids)


@pytest.mark.parametrize("proc", ["mill_push_take", "cmd_push_sent"])
def test_every_row_refused_still_logs_the_count(cn, tmp_path, monkeypatch, proc) -> None:
    # The SIGNAL for an all-refused batch must not lose the count the Wall reads.
    monkeypatch.setenv("MILL_HOME", str(tmp_path))
    desk, _ = _desk(cn, f"p8{proc[-4:]}")
    bad = _wake(cn, desk, 11051)
    _x(cn, "UPDATE wake SET state=%s WHERE id=%s", (BAD, bad))
    with pytest.raises(Exception) as ei:
        if proc == "mill_push_take":
            rec_push.take(cn, desk)
        else:
            rec_push.ack(cn, desk, [bad])
    assert _unknown(ei.value)
    cn.rollback()
    from agent_coord.config import mill_home
    log = (mill_home() / "mill-backchannel.log").read_text(encoding="utf-8")
    assert f"transition refused proc={proc} n=1" in log


def test_expire_summary_counts_only_the_rows_it_rolled_up(cn) -> None:
    desk, did = _desk(cn, "p9")
    good, bad = _wake(cn, desk, 11061), _wake(cn, desk, 11062, kind="hint")
    _x(cn, "UPDATE wake SET created = CURRENT_TIMESTAMP(6) - INTERVAL 8 DAY WHERE id IN (%s,%s)", (good, bad))
    _x(cn, "UPDATE wake SET state=%s WHERE id=%s", (BAD, bad))
    for _ in range(2):  # the refused row stays; a second run must not count it either
        rec_push.expire(cn)
        cn.commit()
    rows = _q(cn, "SELECT payload FROM wake WHERE desk_id=%s AND cause='expired' AND state <> 'taken'", (did,))
    assert len(rows) == 1
    payload = json.loads(rows[0][0])
    assert (int(payload["mail"]), int(payload["hint"])) == (1, 0), payload
    assert _state(cn, bad) == BAD
