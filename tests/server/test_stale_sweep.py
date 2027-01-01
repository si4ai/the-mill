"""Unit, race-guard (SPIN S90-S95), doc-agreement, and CLI tests for stale sweep."""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

from agent_coord.__main__ import _build_parser
from agent_coord.server.records import stale_sweep

ROOT = Path(__file__).resolve().parents[2]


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


def _callback_tx(_cn, run):
    return run()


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
            "claimed_at": now - timedelta(days=11),
            "recent_tw_at": None,
        },
        {
            "id": 102,
            "roster": "the-mill",
            "need": "active-tw-card",
            "volunteer_id": 12,
            "volunteer": "builder",
            "updated": now - timedelta(days=9),
            "claimed_at": now - timedelta(days=10),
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
            "key_hash": "a" * 64,
        },
        {
            "id": 52,
            "name": "online-lock",
            "holder_id": 22,
            "holder": "validator",
            "since": now - timedelta(days=20),
            "key_hash": "b" * 64,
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
    old_card_ts = now - timedelta(days=9)
    old_claim_ts = now - timedelta(days=10)
    old_hold_ts = now - timedelta(days=12)
    kh_a = "a" * 64
    kh_b = "b" * 64

    cn = _FakeConn(
        [
            [{"now": now}],  # _utcnow
            # Claim #101: seat lock, todo lock (still idle, unchanged), tw_start check (none)
            [{"id": 1}],
            [{"status": "claimed", "assigned_id": 12, "updated": old_card_ts, "claimed_at": old_claim_ts, "is_idle": 1}],
            [],
            # _pick_sweep_actor
            [{"name": "admin-desk"}],
            # Hold #51 (offline): seat lock (disconnected), hold lock (unchanged, idle)
            [{"desk_id": 21, "time_connect": now - timedelta(days=13), "time_disconnect": now - timedelta(days=12)}],
            [{"desk_id": 21, "since": old_hold_ts, "is_idle": 1, "key_hash": kh_a}],
            # Hold #52 (reconnected): seat lock (connected -> skip before hold lock)
            [{"desk_id": 22, "time_connect": now - timedelta(minutes=1), "time_disconnect": now - timedelta(days=15)}],
        ]
    )
    fake_claims = [
        {
            "id": 101,
            "roster": "Office",
            "need": "n1",
            "volunteer_id": 12,
            "volunteer": "builder",
            "updated": stale_sweep._utc_iso(old_card_ts),
            "claimed_at": stale_sweep._utc_iso(old_claim_ts),
            "idle_days": 9.0,
            "_guard": {"updated": stale_sweep._ts_key(old_card_ts), "claimed_at": stale_sweep._ts_key(old_claim_ts)},
        }
    ]
    fake_holds = [
        {
            "id": 51,
            "name": "lock-a",
            "holder_id": 21,
            "holder": "auditor",
            "since": stale_sweep._utc_iso(old_hold_ts),
            "idle_days": 12.0,
            "connected": False,
            "_guard": {"since": stale_sweep._ts_key(old_hold_ts), "key_hash": kh_a},
        },
        {
            "id": 52,
            "name": "lock-b",
            "holder_id": 22,
            "holder": "validator",
            "since": stale_sweep._utc_iso(now - timedelta(days=15)),
            "idle_days": 15.0,
            "connected": False,
            "_guard": {"since": stale_sweep._ts_key(now - timedelta(days=15)), "key_hash": kh_b},
        },
    ]

    with (
        patch.object(stale_sweep, "find_stale_claims", return_value=fake_claims),
        patch.object(stale_sweep, "find_stale_holds", return_value=fake_holds),
        patch("agent_coord.server.records.db.request_tx", side_effect=_callback_tx),
        patch("agent_coord.server.records.db.call") as mock_call,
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
    assert "_guard" not in res["claims"][0]
    assert "_guard" not in res["holds"][0]
    mock_call.assert_called_once_with(cn, "cmd_unclaim", [12, 101])
    mock_drop.assert_called_once_with(cn, 51, "admin-desk", expect="auditor")


def test_hold_sweep_s90_skips_when_holder_reconnects_in_release_tx() -> None:
    """SPIN S90: holder reconnects after scan; seat FOR UPDATE inside release tx skips."""
    now = datetime(2027, 1, 1, 12, 0, 0)
    old_hold_ts = now - timedelta(days=12)
    kh = "c" * 64
    cn = _FakeConn(
        [
            [{"now": now}],
            [{"name": "admin-desk"}],
            # holder seat is now connected (time_disconnect is None)
            [{"desk_id": 21, "time_connect": now, "time_disconnect": None}],
        ]
    )
    fake_holds = [
        {
            "id": 61,
            "name": "lock-s90",
            "holder_id": 21,
            "holder": "auditor",
            "since": stale_sweep._utc_iso(old_hold_ts),
            "idle_days": 12.0,
            "connected": False,
            "_guard": {"since": stale_sweep._ts_key(old_hold_ts), "key_hash": kh},
        }
    ]

    with (
        patch.object(stale_sweep, "find_stale_claims", return_value=[]),
        patch.object(stale_sweep, "find_stale_holds", return_value=fake_holds),
        patch("agent_coord.server.records.db.request_tx", side_effect=_callback_tx),
        patch("agent_coord.server.records.hold.delete_other") as mock_drop,
    ):
        res = stale_sweep.sweep_stale_claims_and_holds(cn, idle_days=7, dry_run=False)

    assert res["ok"] is True
    assert res["cleared_holds"] == 0
    assert res["skipped"] == [{"kind": "hold", "id": 61, "reason": "holder connected"}]
    mock_drop.assert_not_called()
    assert any("FOR UPDATE" in sql and "FROM seat" in sql for sql, _ in cn.cur.calls)


def test_hold_sweep_s91_s92_skips_when_same_holder_retakes_fresh_hold() -> None:
    """SPIN S91/S92: first sweep frees hold, same desk retakes; second sweep skips."""
    now = datetime(2027, 1, 1, 12, 0, 0)
    old_hold_ts = now - timedelta(days=12)
    fresh_hold_ts = now - timedelta(seconds=2)
    kh_old = "d" * 64
    kh_new = "e" * 64
    cn = _FakeConn(
        [
            [{"now": now}],
            [{"name": "admin-desk"}],
            # holder seat disconnected again, but hold row now has fresh grant + new key hash
            [{"desk_id": 21, "time_connect": now - timedelta(seconds=5), "time_disconnect": now - timedelta(seconds=1)}],
            [{"desk_id": 21, "since": fresh_hold_ts, "is_idle": 0, "key_hash": kh_new}],
        ]
    )
    fake_holds = [
        {
            "id": 62,
            "name": "lock-s91",
            "holder_id": 21,
            "holder": "auditor",
            "since": stale_sweep._utc_iso(old_hold_ts),
            "idle_days": 12.0,
            "connected": False,
            "_guard": {"since": stale_sweep._ts_key(old_hold_ts), "key_hash": kh_old},
        }
    ]

    with (
        patch.object(stale_sweep, "find_stale_claims", return_value=[]),
        patch.object(stale_sweep, "find_stale_holds", return_value=fake_holds),
        patch("agent_coord.server.records.db.request_tx", side_effect=_callback_tx),
        patch("agent_coord.server.records.hold.delete_other") as mock_drop,
    ):
        res = stale_sweep.sweep_stale_claims_and_holds(cn, idle_days=7, dry_run=False)

    assert res["ok"] is True
    assert res["cleared_holds"] == 0
    assert res["skipped"] == [{"kind": "hold", "id": 62, "reason": "hold grant changed"}]
    mock_drop.assert_not_called()
    assert any("FOR UPDATE" in sql and "FROM hold" in sql for sql, _ in cn.cur.calls)


def test_claim_sweep_s94_skips_when_card_updated_or_tw_start_after_scan() -> None:
    """SPIN S94: volunteer updates card or starts tw after scan; conditional unclaim skips."""
    now = datetime(2027, 1, 1, 12, 0, 0)
    old_ts = now - timedelta(days=9)
    old_claim = now - timedelta(days=10)
    cn = _FakeConn(
        [
            [{"now": now}],
            # Card #201: updated after scan
            [{"id": 1}],
            [{"status": "claimed", "assigned_id": 12, "updated": now - timedelta(seconds=5), "claimed_at": old_claim, "is_idle": 0}],
            # Card #202: todo row still idle, but tw_start landed after scan
            [{"id": 1}],
            [{"status": "claimed", "assigned_id": 12, "updated": old_ts, "claimed_at": old_claim, "is_idle": 1}],
            [{"hit": 1}],
        ]
    )
    fake_claims = [
        {
            "id": 201,
            "roster": "Office",
            "need": "updated-after-scan",
            "volunteer_id": 12,
            "volunteer": "builder",
            "updated": stale_sweep._utc_iso(old_ts),
            "claimed_at": stale_sweep._utc_iso(old_claim),
            "idle_days": 9.0,
            "_guard": {"updated": stale_sweep._ts_key(old_ts), "claimed_at": stale_sweep._ts_key(old_claim)},
        },
        {
            "id": 202,
            "roster": "Office",
            "need": "tw-started-after-scan",
            "volunteer_id": 12,
            "volunteer": "builder",
            "updated": stale_sweep._utc_iso(old_ts),
            "claimed_at": stale_sweep._utc_iso(old_claim),
            "idle_days": 9.0,
            "_guard": {"updated": stale_sweep._ts_key(old_ts), "claimed_at": stale_sweep._ts_key(old_claim)},
        },
    ]

    with (
        patch.object(stale_sweep, "find_stale_claims", return_value=fake_claims),
        patch.object(stale_sweep, "find_stale_holds", return_value=[]),
        patch("agent_coord.server.records.db.request_tx", side_effect=_callback_tx),
        patch("agent_coord.server.records.db.call") as mock_call,
    ):
        res = stale_sweep.sweep_stale_claims_and_holds(cn, idle_days=7, dry_run=False)

    assert res["ok"] is True
    assert res["cleared_claims"] == 0
    assert res["skipped"] == [
        {"kind": "claim", "id": 201, "reason": "card updated"},
        {"kind": "claim", "id": 202, "reason": "recent tw_start"},
    ]
    mock_call.assert_not_called()


def test_claim_sweep_s95_skips_when_taken_over_and_taken_back_by_same_volunteer() -> None:
    """SPIN S95: card taken over by another desk then taken back by scanned volunteer; skip."""
    now = datetime(2027, 1, 1, 12, 0, 0)
    old_ts = now - timedelta(days=9)
    old_claim = now - timedelta(days=10)
    new_claim = now - timedelta(seconds=1)
    cn = _FakeConn(
        [
            [{"now": now}],
            [{"id": 1}],
            # Same volunteer_id=12, even if updated somehow matched, claimed_at changed
            [{"status": "claimed", "assigned_id": 12, "updated": old_ts, "claimed_at": new_claim, "is_idle": 1}],
        ]
    )
    fake_claims = [
        {
            "id": 203,
            "roster": "Office",
            "need": "takeover-back",
            "volunteer_id": 12,
            "volunteer": "builder",
            "updated": stale_sweep._utc_iso(old_ts),
            "claimed_at": stale_sweep._utc_iso(old_claim),
            "idle_days": 9.0,
            "_guard": {"updated": stale_sweep._ts_key(old_ts), "claimed_at": stale_sweep._ts_key(old_claim)},
        }
    ]

    with (
        patch.object(stale_sweep, "find_stale_claims", return_value=fake_claims),
        patch.object(stale_sweep, "find_stale_holds", return_value=[]),
        patch("agent_coord.server.records.db.request_tx", side_effect=_callback_tx),
        patch("agent_coord.server.records.db.call") as mock_call,
    ):
        res = stale_sweep.sweep_stale_claims_and_holds(cn, idle_days=7, dry_run=False)

    assert res["ok"] is True
    assert res["cleared_claims"] == 0
    assert res["skipped"] == [{"kind": "claim", "id": 203, "reason": "claim changed"}]
    mock_call.assert_not_called()


def test_protocol_docs_and_sql_agree_with_stale_sweep() -> None:
    """Card #1731: active protocol docs and sp_hold.sql agree with stale_sweep behavior."""
    checked_paths = [
        ROOT / "docs/protocol/state-instrumentation.md",
        ROOT / "docs/protocol/activity-states.md",
        ROOT / "docs/protocol/commands.md",
        ROOT / "docs/protocol/hints.md",
        ROOT / "agent_coord/server/sql/sp_hold.sql",
    ]
    forbidden = (
        "holds do not expire",
        "a hold does not expire",
        "the row never expires",
        "holding it again refreshes your hold",
    )
    for path in checked_paths:
        low = path.read_text(encoding="utf-8").lower()
        for phrase in forbidden:
            assert phrase not in low, f"{path.relative_to(ROOT)} still contains stale phrase: {phrase!r}"

    for doc_rel in ("docs/protocol/activity-states.md", "docs/protocol/commands.md", "docs/protocol/cli-desk.md"):
        text = (ROOT / doc_rel).read_text(encoding="utf-8")
        assert "sweep-stale" in text, f"{doc_rel} must document mill sweep-stale"
        assert "--dry-run" in text, f"{doc_rel} must document --dry-run"
        assert ">=" in text, f"{doc_rel} must document >= threshold"
        assert "7" in text, f"{doc_rel} must document 7-day default"
    act_text = (ROOT / "docs/protocol/activity-states.md").read_text(encoding="utf-8").lower()
    assert "outlive" in act_text, "activity-states.md must state holds still outlive one connect"


def test_transition_labels_beside_cmd_claim_and_cmd_unclaim_match_protocol_table() -> None:
    """Card #1732: T-id labels cited beside cmd_claim/cmd_unclaim match activity-states.md."""
    table_text = (ROOT / "docs/protocol/activity-states.md").read_text(encoding="utf-8")
    expected: dict[str, str] = {}
    for line in table_text.splitlines():
        m = re.match(r"^\|\s*(T\d+)\s*\|.*`(cmd_(?:un)?claim)`", line)
        if m:
            expected[m.group(2)] = m.group(1)
    assert expected == {"cmd_claim": "T4", "cmd_unclaim": "T7"}, f"unexpected protocol table mapping: {expected}"

    cite_re = re.compile(r"\b(cmd_(?:un)?claim)\b[^\n]{0,40}?\b(T\d+)\b")
    roots = [ROOT / "agent_coord", ROOT / "docs/protocol"]
    for base in roots:
        for path in base.rglob("*"):
            if not path.is_file() or path.suffix not in {".py", ".md", ".sql"}:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            for lineno, line in enumerate(text.splitlines(), 1):
                for m in cite_re.finditer(line):
                    fn, tid = m.group(1), m.group(2)
                    assert tid == expected[fn], (
                        f"{path.relative_to(ROOT)}:{lineno} cites {fn} as {tid}; "
                        f"docs/protocol/activity-states.md defines {fn} as {expected[fn]}"
                    )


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
