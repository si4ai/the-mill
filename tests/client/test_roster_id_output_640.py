# -*- coding: utf-8 -*-
"""Card 640: desk output names a card's roster roster_id, never project_id."""
from __future__ import annotations

from agent_coord.client import todo_rows
from agent_coord.client.grouping import _keys_fn as key_fn


def _card(i, roster):
    return {"roster_id": roster, "need_id": f"need-{i}", "id": i, "status": "open", "volunteer": ""}


def test_short_rows_use_roster_id_when_the_page_spans_rosters():
    assert "roster_id" in todo_rows.SHORT_KEYS and "project_id" not in todo_rows.SHORT_KEYS
    rows = [_card(1, "the-mill"), _card(2, "Office")]
    part, block = todo_rows.cut(rows, 0)
    assert "roster" not in block
    short = todo_rows.short(part)
    assert [r["roster_id"] for r in short] == ["the-mill", "Office"]
    assert all("project_id" not in r for r in short)


def test_grouping_by_roster_reads_roster_id():
    fn = key_fn("todo", "roster")
    assert fn(_card(1, "the-mill")) == ["the-mill"]
