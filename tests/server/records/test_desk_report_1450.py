"""Card 1450: the per-desk report on a real book. Rows F450 in the contract docs/protocol/desk-report.md.

mill report desk and GET /api/v1/desk-report are one read (rpc.desk_report_view): cards claimed, passed,
still claimed and passed back, claim-to-pass minutes, the ETA hit rate, tw run ends and failed kinds, holds
and letters, and with cards=1 each desk's cards. The scenario below writes its rows through the real
commands (claim, pass, pass --back, tw events, hold, send) and then pins the times, so every number is exact.
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from agent_coord.server.records import desk_report
from tests.server.records.conftest import seed_names
from tests.server.records.test_doing_only_tw_1207 import R, _joined, _tw, w  # noqa: F401 - fixtures and helpers reused from the card 1207 module
from tests.server.records.test_doing_routes_818 import _get, wall  # noqa: F401 - the wall client fixture and getter reused from the card 818 module

pytestmark = pytest.mark.sql

DOC = Path(__file__).resolve().parents[3] / "docs" / "protocol" / "desk-report.md"
FX_ROSTER = "fx-1450"


def _at(cn, sql_where: str, args: tuple, seconds_ago: int) -> None:
    cur = cn.cursor()
    try:
        cur.execute("UPDATE transition SET at = UTC_TIMESTAMP(6) - INTERVAL %s SECOND WHERE " + sql_where,
                    (seconds_ago, *args))
        assert cur.rowcount >= 1, sql_where
    finally:
        cur.close()
    cn.commit()


def _card_time(cn, card: int, reason: str, seconds_ago: int) -> None:
    _at(cn, "activity_type = 'todo' AND activity_id = %s AND reason = %s", (card, reason), seconds_ago)


def _eta(cn, card: int, seconds_ago: int) -> None:
    due = (datetime.now(timezone.utc) - timedelta(seconds=seconds_ago)).strftime("%Y-%m-%d %H:%M:%S")
    cur = cn.cursor()
    try:
        cur.execute("UPDATE todo SET meta = JSON_SET(IFNULL(meta, JSON_OBJECT()), '$.eta_at', %s) WHERE id = %s",
                    (due, card))
    finally:
        cur.close()
    cn.commit()


def _run_time(cn, desk: str, wid: str, start_ago: int, end_ago: int) -> None:
    key = f"task:{desk}:{wid}"
    _at(cn, "join_key = %s AND reason = 'tw_start'", (key,), start_ago)
    _at(cn, "join_key = %s AND reason IN ('tw_finished', 'tw_failed')", (key,), end_ago)


def _card(w, roster: str, desk: str) -> tuple[str, int]:
    from agent_coord.server.records import todo as rec_todo

    need = "n1450-" + uuid.uuid4().hex[:6]
    w.ok(["create", "todo", roster, need, "--detail", "card for card 1450"], desk=desk)
    return need, int(rec_todo.find(w.cn, roster, need)["id"])


class Scenario:
    pass


@pytest.fixture(scope="module")
def s(w):  # noqa: F811 - the w fixture is imported above and used as an argument here
    s = Scenario()
    s.w = w
    tag = uuid.uuid4().hex[:4]
    s.a, s.b, s.c, s.d = (_joined(w, f"d1450-{x}-{tag}") for x in "abcd")
    seed_names(w.cn, (FX_ROSTER, "roster"))
    cards = [_card(w, R, s.b) for _ in range(4)]
    s.need = {i: n for n, i in cards}
    (n1, c1), (n2, c2), (n3, c3), (n4, c4) = cards
    s.c1, s.c2, s.c3, s.c4 = c1, c2, c3, c4
    for n, _ in cards:
        w.ok(["claim", R, n], desk=s.a)
    w.ok(["pass", R, n1], desk=s.a)
    w.ok(["pass", R, n2], desk=s.a)
    w.ok(["pass", R, n4], desk=s.a)
    w.ok(["pass", R, n4, "--back"], desk=s.b)  # the asker sends c4 back: it is claimed by a again
    cn = w.cn
    # claim to pass: c1 30 min, c2 90 min, c4 60 min. c1 met its ETA, c2 missed it, c4 has none.
    for card, claim_ago, pass_ago in ((c1, 10800, 9000), (c2, 18000, 12600), (c4, 7200, 3600)):
        _card_time(cn, card, "claim", claim_ago)
        _card_time(cn, card, "pass_ship", pass_ago)
    _card_time(cn, c3, "claim", 86400)
    _eta(cn, c1, 3600)
    _eta(cn, c2, 14400)
    # a card passed 10 days ago: inside 30d only
    n5, c5 = _card(w, R, s.b)
    w.ok(["claim", R, n5], desk=s.c)
    w.ok(["pass", R, n5], desk=s.c)
    _card_time(cn, c5, "claim", 10 * 86400 + 3600)
    _card_time(cn, c5, "pass_ship", 10 * 86400)
    s.c5 = c5
    # a fixture roster is left out
    nf, cf = _card(w, FX_ROSTER, s.b)
    w.ok(["claim", FX_ROSTER, nf], desk=s.d)
    w.ok(["pass", FX_ROSTER, nf], desk=s.d)
    # tw runs of a: r1 ok (card c1), r2 usage (c1), r3 git_fatal (c2), r4 live, r5 usage (c2)
    w.monkey = pytest.MonkeyPatch()
    w.monkey.setattr("agent_coord.server.wake.post_desk", lambda *a, **k: None)
    _tw(w, s.a, "r1", "start", card=c1, cmd="pytest")
    _tw(w, s.a, "r1", "exit", exit_code=0, bytes_in=10, bytes_out=20)
    _tw(w, s.a, "r2", "start", card=c1, cmd="pytest")
    _tw(w, s.a, "r2", "exit", exit_code=4, bytes_in=1, bytes_out=2)
    _tw(w, s.a, "r3", "start", card=c2, cmd="git push")
    _tw(w, s.a, "r3", "exit", exit_code=128)
    _tw(w, s.a, "r4", "start")
    _tw(w, s.a, "r5", "start", card=c2, cmd="pytest")
    _tw(w, s.a, "r5", "exit", exit_code=4)
    _run_time(cn, s.a, "r1", 10000, 9400)  # 10 min
    _run_time(cn, s.a, "r2", 9000, 8700)  # 5 min
    # a keeps one hold and sent one letter
    w.ok(["hold", "h1450-" + tag], desk=s.a)
    w.letter(to=s.b, desk=s.a)
    yield s
    w.monkey.undo()


def _row(report: dict, desk: str) -> dict:
    rows = [d for d in report["desks"] if d["desk"] == desk]
    assert len(rows) == 1, report
    return rows[0]


def test_counts_for_one_desk(s):
    got = desk_report.read(s.w.cn, desks=[s.a])
    assert got["window"] == "7d" and got["n"] == 1 and got["truncated"] is False
    row = _row(got, s.a)
    assert row["cards"] == {
        "claimed": 4, "passed": 3, "still_claimed": 2, "passed_back": 1,
        "claim_to_pass_minutes": {"n": 3, "median": 60.0, "p90": 90.0},
        "eta": {"hit": 1, "missed": 1, "unset": 1, "hit_rate": 0.5},
    }
    assert row["tw_runs"] == {
        "started": 5, "finished": 1, "failed": 3, "stale": 0, "cleared": 0, "still_running": 1,
        "failed_kinds": [{"kind": "usage", "runs": 2}, {"kind": "git_fatal", "runs": 1}],
    }
    assert row["holds_now"] == 1 and row["letters_sent"] == 1
    assert "card_rows" not in row


def test_the_window_cuts_old_passes(s):
    assert _row(desk_report.read(s.w.cn, desks=[s.c]), s.c)["cards"]["passed"] == 0
    old = _row(desk_report.read(s.w.cn, window="30d", desks=[s.c]), s.c)["cards"]
    assert old["passed"] == 1 and old["claim_to_pass_minutes"]["median"] == 60.0
    assert old["eta"]["unset"] == 1


def test_a_fixture_roster_is_left_out(s):
    row = _row(desk_report.read(s.w.cn, desks=[s.d]), s.d)
    assert row["cards"]["claimed"] == 0 and row["cards"]["passed"] == 0
    assert row["cards"]["claim_to_pass_minutes"] == {"n": 0, "median": None, "p90": None}


def test_card_rows_sort_newest_first_and_carry_their_runs(s):
    row = _row(desk_report.read(s.w.cn, desks=[s.a], cards=True), s.a)
    assert row["cards_total"] == 4
    ids = [c["card"] for c in row["card_rows"]]
    # newest first: c4 passed 1h ago then claimed again, c1 passed 2.5h ago, c2 3.5h ago, c3 never passed (claimed 1d ago)
    assert ids == [s.c4, s.c1, s.c2, s.c3]
    by = {c["card"]: c for c in row["card_rows"]}
    assert by[s.c1]["eta_result"] == "hit" and by[s.c1]["claim_to_pass_minutes"] == 30.0
    assert by[s.c2]["eta_result"] == "missed" and by[s.c2]["claim_to_pass_minutes"] == 90.0
    assert by[s.c4]["eta_result"] == "unset" and by[s.c4]["passed_back"] == 1 and by[s.c4]["status"] == "claimed"
    assert by[s.c3]["eta_result"] == "open" and by[s.c3]["status"] == "claimed" and by[s.c3]["passed_at"] is None
    assert by[s.c1]["need"] == s.need[s.c1] and by[s.c1]["roster"] == R
    assert by[s.c1]["tw_runs"] == {
        "started": 2, "finished": 1, "failed": 1, "stale": 0, "cleared": 0, "still_running": 0,
        "run_minutes": 15.0, "bytes_in": 11, "bytes_out": 22,
    }
    assert by[s.c2]["tw_runs"]["failed"] == 2 and by[s.c3]["tw_runs"]["started"] == 0


def test_card_limit_cuts_the_list_and_cards_total_says_so(s):
    row = _row(desk_report.read(s.w.cn, desks=[s.a], cards=True, card_limit=2), s.a)
    assert row["cards_total"] == 4 and len(row["card_rows"]) == 2


def test_no_filter_lists_only_desks_with_activity_most_passes_first(s):
    got = desk_report.read(s.w.cn)
    names = [d["desk"] for d in got["desks"]]
    assert s.a in names
    passed = [d["cards"]["passed"] for d in got["desks"]]
    assert passed == sorted(passed, reverse=True)
    quiet = _joined(s.w, "d1450-quiet-" + uuid.uuid4().hex[:4])
    assert quiet not in [d["desk"] for d in desk_report.read(s.w.cn)["desks"]]
    only = desk_report.read(s.w.cn, desks=[quiet])
    assert only["n"] == 1 and _row(only, quiet)["cards"]["passed"] == 0


def test_bad_inputs_are_refused(s):
    for kw, text in (({"window": "2d"}, "window="), ({"card_limit": 0}, "card_limit="),
                     ({"card_limit": 201}, "card_limit="), ({"desks": ["no-such-desk-1450"]}, "no desk")):
        with pytest.raises(ValueError, match=text):
            desk_report.read(s.w.cn, **kw)


def test_the_cli_and_the_endpoint_answer_alike(s, wall):
    cli = s.w.ok(["report", "desk", "--who", s.a, "--cards"])
    code, api = _get(wall, f"/api/v1/desk-report?desks={s.a}&cards=1")
    assert code == 200, api
    for body in (cli, api):
        # Both ends come from the clock at call time, so a second can pass between the two calls.
        body.pop("until")
        body.pop("since")
    assert cli == api
    row = _row(api, s.a)
    assert row["live"]["running_runs"] == 1 and row["live"]["reach"] in ("connect", "wake", "offline")
    assert set(row["live"]) == {"reach", "alive", "running_runs", "sessions"}
    assert row["live"]["sessions"] == 0
    code, wide = _get(wall, "/api/v1/desk-report?window=30d")
    assert code == 200 and wide["window"] == "30d" and _row(wide, s.c)["cards"]["passed"] == 1


def test_the_endpoint_refuses_bad_params_with_400(s, wall):
    base = "/api/v1/desk-report"
    for url, text in (
        (base + "?window=3d", "window="),
        (base + "?bogus=1", "no param bogus"),
        (base + "?cards=2", "cards= is 0 or 1"),
        (base + "?card_limit=x", "card_limit="),
        (base + "?card_limit=0&cards=1", "card_limit="),
        (base + "?desks=,", "desks="),
        (base + "?desks=no-such-desk-1450", "no desk"),
    ):
        code, got = _get(wall, url)
        assert code == 400 and text in got["error"], (url, code, got)
        assert got["error"].startswith("GET /api/v1/desk-report"), got


def test_a_named_quiet_desk_has_zeros_and_no_cards(s):
    quiet = _joined(s.w, "d1450-zero-" + uuid.uuid4().hex[:4])
    row = _row(desk_report.read(s.w.cn, desks=[quiet], cards=True), quiet)
    assert row["cards"] == {
        "claimed": 0, "passed": 0, "still_claimed": 0, "passed_back": 0,
        "claim_to_pass_minutes": {"n": 0, "median": None, "p90": None},
        "eta": {"hit": 0, "missed": 0, "unset": 0, "hit_rate": None},
    }
    assert row["tw_runs"]["failed_kinds"] == [] and row["tw_runs"]["started"] == 0
    assert row["cards_total"] == 0 and row["card_rows"] == []


def test_the_desk_list_is_capped_and_says_so(s, monkeypatch):
    monkeypatch.setattr(desk_report, "DESKS_CAP", 1)
    got = desk_report.read(s.w.cn, desks=[s.a, s.c])
    assert got["n"] == 2 and got["truncated"] is True and [d["desk"] for d in got["desks"]] == [s.a]


def test_the_cli_names_a_desk_that_does_not_exist(s):
    code, out, err = s.w.run(["report", "desk", "--who", "no-such-desk-1450"])
    assert code == 1 and "report desk: no desk no-such-desk-1450" in (out + err)


def test_the_cli_refuses_a_card_limit_without_cards_and_a_missing_kind(s):
    code, out, err = s.w.run(["report", "desk", "--card-limit", "5"])
    assert code != 0 and "--card-limit goes with --cards" in (out + err)
    code, out, err = s.w.run(["report"])
    assert code == 2


def _shape(x):
    if isinstance(x, dict):
        return {k: _shape(v) for k, v in sorted(x.items())}
    if isinstance(x, list):
        return [_shape(x[0])] if x else []
    return type(x).__name__ if x is not None else "null"


def test_the_contract_sample_has_the_real_keys(s):
    """The first json block under '## Sample response' in the contract is a real response, key for key."""
    text = DOC.read_text(encoding="utf-8")
    block = re.search(r"## Sample response\n.*?```json\n(.*?)```", text, re.S)
    assert block, "contract has no Sample response block"
    sample = json.loads(block.group(1))
    real = desk_report.read(s.w.cn, desks=[s.a], cards=True)
    real["desks"][0]["live"] = {"reach": "", "alive": False, "running_runs": 0, "sessions": 0}

    def keys(d):
        return set(d)

    assert keys(sample) == keys(real)
    assert keys(sample["desks"][0]) == keys(real["desks"][0])
    assert keys(sample["desks"][0]["cards"]) == keys(real["desks"][0]["cards"])
    assert keys(sample["desks"][0]["cards"]["eta"]) == keys(real["desks"][0]["cards"]["eta"])
    assert keys(sample["desks"][0]["tw_runs"]) == keys(real["desks"][0]["tw_runs"])
    assert keys(sample["desks"][0]["card_rows"][0]) == keys(real["desks"][0]["card_rows"][0])
    assert keys(sample["desks"][0]["card_rows"][0]["tw_runs"]) == keys(real["desks"][0]["card_rows"][0]["tw_runs"])
    assert keys(sample["desks"][0]["live"]) == keys(real["desks"][0]["live"])
