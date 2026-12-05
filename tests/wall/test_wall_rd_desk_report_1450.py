"""Card 1450, slice 1: DESKS > Report paints GET /api/v1/desk-report (docs/protocol/desk-report.md).

One row per desk, in the server order: passed, still claimed, claim to pass (median and p90), the
ETA hit rate, passed back, tw runs finished / failed / stale and the top failed kinds. Each column
has a plain label and a tip, and a "?" list says what every number means. A 1d / 7d / 30d toggle
picks the window. Clicking a desk lists its cards (cards=1&desks=D), with run time and bytes one
level down. Not a grade: amber marks failed runs only, nothing is red. A number the server did not
send reads "not sent", never 0; no data, an older office and an error are said in words. Every
server string goes through h(). The rows come from the contract's own sample (fixture). Runs in Node.
"""
from __future__ import annotations

import copy
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
RD = REPO / "agent_coord" / "web" / "wall_ui" / "default" / "rd"
BOARD = REPO / "agent_coord" / "web" / "wall_ui" / "default" / "board.html"
DOC = REPO / "docs" / "protocol" / "desk-report.md"
FIXTURE = json.loads((Path(__file__).with_name("desk_report_1450_fixture.json")).read_text(encoding="utf-8"))
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node not installed")

SCRIPT = r"""
require(process.argv[1] + '/rd-model.js');
require(process.argv[1] + '/rd-view.js');
const R = WallRd, V = WallRdView;
const a = JSON.parse(process.argv[2]);
const m = R.deskReport(a.rep, a.cards || {}, a.opts || {});
console.log(JSON.stringify({m: m, html: V.deskReport(m), win: V.drWin(m.win)}));
"""


def paint(rep, cards=None, **opts) -> dict:
    arg = json.dumps({"rep": rep, "cards": cards or {}, "opts": opts})
    out = subprocess.run([NODE, "-e", SCRIPT, "--", str(RD), arg], capture_output=True, text=True, encoding="utf-8", check=True, timeout=30)
    return json.loads(out.stdout)


def ok(body) -> dict:
    return {"state": "ok", "body": body}


def rows_only() -> dict:
    """The sample as the window read sends it (cards=0: no cards_total, no card_rows)."""
    body = copy.deepcopy(FIXTURE)
    for d in body["desks"]:
        d.pop("cards_total", None)
        d.pop("card_rows", None)
    return body


def idle_desk(name: str = "validator") -> dict:
    """A named desk that did nothing (the contract's empty case): zeros, nulls, empty kinds."""
    return {"desk": name, "cards": {"claimed": 0, "passed": 0, "still_claimed": 0, "passed_back": 0,
                                    "claim_to_pass_minutes": {"n": 0, "median": None, "p90": None},
                                    "eta": {"hit": 0, "missed": 0, "unset": 0, "hit_rate": None}},
            "tw_runs": {"started": 0, "finished": 0, "failed": 0, "stale": 0, "cleared": 0, "still_running": 0, "failed_kinds": []},
            "holds_now": 0, "letters_sent": 0, "live": {"reach": "wake", "alive": False, "running_runs": 0, "sessions": 0}}


def row_html(html: str, desk: str) -> str:
    part = html.split('data-rd-dr-desk="' + desk + '"', 1)[1]
    return part.split('<tbody class="rd-dr-desk-rows', 1)[0]


@needs_node
def test_one_row_per_desk_with_the_asked_numbers_labelled():
    got = paint(ok(rows_only()))
    html, m = got["html"], got["m"]
    assert [r["desk"] for r in m["rows"]] == ["builder"]
    for label in ("Passed", "Still claimed", "Claim to pass", "ETA hit rate", "Passed back", "tw runs", "Top failed kinds"):
        assert re.search(r'<th scope="col" title="[^"]{20,}">' + re.escape(label) + "</th>", html), label
    row = row_html(html, "builder")
    assert "<b>3</b>" in row and "4 claimed" in row, "passed, with the claims under it"
    assert "<b>2</b>" in row, "still claimed"
    assert "<b>1h</b>" in row and "p90 1h 30m" in row and "n=3" in row, "median and p90 claim to pass"
    assert "<b>50%</b>" in row and "1 hit" in row and "1 missed" in row and "1 no ETA" in row
    assert "<b>1</b>" in row, "passed back"
    assert re.search(r"1 <span class=\"rd-dr-unit\">finished</span>.*rd-dr-amb\">3</span>.*0 <span class=\"rd-dr-unit\">stale</span>", row)
    assert "5 runs started" in row
    assert row.index("usage (exit 4) <b>2</b>") < row.index("git (exit 128) <b>1</b>"), "kinds in the server order"
    assert "offline" in row, "reach now"
    assert "What these numbers mean" in html and "not a grade" in html
    assert "bytes" not in row.lower() and "run time" not in row.lower(), "bytes stay one level down"


@needs_node
def test_the_window_toggle_offers_1d_7d_30d_and_names_the_window():
    for w, words in (("1d", "last 24 hours"), ("7d", "last 7 days"), ("30d", "last 30 days")):
        got = paint(ok(rows_only()), win=w)
        assert re.findall(r'data-rd-dr-win="(\w+)"', got["win"]) == ["1d", "7d", "30d"]
        assert f'data-rd-dr-win="{w}" class="on" aria-pressed="true"' in got["win"]
        assert words in got["html"]
    assert paint(ok(rows_only()), win="bogus")["m"]["win"] == "7d"


@needs_node
def test_expanding_a_desk_lists_its_cards_with_bytes_and_run_time():
    cards = {"builder": ok(FIXTURE)}
    got = paint(ok(rows_only()), cards, open={"builder": True})
    row = row_html(got["html"], "builder")
    assert 'aria-expanded="true"' in got["html"]
    assert 'data-rd-sel="todo-1450">#1450</a>' in row and "fix-login-error" in row and "add-retry" in row
    assert ">hit</td>" in row and ">open</td>" in row
    assert "11 B / 22 B" in row and "15m" in row, "bytes and run time live in the card rows"
    assert "not passed" in row, "a held card has no pass"
    assert "Newest 2 of 4 cards." in row and 'data-rd-dr-more="builder"' in row
    assert "1 hold kept" in row and "1 letter sent" in row and "1 live tw run" in row
    shut = paint(ok(rows_only()), cards)["html"]
    assert "rd-dr-cards" not in shut and 'aria-expanded="false"' in shut


@needs_node
def test_card_list_states_are_said_in_words():
    loading = paint(ok(rows_only()), {}, open={"builder": True})["html"]
    assert "Loading this desk\u2019s cards" in loading
    none = copy.deepcopy(FIXTURE)
    none["desks"][0]["cards_total"], none["desks"][0]["card_rows"] = 0, []
    assert "No card passed or held" in paint(ok(rows_only()), {"builder": ok(none)}, open={"builder": True})["html"]
    err = paint(ok(rows_only()), {"builder": {"state": "error", "error": "no desk builder"}}, open={"builder": True})["html"]
    assert "could not list the cards: no desk builder" in err


@needs_node
def test_no_data_is_said_never_painted_as_zero():
    empty = paint(ok({"window": "7d", "since": FIXTURE["since"], "until": FIXTURE["until"], "n": 0, "truncated": False, "desks": []}))
    assert empty["m"]["state"] == "empty" and "No desk claimed a card, ran tw or sent a letter in the last 7 days." in empty["html"]
    body = rows_only()
    body["desks"].append(idle_desk())
    row = row_html(paint(ok(body))["html"], "validator")
    assert "no pass timed" in row and "none judged" in row and "no tw runs" in row and "no failed runs" in row
    assert "0%" not in row and "NaN" not in row and "null" not in row
    gone = rows_only()
    for k in ("holds_now", "letters_sent"):
        gone["desks"][0].pop(k)
    gone["desks"][0]["cards"].pop("passed")
    gone["desks"][0]["cards"]["eta"]["hit_rate"] = None
    m = paint(ok(gone))
    assert m["m"]["rows"][0]["passed"] is None and m["m"]["rows"][0]["holds"] is None
    row = row_html(m["html"], "builder")
    assert "not sent" in row and "<b>3</b>" not in row and "none judged" in row
    held = paint(ok(gone), {"builder": ok(FIXTURE)}, open={"builder": True})["html"]
    assert "holds not sent" in held


@needs_node
def test_loading_an_older_office_and_errors_in_words():
    assert "Loading the desk report" in paint(None)["html"]
    assert "does not send the desk report yet" in paint({"state": "old"})["html"]
    err = paint({"state": "error", "error": "GET /api/v1/desk-report: bad window"})["html"]
    assert "could not read the desk report: GET /api/v1/desk-report: bad window" in err
    assert "could not read the desk report just now" in paint({"state": "error", "error": ""})["html"]


@needs_node
def test_every_server_string_is_escaped():
    """Fails if h() is dropped from a server string: desk, reach, kind, card fields, an error."""
    bad = "<img src=x onerror=alert(1)>"
    body = rows_only()
    d = body["desks"][0]
    d["desk"] = bad
    d["live"]["reach"] = bad
    d["tw_runs"]["failed_kinds"][0]["kind"] = bad
    cards = copy.deepcopy(FIXTURE)
    c = cards["desks"][0]
    c["desk"] = bad
    for k in ("roster", "need", "status", "eta_result"):
        c["card_rows"][0][k] = bad
    got = paint(ok(body), {bad: ok(cards)}, open={bad: True})["html"]
    assert "<img" not in got and "&lt;img src=x onerror=alert(1)&gt;" in got
    assert got.count("&lt;img") >= 8
    err = paint({"state": "error", "error": "<script>x</script>"})["html"]
    assert "<script>" not in err and "&lt;script&gt;" in err
    cerr = paint(ok(rows_only()), {"builder": {"state": "error", "error": bad}}, open={"builder": True})["html"]
    assert "<img" not in cerr


@needs_node
def test_a_rail_pick_shows_only_its_desks_and_says_so():
    body = rows_only()
    body["desks"].append(idle_desk())
    got = paint(ok(body), only={"validator": 1})
    assert [r["desk"] for r in got["m"]["rows"]] == ["validator"]
    assert "1 desk outside this pick not shown." in got["html"]
    trunc = rows_only()
    trunc["n"], trunc["truncated"] = 240, True
    assert "Showing the first 1 of 240 desks." in paint(ok(trunc))["html"]


def test_not_a_grade_no_red_in_the_report_styles():
    css = (RD / "rd.css").read_text(encoding="utf-8")
    lines = [ln for ln in css.splitlines() if "rd-dr" in ln]
    assert lines and not any("--red" in ln or "#f" in ln.lower() for ln in lines)
    assert any("--amber" in ln for ln in lines)


def test_the_app_reads_the_endpoint_and_keeps_the_view():
    app = (RD / "rd-app.js").read_text(encoding="utf-8")
    assert '"/api/v1/desk-report?window=" + w' in app
    assert '"&desks=" + encodeURIComponent(desk) + "&cards=1&card_limit=" + lim' in app
    assert '{ key: "desks", label: "Desks" }, { key: "report", label: "Report" }' in app
    assert '"rd-desks-view"' in app and '"rd-dr-win"' in app and '"desk-report": "desks"' in app
    assert "[data-rd-dr-win]" in app and "[data-rd-dr-desk]" in app and "[data-rd-dr-more]" in app


def test_board_pins_move_together():
    html = BOARD.read_text(encoding="utf-8")
    pins = set(re.findall(r'/rd/rd(?:-model|-view|-app)?\.(?:js|css)\?v=wow(\d+)', html))
    assert len(pins) == 1 and int(pins.pop()) > 385, "the four rd pins move together, past the card 1303 pin"


@pytest.mark.skipif(not DOC.exists(), reason="the contract doc lands with the endpoint (PR 586)")
def test_the_fixture_is_the_contract_sample():
    text = DOC.read_text(encoding="utf-8").split("## Sample response", 1)[1]
    sample = json.loads(re.search(r"```json\n(.*?)\n```", text, re.S).group(1))
    assert sample == FIXTURE
