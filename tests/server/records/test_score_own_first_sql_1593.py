"""Card 1593: named score reads and retire put the asker's own series first, on real SQL.

Three desks record one name. The stored read returns every series; the handler puts the asker's
own first in full and the rest as one line each. retire score takes the asker's own series, not the
newest-updated one, so a desk is not refused because another desk wrote last.
"""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.sql

from agent_coord.server.api.mill import rpc
from agent_coord.server.records import score as rec_score
from tests.server.records.conftest import seed_member, seed_names

ROSTER = "st1593"
DESKS = ("std1593a", "std1593b", "std1593c")
NAME = "num.series1593"
RETIRE = "num.retire1593"


class _Book:
    def __init__(self, cn) -> None:
        self._cn = cn


def _seed(cn, name):
    seed_names(cn, (ROSTER, "roster"), *[(d, "desk") for d in DESKS])
    seed_member(cn, ROSTER, *DESKS)
    for i, desk in enumerate(DESKS):
        for step in range(3):
            rec_score.upsert(cn, ROSTER, desk, name, str(100 * (i + 1) + step))
    cn.commit()


# The cn book is shared by the whole module, so each name is seeded once: a second seeding would
# add points to the series.
@pytest.fixture(scope="module")
def three_desks(cn):
    _seed(cn, NAME)
    return _Book(cn)


@pytest.fixture(scope="module")
def retire_desks(cn):
    _seed(cn, RETIRE)
    return _Book(cn)


def _read(book, asker, name=NAME):
    return rpc._h_score(book, {"name": name}, ROSTER, asker)


@pytest.mark.parametrize("asker", DESKS)
def test_own_series_first_in_full_then_one_line_per_other_desk(three_desks, asker) -> None:
    out = _read(three_desks, asker)
    assert out["owner"] == asker and len(out["points"]) == 3
    assert sorted(o["desk"] for o in out["others"]) == sorted(d for d in DESKS if d != asker)
    assert all(set(o) == {"desk", "latest", "updated"} for o in out["others"])


def test_a_desk_with_no_series_is_told_so_then_gets_the_others(three_desks) -> None:
    out = _read(three_desks, "nobody1593")
    assert "has no series named" in out["note"]
    assert sorted(o["desk"] for o in out["others"]) == sorted(DESKS)
    assert "points" not in out


def test_retire_takes_the_askers_own_series_not_the_newest_updated(retire_desks) -> None:
    cn = retire_desks._cn
    # DESKS[-1] wrote last; DESKS[0] retires its own series.
    rec_score.retire(cn, ROSTER, DESKS[0], RETIRE)
    cn.commit()
    out = _read(retire_desks, DESKS[1], RETIRE)
    assert sorted(o["desk"] for o in out["others"]) == [DESKS[2]]
    gone = _read(retire_desks, DESKS[0], RETIRE)
    assert "has no series named" in gone["note"]


def test_a_desk_that_never_recorded_cannot_retire_anothers_series(retire_desks) -> None:
    with pytest.raises(Exception):
        rec_score.retire(retire_desks._cn, ROSTER, "nobody1593", RETIRE)
