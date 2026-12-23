"""Card 1586: a score name several desks record reads as the asker's own series (0.8.23rc2 confirm).

mill score ROSTER NAME returned the first desk's series, so a desk could only find its own
through the roster list, which also carried every desk's tw error block (140 KB). A text
series (a reading with no points) shows its one reading as its one point. No SQL.
"""
from __future__ import annotations

import pytest

from agent_coord.server import score_series as ss
from agent_coord.server.api.mill import rpc
from agent_coord.server.records import score as rec_score

NAME = "doing.task.ms_by_command"


class _Book:
    _cn = None


def _text_row(sid: int, owner: str, reading: str) -> dict:
    return {"id": sid, "kpi": NAME, "latest": reading, "target": "", "better": "up", "unit": "",
            "owner": owner, "updated": "2026-12-11 20:09:44.216000", "point_id": None, "v": None,
            "at": None, "note": None, "desk": None}


@pytest.fixture
def three_desks(monkeypatch):
    rows = [
        _text_row(615, "builder", '{"pytest":1}'),
        _text_row(621, "validator", '{"env":2}'),
        _text_row(622, "gardener", '{"rco map":3}'),
    ]
    monkeypatch.setattr(rec_score, "points", lambda cn, project, kpi="", limit=10: rows)
    return rpc


@pytest.mark.parametrize("asker", ["builder", "validator", "gardener"])
def test_a_bare_name_reads_the_askers_series(three_desks, asker) -> None:
    out = three_desks._h_score(_Book(), {"name": NAME}, "the-mill", asker)
    assert out["owner"] == asker


def test_an_asker_with_no_series_is_told_so_and_gets_one_line_per_desk(three_desks) -> None:
    # Card 1593: no silent fall back to the newest-updated desk's series.
    out = three_desks._h_score(_Book(), {"name": NAME}, "the-mill", "auditor")
    assert "owner" not in out and "points" not in out
    assert "auditor has no series named" in out["note"]
    assert [o["desk"] for o in out["others"]] == ["builder", "validator", "gardener"]


def test_the_roster_list_carries_no_error_blocks(monkeypatch) -> None:
    rows = [dict(_text_row(521, "builder", "tw_finished"), kpi=rpc.DOING_ERRORS_SCORE),
            dict(_text_row(522, "gardener", "tw_finished"), kpi=rpc.DOING_ERRORS_SCORE)]
    monkeypatch.setattr(rec_score, "points", lambda cn, project, kpi="", limit=10: rows)
    monkeypatch.setattr(rec_score, "system_commands_today", lambda cn, desk, when=None: None)
    monkeypatch.setattr(rpc, "_with_doing_errors", lambda c, one: {**one, "errors": {"kinds": ["usage"]}})
    listed = rpc._h_score(_Book(), {}, "the-mill", "builder")
    assert [s["score"] for s in listed["scores"]] == [rpc.DOING_ERRORS_SCORE] * 2
    assert all("errors" not in s for s in listed["scores"])
    one = rpc._h_score(_Book(), {"name": rpc.DOING_ERRORS_SCORE}, "the-mill", "gardener")
    assert one["owner"] == "gardener" and one["errors"] == {"kinds": ["usage"]}


def test_a_text_series_shows_its_reading_as_its_one_point() -> None:
    one = ss.shape([_text_row(622, "gardener", '{"rco map":3}')], 10)[0]
    assert one["latest"] == '{"rco map":3}'
    assert one["points"] == [{"v": '{"rco map":3}', "at": "12-11 20:09"}]


def test_a_roster_list_row_has_no_points_even_for_text() -> None:
    assert "points" not in ss.shape([_text_row(622, "gardener", "finished")], 0)[0]


def test_a_numeric_series_with_no_points_stays_empty() -> None:
    row = dict(_text_row(9, "builder", "42"), kpi="n")
    one = ss.shape([row], 10)[0]
    assert one["latest"] == 42 and one["points"] == []
