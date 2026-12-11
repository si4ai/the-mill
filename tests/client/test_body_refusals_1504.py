"""Card 1504: every replace-body refusal is one line with its cause and next step, and a read always stamps.

The never-read refusal names the desk and the stamp file it checked. A read made while the sitting connect
was still starting (`mill connect DESK & mill todo ...`) used to save no stamp, because the desk was looked up
before the connect was up; the later replace-body then refused with "read it first".
"""
from __future__ import annotations

import pytest

from agent_coord.__main__ import _build_parser
from agent_coord.client import body_read
from agent_coord.client.outbound import body_from_args
from agent_coord.helpers.errors import CoordError
from agent_coord.server.api.mill.rpc import _h_replace_body

CODES = ["body:rights", "body:no_desk", "body:no_such_item", "body:deleted", "body:type", "body:no_text"]


def _parse(argv):
    return _build_parser().parse_args(argv)


@pytest.mark.parametrize("code", CODES)
def test_each_code_is_one_line_with_cause_and_next_step(code):
    line = body_read.refusal_line(code, "todo", 1501, "the-mill")
    assert line.startswith(code + ": ")
    assert "\n" not in line
    assert "Nothing was written" in line and "Next: " in line


def test_rights_says_who_may_edit_and_stale_says_reread_and_connect_codes_say_connect():
    assert "creator or an Admin" in body_read.refusal_line("body:rights", "todo", 9)
    assert "limited trust" in body_read.refusal_line("body:rights", "mail", 9)
    assert "mill connect DESK" in body_read.refusal_line("body:no_desk", "todo", 9)
    assert "mill todo the-mill 9" in body_read.refusal_line("body:no_such_item", "todo", 9, "the-mill")
    assert "read it again" in body_read.map_refusal("body:stale", "todo", 9, "the-mill")


@pytest.mark.parametrize("code", CODES)
def test_map_refusal_turns_the_bare_code_into_its_line(code):
    assert body_read.map_refusal(code, "todo", 5, "the-mill") == body_read.refusal_line(code, "todo", 5, "the-mill")


def test_sentences_the_office_already_wrote_are_left_alone():
    unchanged = body_read.UNCHANGED
    assert body_read.map_refusal(unchanged, "todo", 5) == unchanged
    order = "body:order: order is newest or oldest"
    assert body_read.map_refusal(order, "todo", 5) == order
    assert body_read.map_refusal("some other error", "todo", 5) == "some other error"


def test_never_read_names_the_desk_and_the_stamp_file(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_COORD_MILL_HOME", str(tmp_path))
    line = body_read.never_read("todo", 1501, "gardener")
    assert "read it first: mill todo ROSTER 1501" in line
    assert "desk gardener" in line
    assert str(tmp_path / "body-read" / "gardener.json") in line
    assert "\n" not in line


def test_never_read_with_no_desk_says_connect():
    line = body_read.never_read("todo", 1501, "")
    assert "no connected desk" in line and "mill connect DESK" in line and "--desk DESK" in line
    assert "(checked" not in line


def test_client_side_refusals_are_the_lines():
    with pytest.raises(CoordError, match=r"^body:no_text: the new text is empty.*Next: "):
        body_from_args(_parse(["replace-body", "mail", "3", ""]))


def test_server_side_early_refusals_are_the_lines():
    base = {"type": "todo", "id": 7, "body": "x", "owner": "a"}
    with pytest.raises(CoordError, match=r"^body:type: .*Next: "):
        _h_replace_body(None, dict(base, type="hold"), "the-mill", "a")
    with pytest.raises(CoordError, match=r"^body:no_such_item: .*Next: "):
        _h_replace_body(None, dict(base, id=0), "the-mill", "a")
    with pytest.raises(CoordError, match=r"^body:no_text: .*Next: "):
        _h_replace_body(None, dict(base, body=""), "the-mill", "a")
    with pytest.raises(CoordError, match=r"^body:no_desk: .*mill connect DESK"):
        _h_replace_body(None, base, "the-mill", None)
    with pytest.raises(CoordError, match=r"^replace-body: read it first: .*desk a\. Nothing was written"):
        _h_replace_body(None, base, "the-mill", "a")


def test_a_read_while_the_connect_is_starting_is_stamped_under_the_sitting_desk(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_COORD_MILL_HOME", str(tmp_path))
    monkeypatch.setattr("agent_coord.client.ws.wait_for_sitting_desk", lambda: "gardener")
    args = _parse(["todo", "the-mill", "1501", "--full"])
    row = {"ok": True, "result": [{"id": 1501, "body_stamp": "2026-12-10 19:20:14.412059"}]}
    body_read.remember("", args, row)  # desk "": the connect was not up when the args were parsed
    assert body_read.load_stamp("gardener", "todo", 1501) == "2026-12-10 19:20:14.412059"


def test_a_read_with_no_connect_at_all_saves_nothing(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_COORD_MILL_HOME", str(tmp_path))
    monkeypatch.setattr("agent_coord.client.ws.wait_for_sitting_desk", lambda: "")
    args = _parse(["todo", "the-mill", "1501", "--full"])
    body_read.remember("", args, {"ok": True, "result": [{"id": 1501, "body_stamp": "2026-12-10 19:20:14"}]})
    assert not (tmp_path / "body-read").exists()


def test_replace_finds_the_stamp_when_the_connect_was_starting(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_COORD_MILL_HOME", str(tmp_path))
    monkeypatch.setattr("agent_coord.client.ws.wait_for_sitting_desk", lambda: "gardener")
    body_read.save_stamp("gardener", "todo", 1501, "2026-12-10 19:20:14.412059")
    body = {"verb": "replace-body", "type": "todo", "id": 1501, "body": "x", "owner": ""}
    body_read.prepare_replace(body)
    assert body["expected"] == "2026-12-10 19:20:14.412059"
