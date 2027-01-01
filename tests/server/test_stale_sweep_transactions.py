"""live stale sweep through the real callback transaction and stored-procedure adapter."""
from __future__ import annotations

import copy
import inspect
from datetime import datetime, timedelta
from unittest.mock import patch

import pytest

from agent_coord.__main__ import _build_parser
from agent_coord.cli import dispatch_wall_score
from agent_coord.server.records import db, stale_sweep

NOW = datetime(2027, 1, 1, 12, 0, 0)


class _DB:
    def __init__(self) -> None:
        old = NOW - timedelta(days=10)
        fresh = NOW - timedelta(days=1)
        self.state = {
            "claims": {
                101: {"volunteer_id": 12, "volunteer": "builder", "updated": old, "claimed_at": old, "status": "claimed"},
                102: {"volunteer_id": 12, "volunteer": "builder", "updated": fresh, "claimed_at": fresh, "status": "claimed"},
                103: {"volunteer_id": 12, "volunteer": "builder", "updated": old, "claimed_at": old, "status": "claimed"},
            },
            "holds": {
                51: {"holder_id": 21, "holder": "auditor", "since": old, "key_hash": "a" * 64},
                52: {"holder_id": 21, "holder": "auditor", "since": fresh, "key_hash": "b" * 64},
                53: {"holder_id": 22, "holder": "validator", "since": old, "key_hash": "c" * 64},
                54: {"holder_id": 21, "holder": "auditor", "since": old, "key_hash": "d" * 64},
            },
        }
        self.committed = copy.deepcopy(self.state)
        self.active = False
        self.rollbacks = 0
        self.fail: set[tuple[str, int]] = set()
        self.closed = False

    def cursor(self, **kw):
        return _Cursor(self, bool(kw.get("dictionary")))

    def commit(self) -> None:
        self.committed = copy.deepcopy(self.state)
        self.active = False

    def rollback(self) -> None:
        self.state = copy.deepcopy(self.committed)
        self.active = False
        self.rollbacks += 1

    def close(self) -> None:
        self.closed = True


class _Cursor:
    def __init__(self, cn: _DB, dictionary: bool) -> None:
        self.cn = cn
        self.dictionary = dictionary
        self.rows: list[dict] = []
        self.columns: tuple[str, ...] = ()
        self.with_rows = False

    @property
    def column_names(self):
        return self.columns

    def _set(self, rows: list[dict]) -> None:
        self.rows = rows
        self.columns = tuple(rows[0]) if rows else ()
        self.with_rows = True

    def execute(self, sql: str, args: tuple = ()) -> None:
        cn = self.cn
        self.rows = []
        self.with_rows = False
        if sql.startswith("SET @mill_req_tx"):
            return
        if sql == "START TRANSACTION":
            cn.active = True
        elif sql.startswith("SELECT UTC_TIMESTAMP"):
            self._set([{"now": NOW}])
        elif "FROM seat WHERE desk_id = %s FOR UPDATE" in sql:
            self._set([{"id": args[0]}])
        elif "FROM todo t" in sql and "FOR UPDATE" in sql:
            days, card_id = args
            c = cn.state["claims"].get(card_id)
            cutoff = NOW - timedelta(days=days)
            if c:
                self._set([{
                    "status": c["status"],
                    "assigned_id": c["volunteer_id"] if c["status"] == "claimed" else None,
                    "updated": c["updated"],
                    "claimed_at": c["claimed_at"],
                    "is_idle": 1 if c["updated"] <= cutoff else 0,
                }])
            else:
                self._set([])
        elif sql.startswith("SELECT 1 AS hit FROM transition s"):
            self._set([])
        elif "FROM todo t" in sql:
            cutoff = NOW - timedelta(days=args[-1])
            self._set([
                {"id": i, "roster": "the-mill", "need": f"card-{i}", "volunteer_id": c["volunteer_id"],
                 "volunteer": c["volunteer"], "updated": c["updated"], "claimed_at": c["claimed_at"], "recent_tw_at": None}
                for i, c in cn.state["claims"].items()
                if c["status"] == "claimed" and c["updated"] <= cutoff
            ])
        elif "FROM hold h" in sql and "FOR UPDATE" in sql:
            days, hold_id = args
            h = cn.state["holds"].get(hold_id)
            cutoff = NOW - timedelta(days=days)
            if h:
                self._set([{
                    "desk_id": h["holder_id"] if h["holder"] else None,
                    "since": h["since"],
                    "is_idle": 1 if h["since"] <= cutoff else 0,
                    "key_hash": h["key_hash"],
                }])
            else:
                self._set([])
        elif "FROM hold h" in sql:
            cutoff = NOW - timedelta(days=args[0])
            self._set([
                {"id": i, "name": f"lock-{i}", **h}
                for i, h in cn.state["holds"].items()
                if h["holder"] and h["since"] <= cutoff
            ])
        elif "FROM seat j" in sql and "FOR UPDATE" in sql:
            holder_id = args[0]
            if holder_id == 22:
                self._set([{"desk_id": 22, "time_connect": NOW, "time_disconnect": None}])
            else:
                self._set([{"desk_id": holder_id, "time_connect": NOW - timedelta(days=11), "time_disconnect": NOW - timedelta(days=10)}])
        elif "FROM seat j" in sql:
            self._set([{"connected": 1}] if args[0] == "validator" else [])
        elif "FROM member m" in sql:
            self._set([{"name": "admin-desk"}])
        elif sql.startswith("CALL `cmd_unclaim`"):
            self._set(self.callproc("cmd_unclaim", args))
        elif sql.startswith("CALL `mill_hold_release_other`"):
            self._set(self.callproc("mill_hold_release_other", args))
        else:
            raise AssertionError(f"unexpected SQL: {sql}")

    def nextset(self):
        self.with_rows = False
        return False

    def callproc(self, name: str, args) -> list[dict]:
        cn = self.cn
        assert cn.active and db.in_request_tx(cn), "mutation must run inside request_tx"
        if name == "cmd_unclaim":
            volunteer, card = args
            c = cn.state["claims"][card]
            assert c["volunteer_id"] == volunteer
            c["status"] = "open"
            if ("claim", card) in cn.fail:
                raise RuntimeError("injected claim write failure")
            return [{"card": card, "status": "open"}]
        if name == "mill_hold_release_other":
            hold, actor, expect = args
            assert actor == "admin-desk"
            h = cn.state["holds"][hold]
            assert h["holder"] == expect
            h["holder"] = ""
            h["holder_id"] = None
            if ("hold", hold) in cn.fail:
                raise RuntimeError("injected hold write failure")
            return [{"id": hold, "ok": 1, "op": "released", "reason": ""}]
        raise AssertionError(name)

    def _row(self, row):
        return row if self.dictionary else tuple(row.values())

    def fetchall(self):
        rows, self.rows = self.rows, []
        return [self._row(r) for r in rows]

    def fetchone(self):
        return self._row(self.rows.pop(0)) if self.rows else None

    def close(self) -> None:
        pass


def _make(monkeypatch) -> _DB:
    monkeypatch.setattr(db, "_EXEC_CALL", True)
    return _DB()


def _cli(cn: _DB, argv: list[str]):
    printed = []
    parser = _build_parser()
    args = parser.parse_args(["sweep-stale", *argv])
    with (
        patch("agent_coord.server.records.connect", return_value=cn),
        patch.object(dispatch_wall_score, "_cli") as client,
    ):
        client.return_value._print.side_effect = printed.append
        client.return_value._print_err.side_effect = printed.append
        rc = dispatch_wall_score.run_wall_score(args, parser)
    return rc, printed


def test_live_sweep_commits_stale_claims_and_offline_holds(monkeypatch) -> None:
    cn = _make(monkeypatch)
    assert list(inspect.signature(db.request_tx).parameters) == ["cn", "run"]

    preview = stale_sweep.sweep_stale_claims_and_holds(cn, dry_run=True)
    assert preview["ok"] is True
    assert [c["id"] for c in preview["claims"]] == [101, 103]
    assert [h["id"] for h in preview["holds"]] == [51, 54]
    assert cn.committed == _DB().committed

    rc, printed = _cli(cn, [])

    assert rc == 0
    result = printed[0]
    assert result["ok"] is True
    assert result["cleared_claims"] == 2
    assert result["cleared_holds"] == 2
    assert result["skipped"] == []
    assert {i: c["status"] for i, c in cn.committed["claims"].items()} == {
        101: "open", 102: "claimed", 103: "open",
    }
    assert {i: h["holder"] for i, h in cn.committed["holds"].items()} == {
        51: "", 52: "auditor", 53: "validator", 54: "",
    }
    assert not db.in_request_tx(cn)
    assert cn.closed


@pytest.mark.parametrize("failed", [("claim", 101), ("hold", 51)])
def test_live_sweep_write_failure_rolls_back_and_cli_exits_nonzero(monkeypatch, failed) -> None:
    cn = _make(monkeypatch)
    cn.fail.add(failed)

    kind, item_id = failed
    direct = stale_sweep.sweep_stale_claims_and_holds(cn, dry_run=False)

    assert direct["ok"] is False
    assert f"injected {kind} write failure" in direct["error"]
    assert any(s["kind"] == kind and s["id"] == item_id for s in direct["skipped"])
    if kind == "claim":
        assert cn.committed["claims"][101]["status"] == "claimed"
        assert direct["cleared_claims"] == 1
        assert direct["cleared_holds"] == 2
    else:
        assert cn.committed["holds"][51]["holder"] == "auditor"
        assert direct["cleared_claims"] == 2
        assert direct["cleared_holds"] == 1

    # The remaining failed item is retried by the CLI and must still fail.
    rc, printed = _cli(cn, [])
    assert rc == 1
    assert printed[0]["ok"] is False
    assert f"injected {kind} write failure" in printed[0]["error"]
    assert cn.closed


@pytest.mark.parametrize("days", ["0", "-3", "36501", "999999999999"])
def test_sweep_rejects_out_of_range_days(days, capsys) -> None:
    with pytest.raises(SystemExit) as exc:
        _build_parser().parse_args(["sweep-stale", "--days", days, "--dry-run"])
    assert exc.value.code == 2
    assert "1 to 36500" in capsys.readouterr().err

    for find in (stale_sweep.find_stale_claims, stale_sweep.find_stale_holds, stale_sweep.sweep_stale_claims_and_holds):
        with pytest.raises(ValueError, match="1 to 36500"):
            find(_DB(), idle_days=int(days))


def _run(argv):
    from agent_coord.cli.run_parsed import _run_parsed

    return _run_parsed(_build_parser(), argv)


def test_sweep_office_is_refused_before_connecting(capsys) -> None:
    from agent_coord.client.offices import bind_cli_office

    try:
        with patch("agent_coord.server.records.connect") as connect:
            rc = _run(["sweep-stale", "--office", "nonexistent", "--dry-run"])
        assert rc == 1
        connect.assert_not_called()
    finally:
        bind_cli_office("")
    out = capsys.readouterr()
    assert "--office is not supported" in out.out
    assert '"ok":false' in out.out.replace(" ", "")
    assert "most recent call last" not in out.err


def test_sweep_connection_failure_is_structured(capsys) -> None:
    with patch("agent_coord.server.records.connect", side_effect=ConnectionError("database unavailable")):
        rc = _run(["sweep-stale", "--dry-run"])
    out = capsys.readouterr()
    assert rc == 1
    assert '"ok":false' in out.out.replace(" ", "")
    assert "database unavailable" in out.out
    assert "office host" in out.out
    assert "most recent call last" not in out.err


@pytest.mark.parametrize(
    "argv,missing",
    [
        (["handoff", "--outcome", "done abc1234"], "--claim"),
        (["handoff", "--claim", "works (README.md:1)"], "--outcome"),
    ],
)
def test_handoff_names_missing_flag(argv, missing, capsys) -> None:
    assert _run(argv) == 1
    out = capsys.readouterr()
    assert f"missing {missing}" in out.out
    assert "without a reason text" not in out.out


@pytest.mark.parametrize("kind", ["missing", "directory", "invalid-utf8"])
def test_handoff_check_read_failure_is_structured(tmp_path, kind, capsys) -> None:
    path = tmp_path / "draft.md"
    if kind == "directory":
        path = tmp_path
    elif kind == "invalid-utf8":
        path.write_bytes(b"\xff\xfe")
    assert _run(["handoff", "--check", str(path)]) == 1
    out = capsys.readouterr()
    assert "cannot read handoff" in out.out
    assert "mill handoff --template" in out.out
    assert "most recent call last" not in out.err


@pytest.mark.parametrize("evidence", ["README.md:1", "todo:42", "mail:42", "hold:42", "card 42", "mill todo --all"])
def test_handoff_accepts_file_id_and_command_evidence(evidence) -> None:
    from agent_coord.client.handoff import render_handoff, validate_handoff

    body = render_handoff(outcome="done abc1234", claims=[f"verified result ({evidence})"])
    assert validate_handoff(body) == []


def test_handoff_modes_are_mutually_exclusive() -> None:
    with pytest.raises(SystemExit) as exc:
        _build_parser().parse_args(["handoff", "--template", "--check", "handoff.md"])
    assert exc.value.code == 2
