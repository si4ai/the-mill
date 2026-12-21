"""Card 1612: default mill inbox collapses the rooms catch-up directory to one summary line."""
from __future__ import annotations

import json
from types import SimpleNamespace

from agent_coord.__main__ import _build_parser
from agent_coord.client import http


def _letter(mid, tree="", root=0):
    row = {"id": mid, "body": "x", "mail_tos": []}
    if tree:
        row["tree"] = tree
        row["root_id"] = root
        row["root_type"] = "mail"
    return row


def _stash(monkeypatch, tmp_path, desk, rows):
    monkeypatch.setenv("AGENT_COORD_MILL_HOME", str(tmp_path))
    http.save_inbox_rooms(desk, rows)
    monkeypatch.setattr(
        "agent_coord.client.outbound.body_from_args",
        lambda args: {"verb": "inbox", "owner": desk},
    )


def _inbox(monkeypatch, capsys, result, **kw):
    reply = {"id": "r", "ok": True, "mill": "0", "result": result, "sync": []}
    monkeypatch.setattr(http, "mill_http_call", lambda body: reply)
    base = dict(cmd="inbox", raw=False)
    base.update(kw)
    rc = http.mill_http_from_args(SimpleNamespace(**base))
    return rc, capsys.readouterr().out


def _many_rooms(n_named=19, n_hex=138):
    rows = [
        {"tree": f"named-room-{i:02d}", "root_id": 100 + i, "letters": 2, "catch_up": f"mill mail-thread {500 + i}"}
        for i in range(n_named)
    ]
    rows += [
        {"tree": f"{0xA000000000 + i:010x}", "root_id": 2000 + i, "letters": 1, "catch_up": f"mill mail-thread {3000 + i}"}
        for i in range(n_hex)
    ]
    return sorted(rows, key=lambda r: r["root_id"])


def test_default_inbox_collapses_rooms_and_keeps_unread(monkeypatch, capsys, tmp_path):
    _stash(monkeypatch, tmp_path, "d1612", _many_rooms())
    unread = [_letter(700, "named-room-03", 103), _letter(701)]
    rc, out = _inbox(monkeypatch, capsys, unread)
    assert rc == 0
    obj = json.loads(out)
    assert obj["rooms"] == (
        "157 rooms (19 named, 138 unnamed hex threads); 1 on this inbox; "
        "list: mill rooms, or mill inbox --rooms for the full list"
    )
    ids = sorted(r["id"] for g in obj["result"]["groups"] for r in g["items"])
    assert ids == [700, 701]
    assert len(out.encode("utf-8")) < 2000
    out.encode("ascii")
    # The stash still holds every room for --rooms.
    assert len(http.load_inbox_rooms("d1612")) == 157


def test_rooms_flag_restores_full_list(monkeypatch, capsys, tmp_path):
    stashed = _many_rooms()
    _stash(monkeypatch, tmp_path, "d1612", stashed)
    rc, out = _inbox(monkeypatch, capsys, [_letter(701)], rooms=True)
    assert rc == 0
    assert json.loads(out)["rooms"] == stashed


def test_zero_rooms_adds_no_rooms_key(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("AGENT_COORD_MILL_HOME", str(tmp_path))
    monkeypatch.setattr(
        "agent_coord.client.outbound.body_from_args", lambda args: {"verb": "inbox", "owner": "d0"}
    )
    _, out = _inbox(monkeypatch, capsys, [_letter(5)])
    assert "rooms" not in json.loads(out)
    _, out = _inbox(monkeypatch, capsys, [], rooms=True)
    assert "rooms" not in json.loads(out)


def test_named_vs_unnamed_counts(monkeypatch, capsys, tmp_path):
    one = [{"tree": "build-room", "root_id": 191, "letters": 1, "catch_up": "mill mail-thread 191"}]
    _stash(monkeypatch, tmp_path, "d1", one)
    _, out = _inbox(monkeypatch, capsys, [_letter(191, "build-room", 191)])
    assert json.loads(out)["rooms"] == (
        "1 room (1 named, 0 unnamed hex threads); 1 on this inbox; "
        "list: mill rooms, or mill inbox --rooms for the full list"
    )
    hexes = _many_rooms(n_named=0, n_hex=3)
    _stash(monkeypatch, tmp_path, "d2", hexes)
    _, out = _inbox(monkeypatch, capsys, [])
    assert json.loads(out)["rooms"] == (
        "3 rooms (0 named, 3 unnamed hex threads); 0 on this inbox; "
        "list: mill rooms, or mill inbox --rooms for the full list"
    )


def test_raw_still_has_no_rooms(monkeypatch, capsys, tmp_path):
    _stash(monkeypatch, tmp_path, "d1612", _many_rooms())
    _, out = _inbox(monkeypatch, capsys, [_letter(701)], raw=True)
    assert json.loads(out) == [_letter(701)]


def test_summary_is_deterministic():
    rooms = _many_rooms(2, 3)
    page = [rooms[0]]
    a = http.inbox_rooms_summary(rooms, page)
    b = http.inbox_rooms_summary(list(reversed(rooms)), page)
    assert a == b
    assert a.startswith("5 rooms (2 named, 3 unnamed hex threads); 1 on this inbox;")


def test_parser_inbox_rooms_flag():
    p = _build_parser()
    assert p.parse_args(["inbox", "--rooms"]).rooms is True
    assert p.parse_args(["inbox"]).rooms is False
