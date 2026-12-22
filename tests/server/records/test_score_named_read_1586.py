"""Card 1586: a score name several desks record reads as the asker's own series, on real SQL.

The named read of mill_score_points returned one series (the newest-updated), so every desk read
the last writer's series. The earlier own-series test mocked points() and could not see that.
Three desks each hold a series of the same name; every asker must read its own.
"""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.sql

from agent_coord.server.api.mill import rpc
from agent_coord.server.records import score as rec_score
from tests.server.records.conftest import seed_member, seed_names

ROSTER = "st1586"
DESKS = ("std1586a", "std1586b", "std1586c")
NUMERIC = "num.series1586"
TEXT = "doing.task.ms_by_command"
REASON = "doing.task.end_reason"


class _Book:
    def __init__(self, cn) -> None:
        self._cn = cn


@pytest.fixture
def three_desks(cn):
    seed_names(cn, (ROSTER, "roster"), *[(d, "desk") for d in DESKS])
    seed_member(cn, ROSTER, *DESKS)
    for i, desk in enumerate(DESKS):
        for step in range(3):
            rec_score.upsert(cn, ROSTER, desk, NUMERIC, str(100 * (i + 1) + step))
        rec_score.upsert(cn, ROSTER, desk, TEXT, '{"cmd%d":%d}' % (i, i))
        rec_score.upsert(cn, ROSTER, desk, REASON, "reason-%d" % i)
    cn.commit()
    return _Book(cn)


def _read(book, name, asker, **body):
    return rpc._h_score(book, {"name": name, **body}, ROSTER, asker)


@pytest.mark.parametrize("asker", DESKS)
def test_each_desk_reads_its_own_numeric_series(three_desks, asker) -> None:
    i = DESKS.index(asker)
    out = _read(three_desks, NUMERIC, asker)
    assert out["owner"] == asker
    assert float(out["latest"]) == 100 * (i + 1) + 2


@pytest.mark.parametrize("asker", DESKS)
def test_each_desk_reads_its_own_text_series(three_desks, asker) -> None:
    i = DESKS.index(asker)
    out = _read(three_desks, TEXT, asker)
    assert out["owner"] == asker
    assert out["latest"] == '{"cmd%d":%d}' % (i, i)
    assert [pt["v"] for pt in out["points"]] == ['{"cmd%d":%d}' % (i, i)]


@pytest.mark.parametrize("asker", DESKS)
def test_each_desk_reads_its_own_end_reason(three_desks, asker) -> None:
    i = DESKS.index(asker)
    out = _read(three_desks, REASON, asker)
    assert out["owner"] == asker
    assert out["latest"] == "reason-%d" % i


def test_a_desk_with_no_series_is_told_so_and_gets_the_others(three_desks) -> None:
    # Card 1593: no silent fall back to the newest-updated desk's series.
    out = _read(three_desks, NUMERIC, "someone-else")
    assert "has no series named" in out["note"]
    assert sorted(o["desk"] for o in out["others"]) == sorted(DESKS)


def test_points_stay_limited_per_series(three_desks) -> None:
    rows = rec_score.points(three_desks._cn, ROSTER, NUMERIC, 2)
    per_desk: dict[str, int] = {}
    for r in rows:
        if r["point_id"] is not None:
            per_desk[r["owner"]] = per_desk.get(r["owner"], 0) + 1
    assert per_desk == {d: 2 for d in DESKS}
