# -*- coding: utf-8 -*-
"""Card 1099: reload_routines skips the procedures of the five files that CALL
mill_transition_put (they install after the edge add), but never their functions.

reload_routines drops every function first, so a skipped file that lost its functions left a
book without MILL_CARD_MOVES, MILL_DOING_LIVE and the rest. Called directly on its own book, so
the result does not depend on which ensure path or test ran before.
"""
from __future__ import annotations

import re

import pytest

from agent_coord.install import migrate
from tests.beta_book import SQL_DIR

pytestmark = [pytest.mark.sql, pytest.mark.fresh_schema]


def _defined_functions() -> set[str]:
    want: set[str] = set()
    for path in sorted(p for p in SQL_DIR.glob("*.sql") if p.stem.startswith(("fn_", "sp_"))):
        for m in re.finditer(r"^CREATE\s+FUNCTION\s+(\w+)", path.read_text(encoding="utf-8-sig"), re.M | re.I):
            want.add(m.group(1).lower())
    return want


def _functions(cn) -> set[str]:
    cur = cn.cursor()
    try:
        cur.execute("SELECT LOWER(ROUTINE_NAME) FROM information_schema.ROUTINES"
                    " WHERE ROUTINE_SCHEMA = DATABASE() AND ROUTINE_TYPE = 'FUNCTION'")
        return {r[0] for r in cur.fetchall()}
    finally:
        cur.close()


def test_the_skipped_files_keep_their_functions(cn) -> None:
    want = _defined_functions()
    skipped = set()
    for name in migrate._SP_AFTER_EDGES:
        skipped |= {m.group(1).lower() for m in re.finditer(
            r"^CREATE\s+FUNCTION\s+(\w+)", (SQL_DIR / name).read_text(encoding="utf-8-sig"), re.M | re.I)}
    assert {"mill_card_moves", "mill_doing_live"} <= skipped
    migrate.reload_routines(cn, skip_files=migrate._SP_AFTER_EDGES)
    have = _functions(cn)
    assert want <= have, sorted(want - have)
