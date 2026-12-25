"""Card 1117: concurrent first-attach calls create at most one plan."""
from __future__ import annotations

import concurrent.futures
from pathlib import Path

import pytest

from agent_coord.server.records import db as rec_db
from agent_coord.server.records import name as rec_name
from agent_coord.server.records import todo as rec_todo


def test_sp_todo_and_sp_tree_use_locking_current_reads_for_parent_plan() -> None:
    sp_todo = Path("agent_coord/server/sql/sp_todo.sql").read_text(encoding="utf-8")
    start = sp_todo.index("CREATE PROCEDURE mill_todo_insert_attached")
    end = sp_todo.index("END //", start)
    body = sp_todo[start:end]
    assert "FROM tree WHERE type = p_parent_type AND id = p_parent_id FOR UPDATE" in body
    assert "FROM tree WHERE type = p_parent_type AND id = p_parent_id LIMIT 1 FOR UPDATE" in body

    sp_tree = Path("agent_coord/server/sql/sp_tree.sql").read_text(encoding="utf-8")
    t_start = sp_tree.index("CREATE PROCEDURE mill_tree_add")
    t_end = sp_tree.index("END //", t_start)
    t_body = sp_tree[t_start:t_end]
    assert "FROM activity" in t_body and "FOR UPDATE" in t_body
    assert "FROM tree WHERE type = p_parent_type AND id = p_parent_id FOR UPDATE" in t_body


@pytest.mark.sql
def test_concurrent_first_attach_creates_single_plan(cn) -> None:
    from tests.server.records.conftest import admin_desk

    roster = "r1117"
    rec_name.ensure_roster(cn, roster)
    desk = admin_desk(cn, "d1117")
    parent_rows = rec_todo.insert(cn, roster, desk, "open", '{"need":"parent-1117","detail":"p"}')
    parent_id = int(parent_rows[0]["id"])

    def worker(idx: int) -> int:
        c2 = rec_db.connect()
        try:
            rows = rec_todo.insert_attached(
                c2, roster, desk, "open",
                f'{{"need":"child-1117-{idx}","detail":"c{idx}"}}',
                "todo", parent_id,
            )
            return int(rows[0]["id"])
        finally:
            c2.close()

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futs = [pool.submit(worker, i) for i in range(4)]
        ids = [f.result() for f in futs]

    assert len(set(ids)) == 4
    cur = cn.cursor()
    try:
        cur.execute(
            "SELECT COUNT(DISTINCT name_id) FROM tree WHERE type = 'todo' AND id = %s",
            (parent_id,),
        )
        assert int(cur.fetchone()[0]) == 1
    finally:
        cur.close()
