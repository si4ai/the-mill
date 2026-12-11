"""Card 1502: `connected --history` shows each tw run's own fields; `connected --run` reads finished runs.

The fields come from the run's transitions (card 1303 command word, tw's own stamps, exit, bytes) and the end
hop's record (pack version, session). Nothing here reads a stored argument, path or value.
"""
from __future__ import annotations

import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from agent_coord.helpers import tw_record
from agent_coord.helpers.errors import CoordError
from agent_coord.server.api.mill import rpc
from agent_coord.server.records import doing, join
from agent_coord.server.records.db import rows_done

pytestmark = [pytest.mark.sql, pytest.mark.fresh_schema]

T0 = 1_800_000_000_000


@pytest.fixture
def desk(cn, monkeypatch):
    rung = []
    monkeypatch.setattr("agent_coord.server.wake.post_desk", lambda c, d, meta: rung.append(dict(meta)))

    def make():
        name = "builder-" + uuid4().hex[:8]
        join.upsert(cn, "Office", name, "", "a" * 64)
        cn.commit()

        def event(wid, kind, **kw):
            return rpc._h_tw_event(SimpleNamespace(_cn=cn), {"watch_id": wid, "kind": kind, **kw}, "Office", name)

        def session(**body):
            return rpc._h_session(SimpleNamespace(_cn=cn), body, "Office", name)

        def record(wid, cmd, start, end, code, **kw):
            args = dict(watch_id=wid, command=cmd, start_ms=start, end_ms=end, exit_code=code, cause=None,
                        card=None, pr=None, bytes_in=None, bytes_out=None, desk=name, session="s-ab12cd",
                        parent_watch_id=None, version="0.8.21")
            args.update(kw)
            return tw_record.build(**args)

        return SimpleNamespace(name=name, cn=cn, event=event, session=session, record=record, rung=rung)

    return make


def _history(d, **kw):
    return d.session(history=True, desk=d.name, **kw)["history"]


def test_history_shows_the_run_fields_from_its_transitions(desk):
    d = desk()
    d.event("w1", "start", cmd="pytest", card=1502, pr=9, ts_ms=T0)
    d.event("w1", "exit", exit_code=2, ts_ms=T0 + 2500, bytes_in=11, bytes_out=22,
            record=d.record("w1", "pytest", T0, T0 + 2500, 2, card=1502, pr=9, bytes_in=11, bytes_out=22))
    (row,) = [e for e in _history(d) if e["src"] == "doing"]
    assert row["watch_id"] == "w1" and row["text"] == "pytest" and row["command"] == "pytest"
    assert row["card"] == 1502 and row["pr"] == 9 and row["on"] == "todo-1502"
    assert row["start"] == tw_record.iso_ms(T0) and row["end"] == tw_record.iso_ms(T0 + 2500)
    assert row["duration_ms"] == 2500 and row["exit_code"] == 2 and row["ended_by"] == "failed"
    assert row["ended"] is True and row["cause"] is None
    assert (row["bytes_in"], row["bytes_out"]) == (11, 22)
    assert row["version"] == "0.8.21" and row["session"] == "s-ab12cd" and row["parent_watch_id"] is None


def test_a_nested_run_and_an_older_client_run_without_a_record(desk):
    d = desk()
    d.event("p", "start", cmd="git push", ts_ms=T0)
    d.event("c", "start", cmd="rg", parent_watch_id="p", ts_ms=T0 + 10)
    d.event("c", "exit", exit_code=0, ts_ms=T0 + 60)  # no record: a 0.8.20 tw
    rows = {e["watch_id"]: e for e in _history(d) if e["src"] == "doing"}
    kid = rows["c"]
    assert kid["parent_watch_id"] == "p" and kid["command"] == "rg" and kid["duration_ms"] == 50
    assert kid["exit_code"] == 0 and kid["ended_by"] == "finished" and kid["version"] is None
    live = rows["p"]
    assert live["ended"] is False and live["duration_ms"] is None and live["end"] is None and live["text"] == "git push"


def test_a_run_with_no_stamps_has_no_duration(desk):
    d = desk()
    d.event("w", "start", cmd="make")
    d.event("w", "exit", exit_code=0)
    (row,) = [e for e in _history(d) if e["src"] == "doing"]
    assert row["duration_ms"] is None and row["start"] is None and row["text"] == "make"


def test_run_reads_a_finished_run_by_watch_id_and_by_the_history_number(desk):
    d = desk()
    d.event("w1", "start", cmd="rco", card=7, ts_ms=T0)
    d.event("w1", "exit", exit_code=0, ts_ms=T0 + 900, record=d.record("w1", "rco", T0, T0 + 900, 0, card=7))
    (row,) = [e for e in _history(d) if e["src"] == "doing"]
    by_id = d.session(run="w1")["runs"][0]
    by_number = d.session(run=str(row["id"]))["runs"][0]
    assert by_number == by_id
    assert by_id["state"] == "finished" and by_id["ended_by"] == "finished" and by_id["exit_code"] == 0
    assert by_id["command"] == "rco" and by_id["card"] == 7 and by_id["duration_ms"] == 900
    assert by_id["start"] == tw_record.iso_ms(T0) and by_id["end"] == tw_record.iso_ms(T0 + 900)
    assert by_id["version"] == "0.8.21"


def test_run_refusal_names_the_desk_it_searched(desk):
    d, other = desk(), desk()
    d.event("w1", "start", cmd="rco", ts_ms=T0)
    d.event("w1", "exit", exit_code=0, ts_ms=T0 + 5)
    (row,) = [e for e in _history(d) if e["src"] == "doing"]
    for ask in ("w1", str(row["id"]), "999999"):
        with pytest.raises(CoordError) as err:
            other.session(run=ask)
        assert other.name in str(err.value) and "any session" in str(err.value) and "--who" in str(err.value)
    # Asking as another desk with --who reads it.
    assert other.session(run=str(row["id"]), desk=d.name)["runs"][0]["watch_id"] == "w1"


def test_the_stored_record_is_cleaned_and_never_rung_or_echoed(desk):
    d = desk()
    d.event("w1", "start", cmd="rg", ts_ms=T0)
    bad = d.record("w1", "rg", T0, T0 + 5, 0)
    bad["desk"] = "someone-else"
    bad["argv"] = ["rg", "--token", "hunter2hunter2"]
    bad["cwd"] = "/home/<user>/x"
    reply = d.event("w1", "exit", exit_code=0, ts_ms=T0 + 5, record=bad)
    assert reply["ok"] is True and "rec" not in reply
    assert all("rec" not in m for m in d.rung)
    (meta,) = [json.loads(r["meta"]) for r in rows_done(
        d.cn, "SELECT meta FROM transition WHERE join_key=%s AND reason='tw_finished'", (f"task:{d.name}:w1",))]
    assert meta["rec"]["desk"] == d.name and "argv" not in meta["rec"] and "cwd" not in meta["rec"]
    assert "hunter2" not in json.dumps(meta) and "<user>" not in json.dumps(meta)
    # A record for another run, or one that is not a record, is dropped and named.
    d.event("w2", "start", cmd="rg", ts_ms=T0)
    got = d.event("w2", "exit", exit_code=0, ts_ms=T0 + 5, record=d.record("w9", "rg", T0, T0 + 5, 0))
    assert got["dropped"] == ["record"]


def test_time_per_command_score_sums_the_command_word_from_the_rows(desk):
    d = desk()
    for wid, cmd, ms, card in (("a", "rco", 1000, 5), ("b", "rco", 500, 6), ("c", "rg", 40, 5), ("d", "git push", 300, 5)):
        d.event(wid, "start", cmd=cmd, card=card, ts_ms=T0)
        d.event(wid, "exit", exit_code=0, ts_ms=T0 + ms)
    d.event("open", "start", cmd="make", ts_ms=T0)  # never ended: counts in neither column
    desk_id = rows_done(d.cn, "SELECT id FROM name WHERE type='desk' AND name=%s", (d.name,))[0]["id"]
    assert doing.command_rollup(d.cn, desk_id) == [
        {"command": "rco", "runs": 2, "ms": 1500},
        {"command": "git push", "runs": 1, "ms": 300},
        {"command": "rg", "runs": 1, "ms": 40},
    ]
    assert doing.command_rollup(d.cn, desk_id, card=5) == [
        {"command": "rco", "runs": 1, "ms": 1000},
        {"command": "git push", "runs": 1, "ms": 300},
        {"command": "rg", "runs": 1, "ms": 40},
    ]
    leaf = rows_done(
        d.cn,
        "SELECT JSON_UNQUOTE(JSON_EXTRACT(s.meta, '$.reading')) AS v FROM score s JOIN name ON name.id=s.desk_id"
        " WHERE name.name=%s AND s.kpi='doing.task.ms_by_command'", (d.name,))
    assert json.loads(leaf[0]["v"]) == {"rco": 1500, "git push": 300, "rg": 40}


def test_the_score_value_fits_the_score_column(desk):
    rows = [{"command": "cmd-%02d" % i, "runs": 1, "ms": 1_000_000 + i} for i in range(30)]
    value = doing.command_score_value(rows)
    assert len(value) <= doing.SCORE_VALUE_MAX and json.loads(value)["cmd-00"] == 1_000_000
    assert doing.command_score_value([]) == "{}"
