"""Card 1050: mill park ROSTER NEED parks an open/claimed card (asker or Admin only)."""
from __future__ import annotations

import pytest

from agent_coord.__main__ import _build_parser as build_parser
from agent_coord.helpers.errors import CoordError
from agent_coord.server.api.mill import rpc
from agent_coord.server.records import todo as rec_todo


class _FakeBook:
    _cn = object()


def _setup(monkeypatch, card: dict, *, admin: bool = False):
    updates: list[tuple] = []
    monkeypatch.setattr(rec_todo, "find", lambda *_a, **_k: dict(card))
    monkeypatch.setattr(rpc, "_desk_slug", lambda _cn, hit, *_k: hit.get("asker", ""))
    monkeypatch.setattr("agent_coord.server.admin.guard.is_role_admin", lambda *_a, **_k: admin)
    monkeypatch.setattr(rpc, "_poke", lambda *_a, **_k: None)

    def fake_update(cn, tid, who, **kw):
        updates.append((tid, who, kw))

    monkeypatch.setattr(rec_todo, "update", fake_update)
    return updates


def test_park_by_asker_moves_open_and_claimed_to_parked(monkeypatch) -> None:
    updates = _setup(monkeypatch, {"id": 11, "status": "claimed", "asker": "builder"})
    out = rpc.HANDLERS["park"](_FakeBook(), {"need": "c1050"}, "the-mill", "builder")
    assert out == {"ok": True, "need": "c1050", "status": "parked"}
    assert updates == [(11, "builder", {"status": "parked", "volunteer": "-"})]


def test_park_by_admin_allowed_for_other_asker(monkeypatch) -> None:
    updates = _setup(monkeypatch, {"id": 12, "status": "open", "asker": "gardener"}, admin=True)
    out = rpc.HANDLERS["park"](_FakeBook(), {"need": "c1050"}, "the-mill", "Admin")
    assert out == {"ok": True, "need": "c1050", "status": "parked"}
    assert len(updates) == 1


def test_park_refuses_non_asker_non_admin(monkeypatch) -> None:
    updates = _setup(monkeypatch, {"id": 13, "status": "open", "asker": "gardener"}, admin=False)
    with pytest.raises(CoordError, match="who-may: park"):
        rpc.HANDLERS["park"](_FakeBook(), {"need": "c1050"}, "the-mill", "builder")
    assert updates == []


def test_park_refuses_shipped_and_done(monkeypatch) -> None:
    for st in ("shipped", "done"):
        updates = _setup(monkeypatch, {"id": 14, "status": st, "asker": "builder"})
        with pytest.raises(CoordError, match="nothing changed"):
            rpc.HANDLERS["park"](_FakeBook(), {"need": "c1050"}, "the-mill", "builder")
        assert updates == []


def test_park_already_parked_is_idempotent(monkeypatch) -> None:
    updates = _setup(monkeypatch, {"id": 15, "status": "parked", "asker": "builder"})
    out = rpc.HANDLERS["park"](_FakeBook(), {"need": "c1050"}, "the-mill", "builder")
    assert out == {"ok": True, "need": "c1050", "status": "parked"}
    assert updates == []


def test_cli_parser_accepts_mill_park() -> None:
    ns = build_parser().parse_args(["park", "the-mill", "c1050"])
    assert getattr(ns, "cmd", getattr(ns, "command", "")) == "park"
    assert ns.project == "the-mill"
    assert ns.need == "c1050"
