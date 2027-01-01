"""Query-plan and bounded-scan tests for doing_errors (no schema/index changes)."""
from __future__ import annotations

from datetime import datetime, timedelta

from agent_coord.server.records import doing_errors


class _FakeCursor:
    def __init__(self, responses: list[list[dict]]) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[str, tuple]] = []

    def execute(self, sql: str, args: tuple = ()) -> None:
        self.calls.append((sql, args))

    def fetchall(self) -> list[dict]:
        return self._responses.pop(0) if self._responses else []

    def close(self) -> None:
        pass


class _FakeConn:
    def __init__(self, responses: list[list[dict]]) -> None:
        self.cur = _FakeCursor(responses)

    def cursor(self, dictionary: bool = False) -> _FakeCursor:
        return self.cur


def _run_row(run_id: int, start_at: datetime, *, end_reason: str = "tw_finished", ec=0, card=42) -> dict:
    return {
        "id": run_id,
        "start_at": start_at,
        "end_at": start_at + timedelta(seconds=1),
        "end_reason": end_reason,
        "ec": ec,
        "cause": None,
        "cmd": "pytest",
        "card": card,
    }


def test_runs_skips_unbounded_last_n_query_when_recent_window_has_enough_runs() -> None:
    now = datetime(2027, 1, 1, 12, 0, 0)
    recent = [_run_row(i + 1, now - timedelta(minutes=i + 1)) for i in range(doing_errors.LAST_N + 5)]
    cn = _FakeConn([recent])

    runs = doing_errors._runs(cn, desk_id=7, since=now - timedelta(days=30))

    assert len(cn.cur.calls) == 1
    assert len(runs) == doing_errors.LAST_N + 5
    assert sum(1 for r in runs if r["in_last"]) == doing_errors.LAST_N
    assert "USE INDEX (idx_type_id_at)" in cn.cur.calls[0][0]


def test_runs_falls_back_to_bounded_last_n_derived_query_when_recent_is_sparse() -> None:
    now = datetime(2027, 1, 1, 12, 0, 0)
    recent = [_run_row(2, now - timedelta(days=1))]
    older = [_run_row(2, now - timedelta(days=1)), _run_row(1, now - timedelta(days=45))]
    cn = _FakeConn([recent, older])

    runs = doing_errors._runs(cn, desk_id=7, since=now - timedelta(days=30))

    assert len(cn.cur.calls) == 2
    assert len(runs) == 2
    second_sql = cn.cur.calls[1][0]
    assert "USE INDEX (idx_desk_type_at)" in second_sql
    assert "USE INDEX (idx_type_id_at)" in second_sql
    assert "LIMIT %s" in second_sql


def test_exit_count_uses_bounded_last_n_query() -> None:
    now = datetime(2027, 1, 1, 12, 0, 0)
    rows = [
        _run_row(10, now - timedelta(seconds=10), end_reason="tw_failed", ec=1, card=99),
        _run_row(9, now - timedelta(seconds=30), end_reason="tw_failed", ec=1, card=99),
    ]
    cn = _FakeConn([[{"now": now}], rows])

    got = doing_errors.exit_count(cn, desk_id=7, doing_id=10)

    assert got is not None
    assert got["count"] == 2
    assert got["card"] == 99
    assert "USE INDEX (idx_desk_type_at)" in cn.cur.calls[1][0]
    assert "USE INDEX (idx_type_id_at)" in cn.cur.calls[1][0]
