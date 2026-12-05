"""Card 881 / F215: reset and retire poke HOLD hints for each freed hold (H12/H13).

A desk waiting on `watch hold NAME` must wake when reset or retire frees the
lock; the hint shape matches a drop (`type=hold`, command=drop).
"""
from __future__ import annotations

import pytest

from agent_coord.client.tokens import token_hash
from agent_coord.server.api.mill import rpc
from agent_coord.server.records import hold as rec_hold
from agent_coord.server.records import join as rec_join
from tests import sql_book
from tests.server.records.conftest import admin_desk, seed_names

pytestmark = pytest.mark.sql

R = "r881"
GONE = "d881-gone"
DEAD = "d881-dead"


@pytest.fixture()
def book(cn):
    # cn is module scoped (tests/conftest.py) and truncates once per module.
    # Without a reset here the second test re-takes holds the first left held
    # (h881/c by DEAD after reset, h881/a and h881/b by GONE after retire), and
    # mill_hold_upsert refuses a held name without its key: ok=0. It only
    # passed when xdist ran another module between the two tests.
    sql_book.reset_data(cn)
    seed_names(cn, (R, "roster"), (GONE, "desk"), (DEAD, "desk"))
    adm = admin_desk(cn)
    for d in (GONE, DEAD):
        rec_join.upsert(cn, R, d, "builder", token_hash=token_hash("tok-" + d))
    assert int(rec_hold.upsert(cn, R, GONE, "h881/a")[0]["ok"]) == 1
    assert int(rec_hold.upsert(cn, R, GONE, "h881/b")[0]["ok"]) == 1
    assert int(rec_hold.upsert(cn, R, DEAD, "h881/c")[0]["ok"]) == 1
    return cn, adm


class _B:
    def __init__(self, cn):
        self._cn = cn


def test_reset_pokes_drop_hint_for_each_freed_hold(book, monkeypatch):
    cn, adm = book
    poked: list[tuple] = []

    def capture(c, typ, nid, command, *, owner=None, fresh=False):
        poked.append((typ, int(nid), command))

    monkeypatch.setattr(rpc, "_poke", capture)
    ids = {int(r["id"]) for r in rec_hold.find(cn, desk=GONE, held=True)}
    assert len(ids) == 2
    out = rpc._h_reset(_B(cn), {"desk": GONE}, R, adm)
    assert out["ok"] is True
    got = {(t, i, c) for t, i, c in poked}
    assert got == {("hold", i, "drop") for i in ids}, (got, ids)


def test_retire_pokes_drop_hint_for_freed_hold(book, monkeypatch):
    cn, adm = book
    poked: list[tuple] = []

    def capture(c, typ, nid, command, *, owner=None, fresh=False):
        poked.append((typ, int(nid), command))

    monkeypatch.setattr(rpc, "_poke", capture)
    hid = int(rec_hold.find(cn, desk=DEAD, held=True)[0]["id"])
    # Admin retire --yes (same shape as test_retire_desk_seat_sql_608).
    rows = rpc._h_retire(
        _B(cn),
        {"slug": DEAD, "confirm": DEAD, "yes": True, "name_type": "desk"},
        R,
        adm,
    )
    assert rows is not None
    got = {(t, i, c) for t, i, c in poked}
    assert ("hold", hid, "drop") in got, (got, hid)
