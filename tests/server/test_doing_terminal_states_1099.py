# -*- coding: utf-8 -*-
"""Card 1099: the doing terminal states are written twice in SQL until the edge list has one
source (follow-up 2): MILL_DOING_LIVE and the locking re-check in mill_doing_clear_live. They
must name the same states."""
from __future__ import annotations

import re
from pathlib import Path

SQL = Path(__file__).resolve().parents[2] / "agent_coord" / "server" / "sql" / "sp_doing.sql"


def _body(text: str, head: str) -> str:
    i = text.index(head)
    return text[i:text.index("END //", i)]


def _states(body: str) -> set[str]:
    lists = re.findall(r"to_state\s+IN\s*\(([^)]*)\)", body, re.I)
    assert len(lists) == 1, lists
    return set(re.findall(r"'([a-z_]+)'", lists[0]))


def test_clear_live_recheck_names_the_same_terminal_states_as_mill_doing_live() -> None:
    text = SQL.read_text(encoding="utf-8")
    live = _states(_body(text, "CREATE FUNCTION MILL_DOING_LIVE("))
    recheck = _states(_body(text, "CREATE PROCEDURE mill_doing_clear_live("))
    assert live, "MILL_DOING_LIVE lists no terminal state"
    assert recheck == live, (sorted(recheck), sorted(live))
