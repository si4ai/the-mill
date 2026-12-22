"""Card 1593: a named score read puts the asker's own series first and one line per other desk after it.

The asker's own series comes in full. Every other desk that records the name is one line (desk,
latest, updated) with no points. An asker with no series is told so in one line, then gets the others.
No SQL: the stored read is stubbed with the rows mill_score_points returns.
"""
from __future__ import annotations

import pytest

from agent_coord.server import score_series as ss
from agent_coord.server.api.mill import rpc
from agent_coord.server.records import score as rec_score

NAME = "num.series1593"


class _Book:
    _cn = None


def _row(sid: int, owner: str, point: int, value: float, updated: str) -> dict:
    return {"id": sid, "kpi": NAME, "latest": str(value), "target": "", "better": "up", "unit": "",
            "owner": owner, "updated": updated, "point_id": point, "v": value,
            "at": "2026-12-11 20:09:44.216000", "note": None, "desk": owner}


@pytest.fixture
def three_desks(monkeypatch):
    rows = [
        _row(30, "gardener", 301, 3.0, "2026-12-12 09:00:00.000000"),
        _row(30, "gardener", 300, 2.0, "2026-12-12 09:00:00.000000"),
        _row(10, "builder", 101, 1.5, "2026-12-11 20:00:00.000000"),
        _row(10, "builder", 100, 1.0, "2026-12-11 20:00:00.000000"),
        _row(20, "validator", 200, 9.0, "2026-12-10 08:30:00.000000"),
    ]
    monkeypatch.setattr(rec_score, "points", lambda cn, project, kpi="", limit=10: rows)


def _read(asker: str) -> dict:
    return rpc._h_score(_Book(), {"name": NAME}, "the-mill", asker)


def test_the_askers_own_series_comes_in_full(three_desks) -> None:
    out = _read("builder")
    assert out["owner"] == "builder" and out["latest"] == 1.5
    assert [p["v"] for p in out["points"]] == [1.5, 1.0]


def test_every_other_desk_is_one_line_without_points(three_desks) -> None:
    out = _read("builder")
    assert out["others"] == [
        {"desk": "gardener", "latest": "3.0", "updated": "12-12 09:00"},
        {"desk": "validator", "latest": "9.0", "updated": "12-10 08:30"},
    ]


def test_a_missing_own_series_is_one_line_then_the_others(three_desks) -> None:
    out = _read("auditor")
    assert out["note"] == f"auditor has no series named {NAME} on the-mill; other desks record it"
    assert [o["desk"] for o in out["others"]] == ["gardener", "builder", "validator"]
    assert "points" not in out and "latest" not in out


def test_a_sole_series_has_no_others_key(monkeypatch) -> None:
    only = [_row(10, "builder", 100, 1.0, "2026-12-11 20:00:00.000000")]
    monkeypatch.setattr(rec_score, "points", lambda cn, project, kpi="", limit=10: only)
    assert "others" not in _read("builder")


def test_a_roster_owned_series_is_nobodys_other_desk(monkeypatch) -> None:
    shared = [_row(5, "the-mill", 50, 4.0, "2026-12-12 09:00:00.000000")]
    monkeypatch.setattr(rec_score, "points", lambda cn, project, kpi="", limit=10: shared)
    out = _read("builder")
    assert out["owner"] == "the-mill" and "others" not in out


def test_other_desks_skips_the_asker_and_lists_a_series_once() -> None:
    rows = [_row(1, "a", 1, 1.0, "2026-12-12 09:00:00"), _row(1, "a", 2, 2.0, "2026-12-12 09:00:00"),
            _row(2, "b", 3, 3.0, "2026-12-12 08:00:00")]
    assert [o["desk"] for o in ss.other_desks(rows, {"b"})] == ["a"]
