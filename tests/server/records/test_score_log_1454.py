"""Card 1454: a score write leaves the transition row for the move it made. Real book, real procedures.

none -> defined (score_define), defined -> live on the first point (score_point), live -> live when the
target changes (score_retarget), defined|live -> retired (score_retire), retired -> defined|live
(score_revive). A point on a live score logs nothing here: a tick writes one per KPI per pass.
"""
from __future__ import annotations

import pytest

from agent_coord.client.tokens import token_hash
from agent_coord.server.records import join as rec_join
from agent_coord.server.records import score as rec_score
from tests.server.records.conftest import seed_names

pytestmark = pytest.mark.sql

R = "sl1454"
D = "sl1454d"


@pytest.fixture(scope="module")
def office(cn):
    seed_names(cn, (R, "roster"), (D, "desk"))
    rec_join.upsert(cn, R, D, "", token_hash("sl1454-" + D))
    cn.commit()


def _id(cn, kpi: str) -> int:
    cur = cn.cursor()
    try:
        cur.execute(
            "SELECT s.id FROM score s JOIN name n ON n.id = s.desk_id AND n.name = %s WHERE s.kpi = %s", (D, kpi)
        )
        return int(cur.fetchone()[0])
    finally:
        cur.close()


def _log(cn, sid: int) -> list[tuple[str, str, str]]:
    cur = cn.cursor()
    try:
        cur.execute(
            "SELECT from_state, to_state, reason FROM transition WHERE activity_type='score' AND activity_id=%s ORDER BY id",
            (sid,),
        )
        return [(str(a), str(b), str(c)) for a, b, c in cur.fetchall()]
    finally:
        cur.close()


def test_define_point_retarget_retire_and_revive_each_log_one_row(cn, office):
    kpi = "sl1454.life"
    rec_score.admin_upsert(cn, kpi, "", "10", "", D)
    cn.commit()
    sid = _id(cn, kpi)
    assert _log(cn, sid) == [("none", "defined", "score_define")]
    rec_score.admin_upsert(cn, kpi, "5", "10", "tick", D)
    cn.commit()
    assert _log(cn, sid)[-1] == ("defined", "live", "score_point")
    n = len(_log(cn, sid))
    rec_score.admin_upsert(cn, kpi, "6", "10", "tick", D)  # another point, same target: no row
    cn.commit()
    assert len(_log(cn, sid)) == n
    rec_score.admin_upsert(cn, kpi, "6", "20", "tick", D)
    cn.commit()
    assert _log(cn, sid)[-1] == ("live", "live", "score_retarget")
    rec_score.delete(cn, sid, D)
    cn.commit()
    assert _log(cn, sid)[-1] == ("live", "retired", "score_retire")
    rec_score.admin_upsert(cn, kpi, "7", "20", "tick", D)
    cn.commit()
    assert _log(cn, sid)[-1] == ("retired", "live", "score_revive")


def test_a_retired_score_with_no_points_revives_into_defined(cn, office):
    kpi = "sl1454.nopoint"
    rec_score.admin_upsert(cn, kpi, "", "3", "", D)
    cn.commit()
    sid = _id(cn, kpi)
    rec_score.delete(cn, sid, D)
    cn.commit()
    assert _log(cn, sid)[-1] == ("defined", "retired", "score_retire")
    rec_score.admin_upsert(cn, kpi, "", "3", "", D)
    cn.commit()
    assert _log(cn, sid)[-1] == ("retired", "defined", "score_revive")


def test_a_new_score_that_starts_with_a_point_logs_nothing_here(cn, office):
    kpi = "sl1454.first"
    rec_score.admin_upsert(cn, kpi, "4", "9", "", D)
    cn.commit()
    assert _log(cn, _id(cn, kpi)) == []
