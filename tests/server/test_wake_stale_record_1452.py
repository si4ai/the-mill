# -*- coding: utf-8 -*-
"""Card 1452: a stale wake-done is recorded, so the Wall's Stale wakes share is not always 0.

On a real book: a desk is rung twice, the first lease lapses, and `wake-done --lease OLD`
says stale and ends nothing. That event now leaves one wake transition
(lease_live -> idle, reason wake_stale) keyed to the old lease, and the desk's
stale_share score counts it.
"""
from __future__ import annotations

import pytest

from agent_coord.server import wake, wake_lease
from agent_coord.server.records import score_part1
from tests.server.test_wake_lease_record_1140 import _lapse, _ring, _rows, _token, hook  # noqa: F401 - hook is the fixture these tests use

pytestmark = pytest.mark.sql


def _desk_id(cn, desk: str) -> int:
    cur = cn.cursor()
    try:
        cur.execute("SELECT id FROM name WHERE type='desk' AND name=%s", (desk,))
        return int(cur.fetchone()[0])
    finally:
        cur.close()


def _stale_share(cn, desk: str) -> dict:
    rows = score_part1._desk_scores(cn, _desk_id(cn, desk), "7d", {_desk_id(cn, desk)})
    return next(r for r in rows if r["name"] == "stale_share")


def test_stale_done_writes_one_wake_stale_row_and_the_share_counts_it(hook) -> None:  # noqa: F811 - the hook argument is the imported fixture
    cn, desk = hook["cn"], hook["desk"]
    wid_old, _ = _ring(hook, 145201)
    old = _token(hook)
    _lapse(desk)
    wid_new, _ = _ring(hook, 145202)
    new = _token(hook)
    cn.commit()
    assert new != old
    before = _stale_share(cn, desk)
    assert before["value"] == 0.0 and before["num"] == 0  # the old lease lapsed: one expire, no stale

    assert wake.lease_done(cn, desk, lease=old, note="late") == "stale"
    cn.commit()

    # One stale row, on the wake the old lease rang, under the old lease key.
    assert _rows(cn, old)[-1] == (wid_old, "lease_live", "idle", "wake_stale")
    assert [r[3] for r in _rows(cn, old)].count("wake_stale") == 1
    # The live lease is untouched.
    assert [r[2] for r in _rows(cn, new)] == ["lease_live"]
    with wake._GATE_LOCK:
        assert wake._EPOCH[desk] == new
    after = _stale_share(cn, desk)
    assert after["num"] == 1 and after["den"] == before["den"] + 1
    assert after["value"] == pytest.approx(after["num"] / after["den"])


def test_stale_done_with_an_unknown_token_is_recorded_on_the_desks_newest_wake(hook) -> None:  # noqa: F811 - the hook argument is the imported fixture
    cn, desk = hook["cn"], hook["desk"]
    wid, _ = _ring(hook, 145203)
    cn.commit()
    ghost = "ghost-token-1452"
    assert wake.lease_done(cn, desk, lease=ghost) == "stale"
    cn.commit()
    assert _rows(cn, ghost) == [(wid, "lease_live", "idle", "wake_stale")]
    assert _stale_share(cn, desk)["num"] == 1


def test_a_lease_with_a_stale_row_still_has_its_one_end_and_is_not_open(hook) -> None:  # noqa: F811 - the hook argument is the imported fixture
    cn, desk = hook["cn"], hook["desk"]
    _ring(hook, 145204)
    old = _token(hook)
    _lapse(desk)
    _ring(hook, 145205)
    cn.commit()
    wake.lease_done(cn, desk, lease=old)
    cn.commit()
    ring = wake_lease.ring_row(cn, old)
    assert ring is not None and ring["end"] == "expired"
    assert wake_lease.live_in_book(cn, desk, 3600.0)[0] != old
