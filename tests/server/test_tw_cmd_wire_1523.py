"""Cards 1523 and 1526: the command word survives the wire, old runs score from their end record, and the
repeat-failure count is scoped to a card. SQL tests on a throwaway book."""
from __future__ import annotations

import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from agent_coord.client.tw.outbox import _post_body
from agent_coord.client.ws import ENVELOPE_KEYS
from agent_coord.helpers import tw_record
from agent_coord.server.api.mill import rpc
from agent_coord.server.records import doing, doing_errors, join
from agent_coord.server.records.db import rows_done

pytestmark = [pytest.mark.sql, pytest.mark.fresh_schema]

T0 = 1_800_000_000_000


@pytest.fixture
def desk(cn, monkeypatch):
    monkeypatch.setattr("agent_coord.server.wake.post_desk", lambda c, d, meta: None)
    name = "builder-" + uuid4().hex[:8]
    join.upsert(cn, "Office", name, "", "a" * 64)
    cn.commit()

    def event(wid, kind, **kw):
        return rpc._h_tw_event(SimpleNamespace(_cn=cn), {"watch_id": wid, "kind": kind, **kw}, "Office", name)

    def record(wid, cmd, start, end, code, **kw):
        args = dict(watch_id=wid, command=cmd, start_ms=start, end_ms=end, exit_code=code, cause=None, card=None,
                    pr=None, bytes_in=None, bytes_out=None, desk=name, session="s-ab12cd", parent_watch_id=None,
                    version="0.8.21")
        args.update(kw)
        return tw_record.build(**args)

    desk_id = rows_done(cn, "SELECT id FROM name WHERE type='desk' AND name=%s", (name,))[0]["id"]
    return SimpleNamespace(name=name, cn=cn, event=event, record=record, desk_id=desk_id)


def _wire(item):
    """What the office receives for one queued hop: the post body minus the keys the bridge envelope owns."""
    body = _post_body(item)
    return {k: v for k, v in body.items() if k not in ENVELOPE_KEYS}


def _stored_cmd(d, wid):
    rows = rows_done(d.cn, "SELECT meta FROM transition WHERE join_key=%s AND reason='tw_start'", (f"task:{d.name}:{wid}",))
    return json.loads(rows[0]["meta"]).get("cmd")


def test_the_command_word_reaches_the_book_through_the_wire_filter(desk):
    d = desk
    start = {"watch_id": "w1", "kind": "start", "cmd": "git push", "card": 4, "ts_ms": T0}
    body = _wire(start)
    wid = body.pop("watch_id")
    kind = body.pop("kind")
    d.event(wid, kind, **body)
    assert _stored_cmd(d, "w1") == "git push"


def test_a_run_before_the_fix_scores_from_its_end_record(desk):
    d = desk
    # 0.8.21 shape: the start carries no cmd; the end hop's record names the command.
    for wid, cmd, ms in (("a", "rco", 1000), ("b", "rco", 500), ("c", "git push", 300)):
        d.event(wid, "start", ts_ms=T0, card=5)
        d.event(wid, "exit", exit_code=0, ts_ms=T0 + ms, record=d.record(wid, cmd, T0, T0 + ms, 0, card=5))
    d.event("u", "start", ts_ms=T0)  # a run whose record could not name the command: counts nowhere
    d.event("u", "exit", exit_code=0, ts_ms=T0 + 9, record=d.record("u", "Odd Name", T0, T0 + 9, 0))
    assert doing.command_rollup(d.cn, d.desk_id) == [
        {"command": "rco", "runs": 2, "ms": 1500},
        {"command": "git push", "runs": 1, "ms": 300},
    ]
    leaf = rows_done(d.cn, "SELECT JSON_UNQUOTE(JSON_EXTRACT(s.meta, '$.reading')) AS v FROM score s"
                           " JOIN name ON name.id = s.desk_id WHERE name.name = %s AND s.kpi = 'doing.task.ms_by_command'",
                     (d.name,))
    assert json.loads(leaf[0]["v"]) == {"rco": 1500, "git push": 300}


def test_the_start_cmd_wins_over_the_record(desk):
    d = desk
    d.event("a", "start", cmd="make", ts_ms=T0)
    d.event("a", "exit", exit_code=0, ts_ms=T0 + 50, record=d.record("a", "rco", T0, T0 + 50, 0))
    assert doing.command_rollup(d.cn, d.desk_id) == [{"command": "make", "runs": 1, "ms": 50}]


def test_the_repeat_count_is_scoped_to_the_card_and_reads_the_record_command(desk):
    d = desk
    for i, (card, code) in enumerate(((8, 1), (8, 1), (9, 1), (9, 0), (9, 1))):
        wid = "r%d" % i
        d.event(wid, "start", ts_ms=T0 + i * 1000, card=card)  # no start cmd: the 0.8.21 shape
        d.event(wid, "exit", exit_code=code, ts_ms=T0 + i * 1000 + 5,
                record=d.record(wid, "pytest", T0 + i * 1000, T0 + i * 1000 + 5, code, card=card))
    doing_id = rows_done(d.cn, "SELECT activity_id AS id FROM transition WHERE join_key=%s LIMIT 1",
                         (f"task:{d.name}:r4",))[0]["id"]
    got = doing_errors.exit_count(d.cn, d.desk_id, int(doing_id))
    assert (got["kind"], got["cmd"], got["card"], got["count"], got["n"]) == ("other_nonzero", "pytest", 9, 2, 3)


def test_a_run_with_no_card_gets_no_count(desk):
    d = desk
    for wid in ("n1", "n2"):
        d.event(wid, "start", ts_ms=T0)
        d.event(wid, "exit", exit_code=1, ts_ms=T0 + 5)
    doing_id = rows_done(d.cn, "SELECT activity_id AS id FROM transition WHERE join_key=%s LIMIT 1",
                         (f"task:{d.name}:n2",))[0]["id"]
    assert doing_errors.exit_count(d.cn, d.desk_id, int(doing_id)) is None


def test_the_envelope_keys_are_not_hop_fields():
    item = {"watch_id": "w", "kind": "start", "desk": "d", "cmd": "git", "card": 1, "pr": 2, "ts_ms": 3,
            "parent_watch_id": "p", "wake_lease": "abc123", "cause": "x", "exit_code": 0, "bytes_in": 1,
            "bytes_out": 2, "counts": {"a": 1}, "wake": 0, "record": {"v": 1}}
    body = _post_body(item)
    assert {k for k in body if k in ENVELOPE_KEYS} == {"verb"}
    assert body["cmd_word"] == "git"
