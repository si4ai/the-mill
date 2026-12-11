"""Card 1578: a text-valued score reads back its text as latest (0.8.22 remeasure 3.5).

doing.task.last_run and doing.task.ms_by_command are upserted as text readings with no
points. mill_score_points took latest only from points, so the read showed "" and [].
"""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.sql

from agent_coord.server import score_series
from agent_coord.server.records import score as rec_score
from tests.server.records.conftest import seed_member, seed_names


def test_a_text_reading_is_the_latest(cn) -> None:
    seed_names(cn, ("st1578", "roster"), ("std1578", "desk"))
    seed_member(cn, "st1578", "std1578")
    rec_score.upsert(cn, "st1578", "std1578", "doing.task.ms_by_command", '{"pytest":2141,"git":313}')
    cn.commit()
    rows = rec_score.points(cn, "st1578", "doing.task.ms_by_command")
    shaped = score_series.shape(rows, 10)
    assert shaped and shaped[0]["latest"] == '{"pytest":2141,"git":313}'
    # Card 1586: no history is kept, so the one reading is the one point.
    assert [pt["v"] for pt in shaped[0]["points"]] == ['{"pytest":2141,"git":313}']

