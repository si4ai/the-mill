"""Card 1461: mill unpark attaches parent and updates status in one request_tx."""
from __future__ import annotations

import pytest

from agent_coord.server.api.mill.rpc.cards.lifecycle import _h_unpark
from agent_coord.server.records import db as rec_db
from agent_coord.server.records import todo as rec_todo
from agent_coord.server.records import tree as rec_tree


class _FakeTxCn:
    def __init__(self) -> None:
        self.commits = 0
        self.rollbacks = 0

    def cursor(self):
        class _C:
            def execute(self, *_a, **_k):
                return None

            def close(self):
                return None

        return _C()

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1


class _FakeBook:
    def __init__(self, cn) -> None:
        self._cn = cn


def test_unpark_rolls_back_attach_when_status_update_fails(monkeypatch) -> None:
    cn = _FakeTxCn()
    book = _FakeBook(cn)
    attached_in_tx: list[bool] = []

    monkeypatch.setattr(rec_todo, "find", lambda *_a, **_k: {"id": 42, "status": "parked"})
    monkeypatch.setattr("agent_coord.server.records.label._activity_live", lambda *_a, **_k: True)

    def fake_tree_add(c, *_a, **_k):
        attached_in_tx.append(rec_db.in_request_tx(c))
        return {"op": "added"}

    def fake_update(c, *_a, **_k):
        assert rec_db.in_request_tx(c)
        raise RuntimeError("simulated crash after tree add")

    monkeypatch.setattr(rec_tree, "add", fake_tree_add)
    monkeypatch.setattr(rec_tree, "has_parent", lambda *_a, **_k: True)
    monkeypatch.setattr(rec_todo, "update", fake_update)

    with pytest.raises(RuntimeError, match="simulated crash"):
        _h_unpark(
            book,
            {"need": "c1461", "parent_type": "mail", "parent_id": 7},
            "the-mill",
            "builder",
        )

    assert attached_in_tx == [True]
    assert cn.commits == 0
    assert cn.rollbacks >= 1
