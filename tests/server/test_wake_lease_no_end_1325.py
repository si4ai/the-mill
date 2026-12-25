"""Card 1325: wake leases that lapse across a wall restart still record W12 expired."""
from __future__ import annotations

import pytest

from agent_coord.server import wake, wake_lease
from agent_coord.server.records import name as rec_name


class _FakeCur:
    def __init__(self, rows):
        self._rows = list(rows)
        self.executed: list[tuple[str, tuple]] = []

    def execute(self, sql: str, params=()):
        self.executed.append((sql, tuple(params)))

    def fetchall(self):
        return list(self._rows)

    def close(self):
        return None


class _FakeCn:
    def __init__(self, rows):
        self._rows = rows

    def cursor(self):
        return _FakeCur(self._rows)


def test_expire_lapsed_unit_records_w12_and_skips_live_tokens(monkeypatch) -> None:
    cn = _FakeCn([("lease:dead-tok-1", 1200.0), ("lease:live-tok-2", 950.0)])
    ended: list[tuple[str, str, dict]] = []

    def fake_record_end(_cn, token: str, end: str, meta=None, **_kw):
        ended.append((token, end, dict(meta or {})))
        return True

    monkeypatch.setattr(wake_lease, "record_end", fake_record_end)
    monkeypatch.setattr("agent_coord.server.mail_activity.desk_id_for", lambda _cn, _d: 7)

    closed = wake_lease.expire_lapsed(
        cn, "builder", max_age_s=900.0, skip_tokens={"live-tok-2"},
    )
    assert closed == 1
    assert ended == [("dead-tok-1", "expired", {"late_s": 300})]


@pytest.mark.sql
def test_dropped_gate_memory_between_ring_and_lapse_records_one_w12(cn, monkeypatch) -> None:
    desk = "w1325d"
    rec_name.ensure_desk(cn, desk)
    # Create a wake anchor row for the desk.
    cur = cn.cursor()
    try:
        cur.execute("SELECT id FROM name WHERE type='desk' AND name=%s", (desk,))
        did = int(cur.fetchone()[0])
        cur.execute(
            "INSERT INTO wake (desk_id, kind, item_id, state) VALUES (%s, 'mail', 1, 'taken')",
            (did,),
        )
        wid = int(cur.lastrowid)
        cur.execute(
            "INSERT INTO activity (type, id, desk_id, roster_id, act) VALUES ('wake', %s, %s, 1, 'ring')",
            (wid, did),
        )
        cn.commit()
    finally:
        cur.close()

    token = "tok1325restart01"
    wake_lease.record_ring(cn, desk, token, wid)
    # Backdate the ring transition past lease_s() and wipe wall memory (_GATE/_EPOCH/_LAPSED).
    cur = cn.cursor()
    try:
        cur.execute(
            "UPDATE transition SET at = UTC_TIMESTAMP(6) - INTERVAL 2000 SECOND"
            " WHERE join_key = %s AND activity_type = 'wake' AND to_state = 'lease_live'",
            (wake_lease.join_key(token),),
        )
        cn.commit()
    finally:
        cur.close()

    with wake._GATE_LOCK:
        wake._GATE.pop(desk, None)
        wake._EPOCH.pop(desk, None)
        wake._UNTIL.pop(desk, None)
        wake._LAPSED.pop(desk, None)

    monkeypatch.setattr(wake, "WAKE_WINDOW_S", 900.0)
    closed = wake.expire_lapsed_leases(cn, desk)
    assert closed == 1
    # Running again is idempotent: exactly one W12 expired row.
    assert wake.expire_lapsed_leases(cn, desk) == 0

    row = wake_lease.ring_row(cn, token)
    assert row is not None
    assert row["end"] == "expired"
