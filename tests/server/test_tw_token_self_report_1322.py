# -*- coding: utf-8 -*-
"""Card 1322: a desk self-reports tokens per tw run; totals never count missing or N/A runs as zero."""
from __future__ import annotations

import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from agent_coord.client.tw.proc.run_argv import self_reported_tokens
from agent_coord.helpers import tw_record
from agent_coord.server.api.mill import rpc
from agent_coord.server.records import join
from agent_coord.server.records import score


def test_env_self_report_reads_count_or_reason_and_ignores_bad_values():
    assert self_reported_tokens({"MILL_TW_TOKENS": "1200"}) == (1200, None)
    assert self_reported_tokens({"MILL_TW_TOKENS": "0"}) == (0, None)
    assert self_reported_tokens({"MILL_TW_TOKENS_NA": "not_exposed"}) == (None, "not_exposed")
    assert self_reported_tokens({}) == (None, None)
    assert self_reported_tokens({"MILL_TW_TOKENS": "-3", "MILL_TW_TOKENS_NA": "Bad Reason"}) == (None, None)


def _record(**kw):
    return tw_record.build(
        watch_id="w1", command="pytest", start_ms=1000, end_ms=2000, exit_code=0, cause=None,
        card=None, pr=None, bytes_in=1, bytes_out=2, desk="builder", session=None,
        parent_watch_id=None, version="0.9.5", **kw)


def test_record_carries_tokens_or_na_and_clean_keeps_them():
    rec = _record(tokens=321)
    assert rec["tokens"] == 321 and "tokens_na" not in rec
    assert tw_record.clean(json.loads(json.dumps(rec)))["tokens"] == 321
    na = _record(tokens_na="not_exposed")
    assert na["tokens_na"] == "not_exposed" and "tokens" not in na
    assert tw_record.clean(na)["tokens_na"] == "not_exposed"
    plain = _record()
    assert "tokens" not in plain and "tokens_na" not in plain
    bad = dict(plain, tokens=-1)
    assert "tokens" not in tw_record.clean(bad)


@pytest.mark.sql
@pytest.mark.fresh_schema
def test_office_stores_report_and_scores_missing_and_na_apart_from_zero(cn, monkeypatch):
    desk = "builder-" + uuid4().hex[:8]
    join.upsert(cn, "Office", desk, "", "a" * 64)
    monkeypatch.setattr("agent_coord.server.wake.post_desk", lambda *a, **k: None)

    def event(wid, kind, **kw):
        return rpc._h_tw_event(SimpleNamespace(_cn=cn), {"watch_id": wid, "kind": kind, **kw}, "Office", desk)

    def end_meta(wid):
        cur = cn.cursor(dictionary=True)
        try:
            cur.execute(
                "SELECT meta FROM transition WHERE activity_type='doing' AND join_key=%s"
                " AND reason IN ('tw_finished','tw_failed')", (f"task:{desk}:{wid}",))
            rows = cur.fetchall()
        finally:
            cur.close()
        assert len(rows) == 1
        return json.loads(rows[0]["meta"])

    # reported through the record tw sends
    event("rep", "start")
    event("rep", "exit", exit_code=0, record=_record_for("rep", desk, tokens=500))
    assert end_meta("rep")["tokens"] == 500
    # reported top level by a direct caller
    event("top", "start")
    event("top", "exit", exit_code=0, tokens=250)
    assert end_meta("top")["tokens"] == 250
    # platform exposes no figure
    event("na", "start")
    event("na", "exit", exit_code=0, record=_record_for("na", desk, tokens_na="not_exposed"))
    assert end_meta("na")["tokens_na"] == "not_exposed"
    # no report: missing, and never stored as zero
    event("miss", "start")
    event("miss", "crash", exit_code=1)
    miss = end_meta("miss")
    assert "tokens" not in miss and "tokens_na" not in miss
    # a bad report drops only that key
    event("bad", "start")
    event("bad", "exit", exit_code=0, tokens=-5)
    bad = end_meta("bad")
    assert "tokens" not in bad and bad["dropped"] == ["tokens"]

    got = {r["kpi"]: r["value"] for r in score.select(cn, "Office") if str(r["kpi"]).startswith("doing.task.tokens") and desk in (str(r.get("owner") or ""), str(r.get("desk") or ""))}
    assert got["doing.task.tokens"] == "750"
    assert got["doing.task.tokens_reported_n"] == "2"
    assert got["doing.task.tokens_na_n"] == "1"
    assert got["doing.task.tokens_missing_n"] == "2"
    assert got["doing.task.tokens_runs_n"] == "5"


def _record_for(wid, desk, **kw):
    rec = _record(**kw)
    rec["watch_id"] = wid
    rec["desk"] = desk
    return rec
