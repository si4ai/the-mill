"""Card 1509: the host start/end stamps of a run read right when the book session zone is not UTC.

transition.at is written UTC (card 1008); only doing.created is on the book clock. A reader that converts
transition.at again reads it eight hours off on a -08:00 session.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from agent_coord.server.api.mill import rpc
from agent_coord.server.records import doing, join
from tests import sql_book

pytestmark = [pytest.mark.sql]

SLACK = timedelta(minutes=5)


def _parse(stamp: str) -> datetime:
    return datetime.fromisoformat(stamp.removesuffix("Z")).replace(tzinfo=timezone.utc)


@pytest.fixture
def run(cn, monkeypatch):
    sql_book.reset_data(cn)
    monkeypatch.setattr("agent_coord.server.wake.post_desk", lambda *a, **k: None)
    join.upsert(cn, "Office", "Builder", "", "a" * 64)
    book = SimpleNamespace(_cn=cn)
    cur = cn.cursor()
    cur.execute("SELECT @@session.time_zone")
    previous = cur.fetchone()[0]
    cur.execute("SET time_zone = '-08:00'")

    def event(wid, kind, **kw):
        return rpc._h_tw_event(book, {"watch_id": wid, "kind": kind, **kw}, "Office", "Builder")

    try:
        yield event
    finally:
        cur.execute("SET time_zone = %s", (previous,))
        cur.close()


def test_host_start_and_end_stamps_are_utc_on_a_minus_eight_session(cn, run):
    before = datetime.now(timezone.utc)
    assert run("z", "start")["ok"]  # no ts_ms: the host stamps are all there is
    assert run("z", "exit", exit_code=0)["ok"]
    after = datetime.now(timezone.utc)
    got = doing.run_tree(cn, "Builder", "z")["runs"][0]
    for field in ("start", "end"):
        at = _parse(got[field])
        assert before - SLACK <= at <= after + SLACK, (field, got[field], before, after)


def test_listed_state_at_is_utc_on_a_minus_eight_session(cn, run):
    before = datetime.now(timezone.utc)
    assert run("y", "start")["ok"]
    after = datetime.now(timezone.utc)
    row = rpc._h_session(SimpleNamespace(_cn=cn), {"desk": "Builder", "all": True}, "", None)[0]["doings"][0]
    assert before - SLACK <= _parse(row["state_at"]) <= after + SLACK
    assert before - SLACK <= _parse(row["created"]) <= after + SLACK
