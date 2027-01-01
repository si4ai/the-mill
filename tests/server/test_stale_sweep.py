"""Unit and CLI tests for deterministic stale claims & offline holds sweep."""
from __future__ import annotations

from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

from agent_coord.__main__ import _build_parser
from agent_coord.server.records import stale_sweep


class _FakeCursor:
    def __init__(self, rows_seq: list[list[dict]]) -> None:
        self._rows_seq = list(rows_seq)
        self.calls: list[tuple[str, tuple]] = []

    def execute(self, sql: str, args: tuple = ()) -> None:
        self.calls.append((sql, args))

    def fetchall(self) -> list[dict]:
        return self._rows_seq.pop(0) if self._rows_seq else []

    def fetchone(self) -> dict | None:
        rows = self._rows_seq.pop(0) if self._rows_seq else []
        return rows[0] if rows else None

    def close(self) -> None:
        pass


class _FakeConn:
    def __init__(self, rows_seq: list[list[dict]]) -> None:
        self.cur = _FakeCursor(rows_seq)
        self.commits = 0

    def cursor(self, dictionary: bool = False) -> _FakeCursor:
        return self.cur

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        pass


def test_find_stale_claims_filters_recent_tw_and_orders_deterministically() -> None:
    now = datetime(2027, 1, 1, 12, 0, 0)
    rows = [
        {
            "id": 101,
            "roster": "the-mill",
            "need": "old-card",
            "volunteer_id": 12,
            "volunteer": "builder",
            "updated": now - timedelta(days=10),
            "recent_tw_at": None,
        },
        {
            "id": 102,
            "roster": "the-mill",
            "need": "active-tw-card",
            "volunteer_id": 12,
            "volunteer": "builder",
            "updated": now - timedelta(days=9),
            "recent_tw_at": now - timedelta(days=1),
        },
    ]
    cn = _FakeConn([rows])

    found = stale_sweep.find_stale_claims(cn, idle_days=7, now=now)

    assert len(found) == 1
    assert found[0]["id"] == 101
    assert found[0]["volunteer"] == "builder"
    assert found[0]["idle_days"] == 10.0
    assert "ORDER BY t.updated ASC, t.id ASC" in cn.cur.calls[0][0]


def test_find_stale_holds_skips_connected_desks() -> None:
    now = datetime(2027, 1, 1, 12, 0, 0)
    rows = [
        {
            "id": 51,
            "name": "offline-lock",
            "holder_id": 21,
            "holder": "auditor",
            "since": now - timedelta(days=14),
        },
        {
            "id": 52,
            "name": "online-lock",
            "holder_id": 22,
            "holder": "validator",
            "since": now - timedelta(days=20),
        },
    ]
    cn = _FakeConn([rows])

    def _connected(_cn, desk: str) -> bool:
        return desk == "validator"

    with patch("agent_coord.server.records.hold.seat_connected", side_effect=_connected):
        found = stale_sweep.find_stale_holds(cn, idle_days=7, now=now)

    assert len(found) == 1
    assert found[0]["id"] == 51
    assert found[0]["holder"] == "auditor"
    assert found[0]["connected"] is False
    assert found[0]["idle_days"] == 14.0


def test_sweep_dry_run_previews_without_mutating() -> None:
    now = datetime(2027, 1, 1, 12, 0, 0)
    cn = _FakeConn([[{"now": now}]])
    fake_claims = [{"id": 101, "roster": "Office", "need": "n1", "volunteer_id": 12, "volunteer": "builder", "idle_days": 9.0}]
    fake_holds = [{"id": 51, "name": "lock-a", "holder_id": 21, "holder": "auditor", "idle_days": 12.0, "connected": False}]

    with (
        patch.object(stale_sweep, "find_stale_claims", return_value=fake_claims),
        patch.object(stale_sweep, "find_stale_holds", return_value=fake_holds),
        patch("agent_coord.server.records.db.call") as mock_call,
        patch("agent_coord.server.records.hold.delete_other") as mock_drop,
    ):
        res = stale_sweep.sweep_stale_claims_and_holds(cn, idle_days=7, dry_run=True)

    assert res["ok"] is True
    assert res["dry_run"] is True
    assert res["cleared_claims"] == 0
    assert res["cleared_holds"] == 0
    assert len(res["claims"]) == 1
    assert len(res["holds"]) == 1
    assert cn.commits == 0
    mock_call.assert_not_called()
    mock_drop.assert_not_called()


def test_sweep_live_clears_claims_and_offline_holds_and_skips_reconnected() -> None:
    now = datetime(2027, 1, 1, 12, 0, 0)
    cn = _FakeConn([[{"now": now}], [{"name": "admin-desk"}]])
    fake_claims = [{"id": 101, "roster": "Office", "need": "n1", "volunteer_id": 12, "volunteer": "builder", "idle_days": 9.0}]
    fake_holds = [
        {"id": 51, "name": "lock-a", "holder_id": 21, "holder": "auditor", "idle_days": 12.0, "connected": False},
        {"id": 52, "name": "lock-b", "holder_id": 22, "holder": "validator", "idle_days": 15.0, "connected": False},
    ]

    class _DummyTx:
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False

    with (
        patch.object(stale_sweep, "find_stale_claims", return_value=fake_claims),
        patch.object(stale_sweep, "find_stale_holds", return_value=fake_holds),
        patch("agent_coord.server.records.db.request_tx", return_value=_DummyTx()),
        patch("agent_coord.server.records.db.call") as mock_call,
        patch("agent_coord.server.records.hold.seat_connected", side_effect=lambda _cn, d: d == "validator"),
        patch("agent_coord.server.records.hold.delete_other", return_value=[{"ok": 1, "op": "released"}]) as mock_drop,
    ):
        res = stale_sweep.sweep_stale_claims_and_holds(cn, idle_days=7, dry_run=False)

    assert res["ok"] is True
    assert res["dry_run"] is False
    assert res["cleared_claims"] == 1
    assert res["cleared_holds"] == 1
    assert len(res["skipped"]) == 1
    assert res["skipped"][0]["id"] == 52
    assert res["skipped"][0]["reason"] == "holder connected"
    mock_call.assert_called_once_with(cn, "cmd_unclaim", [12, 101])
    mock_drop.assert_called_once_with(cn, 51, "admin-desk", expect="auditor")


def test_sweep_stale_cli_parser_defaults_and_flags() -> None:
    parser = _build_parser()
    args = parser.parse_args(["sweep-stale", "--days", "14", "--dry-run", "--actor", "builder"])
    assert args.cmd == "sweep-stale"
    assert args.days == 14
    assert args.dry_run is True
    assert args.actor == "builder"


def test_sweep_stale_cli_dispatch_calls_sweep_with_dry_run() -> None:
    from agent_coord.cli import dispatch_wall_score

    parser = _build_parser()
    args = parser.parse_args(["sweep-stale", "--dry-run", "--days", "7"])
    fake_cn = MagicMock()
    printed: list[dict] = []

    with (
        patch("agent_coord.server.records.connect", return_value=fake_cn),
        patch(
            "agent_coord.server.records.stale_sweep.sweep_stale_claims_and_holds",
            return_value={"ok": True, "dry_run": True, "claims": [], "holds": [], "cleared_claims": 0, "cleared_holds": 0},
        ) as mock_sweep,
        patch.object(dispatch_wall_score, "_cli") as mock_cli,
    ):
        mock_cli.return_value._print.side_effect = printed.append
        rc = dispatch_wall_score.run_wall_score(args, parser)

    assert rc == 0
    mock_sweep.assert_called_once_with(fake_cn, idle_days=7, dry_run=True, actor="")
    fake_cn.close.assert_called_once()
    assert printed and printed[0]["dry_run"] is True
