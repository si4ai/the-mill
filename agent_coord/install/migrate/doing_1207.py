"""Card 1207: doing keeps only tw runs; card and hold moves leave doing for transition.
Also card 1200.

Split out of agent_coord/install/migrate.py with no behavior change.
"""
from __future__ import annotations

_OWNER_DICT: dict | None = None


class _OwnerView:
    """Attribute access to the migrate package's namespace dict."""

    __slots__ = ("_ns",)

    def __init__(self, ns: dict) -> None:
        object.__setattr__(self, "_ns", ns)

    def __getattr__(self, name: str):
        try:
            return self._ns[name]
        except KeyError:
            raise AttributeError(name) from None


def _migrate():
    """The migrate package these names belong to, looked up per call.

    Every name that lived at the top of the former migrate.py is read through
    it, so a test or caller that patches or replaces
    agent_coord.install.migrate.<name> is seen here exactly as when the code
    lived in migrate.py.
    """
    ns = _OWNER_DICT
    if ns is None:
        import sys

        ns = sys.modules["agent_coord.install.migrate"].__dict__
    return _OwnerView(ns)


# Card 1207 (the owner, 2026-11-13): doing is only tw runs (act task). Card and hold moves leave doing for
# transition; ship/done evidence moves to todo.meta.evidence (a JSON key, not capped); a tw run's card moves to
# its tw_start transition meta.card; focus, clear, finish, rename and name trash/restore/purge rows go (a name is
# not an activity, so its timeline has no anchor). Then seat.doing_id and the doing columns past the six go.
# Each step checks the book first, so a rerun is a no-op.
_MOVE_ACTS_1207 = ("create", "park", "unpark", "claim", "assign", "unclaim", "ship", "done", "back",
                   "hold", "drop", "rename", "delete", "restore", "purge")
# act -> (activity_type, from_state, to_state, reason) for a move row with no transition row yet.
_MOVE_EDGE_1207 = {
    "create": ("todo", "none", "open", "create"),
    "park": ("todo", "none", "parked", "create_parked"),
    "unpark": ("todo", "parked", "open", "unpark"),
    "claim": ("todo", "open", "claimed", "claim"),
    "assign": ("todo", "open", "claimed", "assign"),
    "unclaim": ("todo", "claimed", "open", "unclaim"),
    "ship": ("todo", "claimed", "shipped", "pass_ship"),
    "done": ("todo", "shipped", "done", "pass_done"),
    "back": ("todo", "shipped", "open", "pass_back"),
    "rename": ("todo", "any", "same", "rename"),
    "hold": ("hold", "free", "held", "hold_grant"),
    "drop": ("hold", "held", "free", "hold_drop"),
}
# An old take-over (cmd_claim --take-over) is a claim row whose peer_id is another desk (the one it took the card
# from; a plain claim has none, and migrate_080 wrote the claimer itself); its transition was written as take_over
# (T6 claimed->claimed). Either reason covers a claim row.
_TAKE_OVER_1207 = ("todo", "claimed", "claimed", "take_over")
_CLAIM_REASONS_1207 = ("claim", "take_over")
_EDGES_1207 = (("todo", "any", "same", "rename"),)
_NAME_REASONS_1207 = ("name_delete", "name_purge", "name_restore")
# FK before index (an index a foreign key uses can't go first), then the columns.
SEAT_DOING_SQL_1207 = (
    "ALTER TABLE seat DROP FOREIGN KEY fk_seat_doing, DROP INDEX idx_doing, DROP COLUMN doing_id"
)
DOING_COLS_SQL_1207 = (
    "ALTER TABLE doing DROP FOREIGN KEY fk_doing_peer, DROP INDEX idx_peer, DROP INDEX idx_on,"
    " DROP INDEX idx_id_desk, DROP COLUMN on_type, DROP COLUMN on_id, DROP COLUMN waiting_type,"
    " DROP COLUMN waiting_id, DROP COLUMN waiting_why, DROP COLUMN act, DROP COLUMN peer_id"
)


def _alter_1207(cur, table: str, fks: list[str], idxs: list[str], cols: list[str]) -> str:
    """One ALTER in FK, index, column order, with only the parts the book still has (the full statements are
    SEAT_DOING_SQL_1207 and DOING_COLS_SQL_1207)."""
    cur.execute(
        "SELECT CONSTRAINT_NAME FROM information_schema.TABLE_CONSTRAINTS WHERE CONSTRAINT_SCHEMA = DATABASE()"
        " AND TABLE_NAME = %s AND CONSTRAINT_TYPE = 'FOREIGN KEY'", (table,))
    have_fk = {r[0] for r in cur.fetchall()}
    cur.execute(
        "SELECT DISTINCT INDEX_NAME FROM information_schema.STATISTICS WHERE TABLE_SCHEMA = DATABASE()"
        " AND TABLE_NAME = %s", (table,))
    have_ix = {r[0] for r in cur.fetchall()}
    parts = [f"DROP FOREIGN KEY {f}" for f in fks if f in have_fk]
    parts += [f"DROP INDEX {i}" for i in idxs if i in have_ix]
    parts += [f"DROP COLUMN {c}" for c in cols if _migrate()._column_exists(cur, table, c)]
    return f"ALTER TABLE {table} " + ", ".join(parts)


def _drain(cur) -> None:
    while cur.nextset():
        if cur.with_rows:
            cur.fetchall()


# doing.created was written in the session zone (CURRENT_TIMESTAMP); converted per row, so a DST zone gives
# each row its own offset. SYSTEM and fixed offsets need no time zone tables.
_BOOK_TO_UTC_1207 = "CONVERT_TZ(d.created, @@session.time_zone, '+00:00')"


def _reanchor_connect_1207(cur) -> int:
    """Connect and disconnect rows (card 1028) were anchored on activity('doing', desk_id); once tw doing ids pass
    the desk ids they land on a real run's trail (Validator, 1207 q4). Move them to the connect anchor
    (connect_activity.anchor_id), then drop the old pseudo activity row when nothing else uses it. The new
    activity row takes the connecting desk's desk_id (the old activity id), not the copied row's desk_id,
    which may belong to a tw run that reused that id. A rerun finds nothing to move. Returns the transition
    rows moved."""
    from agent_coord.server.connect_activity import CONNECT_ANCHOR_BASE

    if not _migrate()._table_exists(cur, "transition") or not _migrate()._table_exists(cur, "activity"):
        return 0
    old = ("t.activity_type = 'doing' AND t.activity_id = t.desk_id AND t.join_key LIKE 'connect:%%'"
           " AND t.activity_id < %s")
    cur.execute(
        "INSERT IGNORE INTO activity (type, id, created, updated, desk_id, roster_id, act, bytes)"
        " SELECT a.type, a.id + %s, a.created, a.updated, a.id, a.roster_id, a.act, a.bytes"
        " FROM activity a WHERE a.type = 'doing' AND a.id IN"
        f" (SELECT DISTINCT t.activity_id FROM transition t WHERE {old})",
        (CONNECT_ANCHOR_BASE, CONNECT_ANCHOR_BASE),
    )
    cur.execute(
        f"UPDATE transition t SET t.activity_id = t.activity_id + %s WHERE {old}",
        (CONNECT_ANCHOR_BASE, CONNECT_ANCHOR_BASE),
    )
    moved = cur.rowcount
    if moved:
        cur.execute(
            "SELECT n.id - %s FROM activity n WHERE n.type = 'doing' AND n.id > %s"
            " AND NOT EXISTS (SELECT 1 FROM doing g WHERE g.id = n.id - %s)"
            " AND NOT EXISTS (SELECT 1 FROM transition t WHERE t.activity_type = 'doing' AND t.activity_id = n.id - %s)"
            " AND NOT EXISTS (SELECT 1 FROM tree r WHERE r.type = 'doing' AND r.id = n.id - %s)",
            (CONNECT_ANCHOR_BASE,) * 5,
        )
        gone = [int(r[0]) for r in cur.fetchall()]
        if gone:
            cur.execute("DELETE FROM activity WHERE type = 'doing' AND id IN (" + ",".join(["%s"] * len(gone)) + ")",
                        gone)
    return moved


def apply_1207(cn, report: dict | None = None) -> list[str]:
    """Card 1207 data and schema. report (tests) gets the counts: evidence backfilled, move rows covered by a
    transition row, move rows backfilled to transition, move rows deleted, evidence rows with no card left,
    name rows dropped, tw cards backfilled, non-task rows deleted and kept with a trail."""
    applied: list[str] = []
    rep = report if report is not None else {}
    cur = cn.cursor()
    try:
        if not _migrate()._table_exists(cur, "doing") or not _migrate()._table_exists(cur, "transition_edge"):
            return applied
        # A zone that cannot convert must stop before any write, so "Nothing was changed" is true:
        # the name-row deletes, the connect re-anchor and the rename edge would otherwise already
        # be committed (Validator W1).
        acts = ", ".join(f"'{a}'" for a in _migrate()._MOVE_ACTS_1207)
        utc = _migrate()._BOOK_TO_UTC_1207
        if _migrate()._column_exists(cur, "doing", "act"):
            cur.execute(f"SELECT @@session.time_zone, COUNT(*) FROM doing d WHERE d.act IN ({acts}) AND {utc} IS NULL")
            tz, bad = cur.fetchone()
            if int(bad or 0):
                raise RuntimeError(
                    f"card 1207: session time_zone {tz!r} cannot convert {int(bad)} doing.created values to UTC"
                    " (CONVERT_TZ is NULL; load the MySQL time zone tables, or set time_zone to SYSTEM or an"
                    " offset like the book was written with), then start the office again. Nothing was changed."
                )
        # Part 1 of this card anchored name events on focus rows; those edges and rows go.
        names = ", ".join(f"'{r}'" for r in _migrate()._NAME_REASONS_1207)
        cur.execute(f"DELETE FROM transition WHERE activity_type = 'doing' AND reason IN ({names})")
        rep["name_transitions_deleted"] = cur.rowcount
        cur.execute(f"DELETE FROM transition_edge WHERE activity_type = 'doing' AND reason IN ({names})")
        cn.commit()
        moved = _migrate()._reanchor_connect_1207(cur)
        rep["connect_rows_moved"] = moved
        if moved:
            applied.append("migrate_1207:connect_anchor(%d)" % moved)
        cn.commit()
        if not _migrate()._column_exists(cur, "doing", "act"):
            return applied
        cur.executemany(
            "INSERT IGNORE INTO transition_edge (activity_type, from_state, to_state, reason) VALUES (%s,%s,%s,%s)",
            list(_migrate()._EDGES_1207),
        )
        if cur.rowcount:
            applied.append("transition_edge.card_1207")
        cn.commit()
        # 0. A row that is not a tw run but that a tree node names can't go (doing_no_delete_in_tree,
        # fk_tree_activity), and a plan's node is the user's: the row stays, with its node and activity row,
        # and gets one terminal row (any -> cleared, clear, meta.cause migrate_1207) so no reader counts it live.
        cur.execute(
            "INSERT INTO transition (activity_type, activity_id, from_state, to_state, reason, desk_id, role, meta)"
            " SELECT 'doing', d.id, 'any', 'cleared', 'clear', d.desk_id, 'actor', JSON_OBJECT('cause', 'migrate_1207')"
            " FROM doing d JOIN activity a ON a.type = 'doing' AND a.id = d.id"
            " WHERE d.act <> 'task' AND EXISTS (SELECT 1 FROM tree r WHERE r.type = 'doing' AND r.id = d.id)"
            "   AND NOT EXISTS (SELECT 1 FROM transition e WHERE e.activity_type = 'doing' AND e.activity_id = d.id"
            "     AND e.to_state IN ('finished', 'failed', 'stale', 'cleared'))"
            " ORDER BY d.id"
        )
        rep["kept_for_tree"] = cur.rowcount
        cur.execute(f"SELECT COUNT(*) FROM doing WHERE act IN ({acts})")
        moves = int(cur.fetchone()[0])
        if moves:
            # The book clock (doing.created, CURRENT_TIMESTAMP in the session zone) to UTC (transition.at), per
            # row: on a DST zone a row from the other half of the year has the other offset (Validator, 1207).
            # The CONVERT_TZ guard ran at the start of this function, before any write.
            if _migrate()._column_exists(cur, "doing", "evidence"):
                # 1. Evidence: the card's newest ship/done/back row; ship or done with evidence -> meta.evidence,
                # byte-equal. A step back leaves none. Only the newest is kept (meta holds one).
                cur.execute(
                    "UPDATE todo t JOIN ("
                    " SELECT d.on_id, d.act, d.evidence, ROW_NUMBER() OVER ("
                    "   PARTITION BY d.on_id ORDER BY d.created DESC, d.id DESC) AS rn"
                    " FROM doing d WHERE d.on_type = 'todo' AND d.act IN ('ship', 'done', 'back')) x"
                    " ON x.on_id = t.id AND x.rn = 1"
                    " SET t.meta = JSON_SET(IFNULL(t.meta, JSON_OBJECT()), '$.evidence', x.evidence),"
                    "     t.updated = t.updated"
                    " WHERE x.act IN ('ship', 'done') AND x.evidence IS NOT NULL"
                    "   AND JSON_EXTRACT(IFNULL(t.meta, JSON_OBJECT()), '$.evidence') IS NULL"
                )
                rep["evidence_backfilled"] = cur.rowcount
                cur.execute(
                    "SELECT COUNT(*) FROM doing d LEFT JOIN todo t ON t.id = d.on_id"
                    " WHERE d.on_type = 'todo' AND d.act IN ('ship', 'done') AND d.evidence IS NOT NULL"
                    "   AND t.id IS NULL"
                )
                rep["evidence_no_card"] = int(cur.fetchone()[0])
            # 2. Coverage: a card or hold move row is covered when its item has a transition row by the same
            # desk with the mapped reason within 5 seconds (the Python emitters write just after the SQL),
            # or a compressed hold row (card 1098, n > 1) for that hold and desk at or after it.
            covered = 0
            backfilled = 0
            peer = _migrate()._column_exists(cur, "doing", "peer_id")
            passes = []
            for act, edge in _migrate()._MOVE_EDGE_1207.items():
                if act == "claim" and peer:
                    passes.append((act, "NOT (d.peer_id IS NOT NULL AND d.peer_id <> d.desk_id)", edge))
                    passes.append((act, "(d.peer_id IS NOT NULL AND d.peer_id <> d.desk_id)", _migrate()._TAKE_OVER_1207))
                else:
                    passes.append((act, "TRUE", edge))
            for act, which, (atype, frm, to, reason) in passes:
                reasons = _migrate()._CLAIM_REASONS_1207 if act == "claim" else (reason,)
                rin = ", ".join(["%s"] * len(reasons))
                jk = ("CONCAT('card:', d.on_id)" if atype == "todo"
                      else "CONCAT('hold:', d.on_id, ':', d.desk_id)")
                # The fixture flag as todo_activity.roster_excluded (no routine needed here).
                meta = ("(SELECT IF(REGEXP_LIKE(r.name, '^(fx-|cold-test\\\\b|t-[0-9a-f]{8}$)', 'i'),"
                        " JSON_OBJECT('fx', 1), NULL) FROM name r WHERE r.id = d.roster_id)"
                        if atype == "todo" else "NULL")
                cover = (
                    "EXISTS (SELECT 1 FROM transition t WHERE t.activity_type = d.on_type"
                    f" AND t.activity_id = d.on_id AND t.desk_id = d.desk_id AND t.reason IN ({rin})"
                    f" AND ABS(TIMESTAMPDIFF(SECOND, {utc}, t.at)) <= 5)"
                    + (" OR EXISTS (SELECT 1 FROM transition t WHERE t.activity_type = 'hold'"
                       " AND t.activity_id = d.on_id AND t.desk_id = d.desk_id AND t.n > 1"
                       f" AND t.at >= {utc})" if atype == "hold" else "")
                )
                args = list(reasons)
                cur.execute(
                    f"SELECT COUNT(*) FROM doing d WHERE d.act = %s AND d.on_type = %s AND {which} AND ({cover})",
                    [act, atype] + args,
                )
                covered += int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO transition (at, activity_type, activity_id, from_state, to_state, reason,"
                    " desk_id, role, join_key, meta)"
                    f" SELECT {utc}, d.on_type, d.on_id, %s, %s, %s, d.desk_id, 'actor',"
                    f" {jk}, {meta}"
                    " FROM doing d JOIN activity a ON a.type = d.on_type AND a.id = d.on_id"
                    f" WHERE d.act = %s AND d.on_type = %s AND {which} AND NOT ({cover})"
                    " ORDER BY d.created, d.id",
                    [frm, to, reason, act, atype] + args,
                )
                backfilled += cur.rowcount
                if act == "assign" and peer:
                    # 0.8.14 kept the assignee on doing.peer_id, and step 4 deletes that row: copy it to the
                    # transition's meta.to (todo_activity.emit_assign's shape), for the row just backfilled and
                    # for an old one that lacks it, matched as the cover is. Other meta keys and a set 'to' stay.
                    cur.execute(
                        "UPDATE transition t JOIN doing d ON t.activity_type = d.on_type AND t.activity_id = d.on_id"
                        " AND t.desk_id = d.desk_id AND t.reason = %s"
                        f" AND ABS(TIMESTAMPDIFF(SECOND, {utc}, t.at)) <= 5"
                        " SET t.meta = JSON_SET(IFNULL(t.meta, JSON_OBJECT()), '$.to', CAST(d.peer_id AS SIGNED))"
                        " WHERE d.act = %s AND d.on_type = %s AND d.peer_id > 0"
                        "   AND JSON_EXTRACT(IFNULL(t.meta, JSON_OBJECT()), '$.to') IS NULL",
                        [reason, act, atype],
                    )
            rep["moves_covered"] = covered
            rep["moves_backfilled"] = backfilled
            # 3. A name's trash, restore or purge (text 'kind:name'): dropped (no anchor; counted).
            cur.execute("SELECT COUNT(*) FROM doing d WHERE d.act IN ('rename', 'delete', 'restore', 'purge')")
            rep["name_rows"] = int(cur.fetchone()[0])
            # 4. Delete the move and timeline rows, their watchers and their activity rows (move rows have none;
            # the name rows do). A row a tree node names was given its own trail above, so it stays.
            # A row with its own transition trail is an activity, not a move record (a tw task row's act
            # rewritten by hand): it stays, and is counted.
            own = ("NOT EXISTS (SELECT 1 FROM transition t WHERE t.activity_type = 'doing'"
                   " AND t.activity_id = d.id)")
            cur.execute(f"SELECT COUNT(*) FROM doing d WHERE d.act IN ({acts}) AND NOT {own}")
            rep["moves_kept_with_trail"] = int(cur.fetchone()[0])
            cur.execute(
                f"DELETE w FROM watcher w JOIN doing d ON w.type = 'doing' AND w.id = d.id"
                f" WHERE d.act IN ({acts}) AND {own}"
            )
            cur.execute(
                f"DELETE a FROM activity a JOIN doing d ON a.type = 'doing' AND a.id = d.id"
                f" WHERE d.act IN ({acts}) AND {own}"
            )
            cur.execute(f"DELETE d FROM doing d WHERE d.act IN ({acts}) AND {own}")
            rep["moves_deleted"] = cur.rowcount
            cn.commit()
            applied.append("migrate_1207:moves(%d)" % rep["moves_deleted"])
        # 5. A tw run's card (on_type todo, on_id) rides in its tw_start meta.card; fill it where tw had not.
        cur.execute(
            "UPDATE transition t JOIN doing d ON d.id = t.activity_id"
            " SET t.meta = JSON_SET(IFNULL(t.meta, JSON_OBJECT()), '$.card', d.on_id)"
            " WHERE t.activity_type = 'doing' AND t.reason = 'tw_start' AND d.act = 'task'"
            "   AND d.on_type = 'todo' AND d.on_id IS NOT NULL"
            "   AND JSON_EXTRACT(IFNULL(t.meta, JSON_OBJECT()), '$.card') IS NULL"
        )
        rep["tw_cards_backfilled"] = cur.rowcount
        # 6. Every row that is not a tw run (focus, clear, finish, and any move left): its watchers, its
        # activity row when no transition names it (one a tree node names stays: fk_tree_activity is
        # RESTRICT), then the row, unless a tree node names it (step 0 ended it). Connect rows moved to their
        # own anchor above. Labels on a deleted activity row go with it (fk_label_activity CASCADE).
        if _migrate()._column_exists(cur, "seat", "doing_id"):
            cur.execute("UPDATE seat SET doing_id = NULL, updated = updated WHERE doing_id IS NOT NULL")
        trail = ("EXISTS (SELECT 1 FROM transition t WHERE t.activity_type = 'doing' AND t.activity_id = d.id)")
        cur.execute(f"SELECT COUNT(*) FROM doing d WHERE d.act <> 'task' AND {trail}")
        rep["non_task_with_trail"] = int(cur.fetchone()[0])
        cur.execute("DELETE w FROM watcher w JOIN doing d ON w.type = 'doing' AND w.id = d.id WHERE d.act <> 'task'")
        free = (f"d.act <> 'task' AND NOT {trail}"
                " AND NOT EXISTS (SELECT 1 FROM tree r WHERE r.type = 'doing' AND r.id = d.id)")
        cur.execute(f"SELECT COUNT(*) FROM label l JOIN doing d ON l.type = 'doing' AND l.id = d.id WHERE {free}")
        rep["non_task_labels_dropped"] = int(cur.fetchone()[0])
        cur.execute(f"DELETE a FROM activity a JOIN doing d ON a.type = 'doing' AND a.id = d.id WHERE {free}")
        cur.execute("DELETE d FROM doing d WHERE d.act <> 'task'"
                    " AND NOT EXISTS (SELECT 1 FROM tree r WHERE r.type = 'doing' AND r.id = d.id)")
        rep["non_task_deleted"] = cur.rowcount
        cn.commit()
        applied.append("migrate_1207:non_task(%d)" % rep["non_task_deleted"])
        # 7. Schema. doing.evidence and its check, then seat.doing_id, then the doing columns past the six.
        if _migrate()._column_exists(cur, "doing", "evidence"):
            _migrate()._drop_kind_checks(cur, "doing", "evidence")
            cur.execute("ALTER TABLE doing DROP COLUMN evidence")
            applied.append("migrate_1207:doing.evidence")
        if _migrate()._column_exists(cur, "seat", "doing_id"):
            cur.execute(_migrate()._alter_1207(cur, "seat", ["fk_seat_doing"], ["idx_doing"], ["doing_id"]))
            applied.append("migrate_1207:seat.doing_id")
        for col in ("on_type", "act", "waiting_type"):
            _migrate()._drop_kind_checks(cur, "doing", col)
        cur.execute(_migrate()._alter_1207(cur, "doing", ["fk_doing_peer"], ["idx_peer", "idx_on", "idx_id_desk"],
                                ["on_type", "on_id", "waiting_type", "waiting_id", "waiting_why", "act", "peer_id"]))
        applied.append("migrate_1207:doing.columns")
        cn.commit()
        return applied
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()


def apply_1200(cn) -> list[str]:
    """Card 1200: ON UPDATE CASCADE on every foreign key, and the id-change flag.

    Idempotent. A fresh book already has the keys from tables.sql. migrations.sql
    is the same shape for a book that was built before this card.
    """
    cur = cn.cursor()
    try:
        if not _migrate()._table_exists(cur, "member"):
            return []
        cur.execute(
            "SELECT UPDATE_RULE FROM information_schema.REFERENTIAL_CONSTRAINTS "
            "WHERE CONSTRAINT_SCHEMA = DATABASE() AND CONSTRAINT_NAME = 'fk_member_desk' "
            "LIMIT 1"
        )
        row = cur.fetchone()
        cur.execute(
            "SELECT ACTION_STATEMENT FROM information_schema.TRIGGERS "
            "WHERE TRIGGER_SCHEMA = DATABASE() AND TRIGGER_NAME = 'name_fixed' LIMIT 1"
        )
        trig = cur.fetchone()
        cascaded = row is not None and str(row[0]).upper() == "CASCADE"
        flagged = trig is not None and "mill_allow_name_id_change" in str(trig[0])
        if cascaded and flagged:
            return []
        blob = (_migrate().sql_dir() / "migrations.sql").read_text(encoding="utf-8-sig")
        score_roster = _migrate()._column_exists(cur, "score", "roster_id")
        for stmt in _migrate().split_script(blob):
            low = stmt.lower()
            if not score_roster and "fk_score_roster" in low:
                continue
            if "drop index" in low and "idx_score_who" in low and not _migrate()._index_exists(cur, "score", "idx_score_who"):
                continue
            if "drop column" in low and "desk_key" in low and not _migrate()._column_exists(cur, "score", "desk_key"):
                continue
            if "drop foreign key" in low and "fk_score_desk" in low and not _migrate()._fk_exists(cur, "score", "fk_score_desk"):
                continue
            try:
                cur.execute(stmt)
            except Exception as exc:
                raise RuntimeError(stmt[:240]) from exc
        cn.commit()
        return ["migrate_1200:cascade"]
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
