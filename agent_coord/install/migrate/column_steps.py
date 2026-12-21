"""Additive column, index and table steps an existing book gets before or around the
routine reload: mail, join, seat, doing, todo, score, tree and label columns.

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


def _ensure_mail_read_stamp(cn) -> list[str]:
    """Card 1276: mail.read_stamp, the body stamp a reply was written against.

    NULL on a root send and on every letter written before this column.
    Idempotent. Must run before _ensure_mail_sp reloads mill_mail_insert.
    """
    applied: list[str] = []
    cur = cn.cursor()
    try:
        if not _migrate()._table_exists(cur, "mail"):
            return applied
        if not _migrate()._column_exists(cur, "mail", "read_stamp"):
            # Append. On a book that already has the card 1133 stamps, this lands
            # after body_updater_id. On an older book, card 1133 then inserts
            # body_updated and body_updater_id ahead of it. Both end in the
            # tables.sql order. AFTER body_updater_id fails before that column exists.
            cur.execute("ALTER TABLE mail ADD COLUMN read_stamp DATETIME(6) NULL")
            applied.append("mail.read_stamp")
            cn.commit()
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
    return applied


def _ensure_mail_sp(cn) -> list[str]:
    """Alpha: refresh mill_mail_* (fail-closed empty mail_to)."""
    applied: list[str] = []
    cur = cn.cursor()
    try:
        # card 1099: sp_mail.sql (including mill_mail_delete) is reloaded in
        # _ensure_sp_after_edges, after transition_edge add and prune.
        cn.commit()
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
    return applied



def _ensure_push_expired(cn) -> list[str]:
    """Refresh mill_push_* after kind/cause shape; no-op when push_queue already folded into wake."""
    applied: list[str] = []
    cur = cn.cursor()
    try:
        if _migrate()._table_exists(cur, "push_queue"):
            _migrate()._apply_stmt(
                cur,
                "ALTER TABLE push_queue MODIFY kind "
                "ENUM('hint','mail','receipt','expired') NOT NULL",
            )
            applied.append("push_queue.kind.expired")
        # card 1099: sp_push.sql is reloaded in _ensure_sp_after_edges, after
        # transition_edge add and prune.
        cn.commit()
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
    return applied


def _ensure_join_token_hash(cn) -> list[str]:
    """Index join.token_hash so bearer lookup is not a full seat scan (pre-#818 books)."""
    applied: list[str] = []
    cur = cn.cursor()
    try:
        if _migrate()._table_exists(cur, "join") and _migrate()._column_exists(cur, "join", "token_hash"):
            if not _migrate()._index_exists(cur, "join", "idx_token_hash"):
                _migrate()._apply_stmt(
                    cur,
                    "ALTER TABLE `join` ADD KEY idx_token_hash (token_hash)",
                )
                applied.append("join.idx_token_hash")
        cn.commit()
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
    return applied


def _ensure_join_endpoint_key(cn) -> list[str]:
    """#618: join.endpoint_key, the desk's own webhook key (per desk, not a host setting)."""
    applied: list[str] = []
    cur = cn.cursor()
    try:
        # #818: only a seat-shaped join (a run cut after the reshape has no endpoint_url).
        if _migrate()._table_exists(cur, "join") and _migrate()._column_exists(cur, "join", "endpoint_url") and not _migrate()._column_exists(cur, "join", "endpoint_key"):
            cur.execute(
                "ALTER TABLE `join` ADD COLUMN endpoint_key "
                "VARCHAR(512) CHARACTER SET ascii COLLATE ascii_bin NULL AFTER endpoint_url"
            )
            applied.append("join.endpoint_key")
        cn.commit()
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
    return applied


def _ensure_seat_wake_on_default(cn, *, moved_818: bool = False) -> list[str]:
    """Card 836: seat.wake_on defaults to addressed, so a room copy wakes no one.

    Once per book: while the column default is still 'all', move it to 'addressed'
    and move every seat on 'all' with it. The new default is the marker, so a
    second run changes nothing and a desk that picks --wake-on all later keeps it.
    moved_818: this ensure just copied join rows into seat (a resumed run may have
    created seat with the new default already), so move the copied 'all' rows too.
    """
    applied: list[str] = []
    cur = cn.cursor()
    try:
        if _migrate()._table_exists(cur, "seat") and _migrate()._column_exists(cur, "seat", "wake_on"):
            cur.execute(
                "SELECT COLUMN_DEFAULT FROM information_schema.COLUMNS "
                "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'seat' AND COLUMN_NAME = 'wake_on'"
            )
            row = cur.fetchone()
            if (row and str(row[0] or "").strip("'") == "all") or moved_818:
                cur.execute("ALTER TABLE seat ALTER COLUMN wake_on SET DEFAULT 'addressed'")
                cur.execute("UPDATE seat SET wake_on = 'addressed', updated = updated WHERE wake_on = 'all'")
                applied.append("seat.wake_on.default.addressed")
        cn.commit()
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
    return applied


def _ensure_join_wake_on(cn) -> list[str]:
    """#628: join.wake_on, the desk's choice of which items POST (all or addressed)."""
    applied: list[str] = []
    cur = cn.cursor()
    try:
        # #818: only a seat-shaped join (a run cut after the reshape has no endpoint_key).
        if _migrate()._table_exists(cur, "join") and _migrate()._column_exists(cur, "join", "endpoint_key") and not _migrate()._column_exists(cur, "join", "wake_on"):
            cur.execute(
                "ALTER TABLE `join` ADD COLUMN wake_on "
                "ENUM('all','addressed') NOT NULL DEFAULT 'all' AFTER endpoint_key"
            )
            applied.append("join.wake_on")
        cn.commit()
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
    return applied


_WAITING_TYPE = "enum('mail','todo','hold','desk')"


def _ensure_doing_waiting(cn) -> list[str]:
    """#822: blocked-on is fields on the doing row: widen waiting_type to a desk
    or hold and add waiting_why (the reason). Each ALTER is guarded, so a run
    killed between them resumes at the one left. No edge or link table."""
    applied: list[str] = []
    cur = cn.cursor()
    try:
        if _migrate()._table_exists(cur, "doing") and _migrate()._column_exists(cur, "doing", "waiting_type"):
            cur.execute(
                "SELECT COLUMN_TYPE FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = DATABASE()"
                " AND TABLE_NAME = 'doing' AND COLUMN_NAME = 'waiting_type'"
            )
            if str(cur.fetchone()[0]).lower() != _migrate()._WAITING_TYPE:
                cur.execute(
                    "ALTER TABLE doing MODIFY COLUMN waiting_type "
                    "ENUM('mail','todo','hold','desk') NULL"
                )
                applied.append("doing.waiting_type")
            if not _migrate()._column_exists(cur, "doing", "waiting_why"):
                cur.execute(
                    "ALTER TABLE doing ADD COLUMN waiting_why VARCHAR(200) CHARACTER SET utf8mb4"
                    " COLLATE utf8mb4_0900_ai_ci NULL AFTER waiting_id"
                )
                applied.append("doing.waiting_why")
        cn.commit()
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
    return applied


_TREE_READ_SQL = (
    "CREATE TABLE IF NOT EXISTS tree_read ("
    " desk_id BIGINT UNSIGNED NOT NULL,"
    " tree_id BIGINT UNSIGNED NOT NULL,"
    " last_id BIGINT UNSIGNED NOT NULL,"
    " updated DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)"
    " ON UPDATE CURRENT_TIMESTAMP(6),"
    " PRIMARY KEY (desk_id, tree_id),"
    " KEY idx_tree (tree_id),"
    " CONSTRAINT fk_tree_read_desk FOREIGN KEY (desk_id)"
    " REFERENCES name (id) ON DELETE RESTRICT,"
    " CONSTRAINT fk_tree_read_tree FOREIGN KEY (tree_id)"
    " REFERENCES name (id) ON DELETE RESTRICT"
    ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci"
)


def _ensure_mail_to_unread(cn) -> list[str]:
    """Inbox unread page index: mail_to (desk_id, opened, id). Additive; no wipe."""
    applied: list[str] = []
    cur = cn.cursor()
    try:
        if _migrate()._table_exists(cur, "mail_to") and not _migrate()._index_exists(cur, "mail_to", "idx_desk_unread"):
            cur.execute("ALTER TABLE mail_to ADD KEY idx_desk_unread (desk_id, opened, id)")
            applied.append("mail_to.idx_desk_unread")
        cn.commit()
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
    return applied


def _ensure_activity_roster(cn) -> list[str]:
    """Card 841: a mail or todo activity row carries its payload's roster.

    Older write paths left the activity row on another roster: a send that
    re-tagged only the letter, and the parent touch when a tree is rooted
    (Office, id 1). The payload is the truth. `updated` is kept. A book with
    no drift changes nothing, so a second run is a no-op."""
    applied: list[str] = []
    cur = cn.cursor()
    try:
        n = 0
        for typ in ("mail", "todo"):
            if not _migrate()._table_exists(cur, typ):
                continue
            cur.execute(
                f"UPDATE activity a JOIN {typ} p ON a.type = '{typ}' AND a.id = p.id"
                " SET a.roster_id = p.roster_id, a.updated = a.updated"
                " WHERE a.roster_id <> p.roster_id"
            )
            n += int(cur.rowcount or 0)
        cn.commit()
        if n:
            applied.append("activity.roster_from_payload")
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
    return applied


_SCORE_POINT_SQL = (
    "CREATE TABLE IF NOT EXISTS score_point ("
    " score_id BIGINT UNSIGNED NOT NULL,"
    " id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,"
    " created DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),"
    " desk_id BIGINT UNSIGNED NOT NULL,"
    " value DOUBLE NOT NULL,"
    " note VARCHAR(200) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci NOT NULL DEFAULT '',"
    " PRIMARY KEY (score_id, id),"
    " UNIQUE KEY idx_id (id),"
    " KEY idx_desk (desk_id),"
    " KEY idx_score_at (score_id, created, id),"
    " CONSTRAINT fk_score_point_score FOREIGN KEY (score_id)"
    " REFERENCES score (id) ON DELETE RESTRICT,"
    " CONSTRAINT fk_score_point_desk FOREIGN KEY (desk_id)"
    " REFERENCES name (id) ON DELETE RESTRICT"
    ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci"
)


def _ensure_mail_to_asked(cn) -> list[str]:
    """#818 D1: mail_to.asked (1 asked, 0 copied). Each step checks the book, so
    a run killed between them converges on the next ensure.

    1. Add the column NULL. 2. Backfill the NULL rows: a row whose stored wake
    for that letter and desk (push_queue kind mail, wake_reason room, #627) says
    the desk got it only as a room member is copied (0); every other row is
    asked (1), the default. The room wake is the same split the reply made, so
    the rule is exact where the row is kept; rows already handed back by a sync
    or expired are not, and stay asked. 3. NOT NULL DEFAULT 1.
    """
    applied: list[str] = []
    cur = cn.cursor()
    try:
        if not _migrate()._table_exists(cur, "mail_to"):
            return applied
        if not _migrate()._column_exists(cur, "mail_to", "asked"):
            cur.execute("ALTER TABLE mail_to ADD COLUMN asked TINYINT(1) NULL AFTER receipt")
            applied.append("mail_to.asked")
        cur.execute(
            "SELECT IS_NULLABLE FROM information_schema.COLUMNS"
            " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'mail_to' AND COLUMN_NAME = 'asked'"
        )
        if str((cur.fetchone() or ("NO",))[0]) == "YES":
            if _migrate()._table_exists(cur, "wake"):
                cur.execute(
                    "UPDATE mail_to mt JOIN ("
                    " SELECT DISTINCT p.desk_id,"
                    " CAST(JSON_UNQUOTE(JSON_EXTRACT(p.payload, '$.id')) AS UNSIGNED) AS mail_id"
                    " FROM wake p"
                    " WHERE p.cause = 'mail'"
                    " AND JSON_UNQUOTE(JSON_EXTRACT(p.payload, '$.wake_reason')) = 'room'"
                    ") r ON r.desk_id = mt.desk_id AND r.mail_id = mt.id"
                    " SET mt.asked = 0 WHERE mt.type = 'mail' AND mt.asked IS NULL"
                )
            elif _migrate()._table_exists(cur, "push_queue"):
                cur.execute(
                    "UPDATE mail_to mt JOIN ("
                    " SELECT DISTINCT p.desk_id,"
                    " CAST(JSON_UNQUOTE(JSON_EXTRACT(p.payload, '$.id')) AS UNSIGNED) AS mail_id"
                    " FROM push_queue p"
                    " WHERE p.kind = 'mail'"
                    " AND JSON_UNQUOTE(JSON_EXTRACT(p.payload, '$.wake_reason')) = 'room'"
                    ") r ON r.desk_id = mt.desk_id AND r.mail_id = mt.id"
                    " SET mt.asked = 0 WHERE mt.type = 'mail' AND mt.asked IS NULL"
                )
            cur.execute("UPDATE mail_to SET asked = 1 WHERE asked IS NULL")
            cn.commit()
            cur.execute("ALTER TABLE mail_to MODIFY COLUMN asked TINYINT(1) NOT NULL DEFAULT 1")
            applied.append("mail_to.asked_backfill")
        cn.commit()
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
    return applied


def _ensure_mail_to_turn(cn) -> list[str]:
    """Card 1224: mail_to.turn_until, turn_end and idx_turn_until (the room turn lease).
    Additive; each step checks the book, so a run killed between them converges."""
    applied: list[str] = []
    cur = cn.cursor()
    try:
        if not _migrate()._table_exists(cur, "mail_to"):
            return applied
        if not _migrate()._column_exists(cur, "mail_to", "turn_until"):
            cur.execute("ALTER TABLE mail_to ADD COLUMN turn_until DATETIME(6) NULL AFTER asked")
            applied.append("mail_to.turn_until")
        if not _migrate()._column_exists(cur, "mail_to", "turn_end"):
            cur.execute("ALTER TABLE mail_to ADD COLUMN turn_end VARCHAR(12) NULL AFTER turn_until")
            applied.append("mail_to.turn_end")
        if not _migrate()._index_exists(cur, "mail_to", "idx_turn_until"):
            cur.execute("ALTER TABLE mail_to ADD KEY idx_turn_until (turn_until)")
            applied.append("mail_to.idx_turn_until")
        cn.commit()
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
    return applied


def _ensure_todo_done_when(cn) -> list[str]:
    """#867: todo.done_when. 0.8.0: no todo.evidence shim (evidence lives on doing move rows;
    migrate_080 carries cloud-office evidence; the owner 2026-10-29: no old-field aliases)."""
    applied: list[str] = []
    cur = cn.cursor()
    try:
        if not _migrate()._table_exists(cur, "todo"):
            return applied
        if not _migrate()._column_exists(cur, "todo", "done_when"):
            cur.execute(
                "ALTER TABLE todo ADD COLUMN done_when VARCHAR(1000) CHARACTER SET utf8mb4"
                " COLLATE utf8mb4_0900_ai_ci NULL AFTER body"
            )
            applied.append("todo.done_when")
        if applied:
            cn.commit()
    finally:
        cur.close()
    return applied


def _ensure_todo_claimed_at(cn) -> list[str]:
    """#818 D2: todo.claimed_at. Add the column, then backfill every claimed
    card that has none, so a run killed after the ALTER converges (after this
    PR a claimed card always has one, so the backfill finds nothing to do).

    Best row the book keeps: the volunteer's watcher row on the card. The
    volunteer's first write on a card puts it on the card's watchers
    (mill_watcher_roster, INSERT IGNORE), so for a card it did not file that
    is the claim, or a note just before it; for a card it filed it is the
    create, the earliest time it can have claimed it. Capped at todo.updated.
    No watcher row: todo.updated (what the age read before). A card that left
    and came back to the same volunteer keeps its first time.
    """
    applied: list[str] = []
    cur = cn.cursor()
    try:
        if not _migrate()._table_exists(cur, "todo"):
            return applied
        if not _migrate()._column_exists(cur, "todo", "claimed_at"):
            cur.execute("ALTER TABLE todo ADD COLUMN claimed_at DATETIME(6) NULL AFTER assigned_id")
            applied.append("todo.claimed_at")
        cur.execute("SELECT COUNT(*) FROM todo WHERE status = 'claimed' AND claimed_at IS NULL")
        if int((cur.fetchone() or (0,))[0] or 0) > 0:
            # updated has ON UPDATE CURRENT_TIMESTAMP: keep it as it is.
            cur.execute(
                "UPDATE todo t"
                " LEFT JOIN watcher w ON w.type = 'todo' AND w.id = t.id AND w.desk_id = t.assigned_id"
                " SET t.claimed_at = IF(w.updated IS NULL, t.updated, LEAST(w.updated, t.updated)),"
                " t.updated = t.updated"
                " WHERE t.status = 'claimed' AND t.claimed_at IS NULL"
            )
            applied.append("todo.claimed_at_backfill")
        cn.commit()
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
    return applied


def _ensure_score_series(cn) -> list[str]:
    """#288 step 1: score.better, score.unit and the score_point table. Additive; no wipe."""
    applied: list[str] = []
    cur = cn.cursor()
    try:
        if _migrate()._table_exists(cur, "score"):
            if _migrate()._column_exists(cur, "score", "note") and not _migrate()._column_exists(cur, "score", "better"):
                cur.execute(
                    "ALTER TABLE score ADD COLUMN better ENUM('up','down') NOT NULL DEFAULT 'up'"
                    " AFTER note"
                )
                applied.append("score.better")
            if _migrate()._column_exists(cur, "score", "better") and not _migrate()._column_exists(cur, "score", "unit"):
                cur.execute(
                    "ALTER TABLE score ADD COLUMN unit VARCHAR(16) CHARACTER SET utf8mb4"
                    " COLLATE utf8mb4_0900_ai_ci NOT NULL DEFAULT '' AFTER better"
                )
                applied.append("score.unit")
            if not _migrate()._table_exists(cur, "score_point"):
                _migrate()._apply_stmt(cur, _migrate()._SCORE_POINT_SQL)
                applied.append("score_point")
            elif not _migrate()._index_exists(cur, "score_point", "idx_score_at"):
                # 0.7.6 (#308): points read newest by time (--at), not by insert order.
                cur.execute("ALTER TABLE score_point ADD KEY idx_score_at (score_id, created, id)")
                applied.append("score_point.idx_score_at")
        cn.commit()
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
    return applied


def _ensure_score_one_name(cn) -> list[str]:
    """0.7.6 (#305): one live score per name on a roster after the 0.7.5 series.

    A 0.7.4 write left desk-owned rows (desk_id = a desk) beside the 0.7.5
    roster-owned definition. Off the Office roster (host and system KPIs stay
    per desk there), for each live desk-owned row of a name: retire it when the
    roster already owns that name or the row is empty (no value, no points);
    else the newest one becomes the roster's definition and any others retire.
    Retire is mill_score_delete (soft; the row and its evidence stay). A second
    run finds nothing.
    """
    applied: list[str] = []
    cur = cn.cursor()
    try:
        if not (_migrate()._table_exists(cur, "score") and _migrate()._table_exists(cur, "score_point")):
            return applied
        # Card 1214: a score has no roster column. This step is the old desk-versus-roster merge.
        if not _migrate()._column_exists(cur, "score", "roster_id"):
            return applied
        # 0.8.0: a roster-owned score is desk NULL (migrate_080 step desk_null), never desk = roster.
        if _migrate()._column_exists(cur, "score", "desk_key"):
            return applied
        cur.execute(
            "SELECT s.id, s.roster_id, s.kpi, s.value,"
            " EXISTS (SELECT 1 FROM score_point sp WHERE sp.score_id = s.id) AS has_pt,"
            " EXISTS (SELECT 1 FROM score r WHERE r.roster_id = s.roster_id AND r.desk_id = s.roster_id"
            "         AND r.kpi = s.kpi) AS has_def"
            " FROM score s"
            " JOIN name dn ON dn.id = s.desk_id AND dn.type = 'desk'"
            " JOIN name rn ON rn.id = s.roster_id AND rn.id <> 1"  # #722: Office by id
            " JOIN activity a ON a.type = 'score' AND a.id = s.id AND a.deleted IS NULL"
            " ORDER BY s.roster_id, s.kpi, s.updated DESC, s.id DESC"
        )
        rows = list(cur.fetchall())
        retire: list[int] = []
        adopt: list[int] = []
        taken: set[tuple[int, str]] = set()
        for sid, rid, kpi, value, has_pt, has_def in rows:
            key = (int(rid), str(kpi))
            if has_def or key in taken or (str(value or "") == "" and not has_pt):
                retire.append(int(sid))
            else:
                adopt.append(int(sid))
                taken.add(key)
        for sid in adopt:
            cur.execute("UPDATE score SET desk_id = roster_id WHERE id = %s", (sid,))
        cn.commit()
        from agent_coord.server.records.db import call

        for sid in retire:
            call(cn, "mill_score_delete", [sid, ""])
        if adopt:
            applied.append(f"score.one_name(adopt {len(adopt)})")
        if retire:
            applied.append(f"score.one_name(retire {len(retire)})")
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
    return applied


def _ensure_tree_read(cn) -> list[str]:
    """Per-desk tree read cursor (#155). Additive on a live book. No wipe."""
    applied: list[str] = []
    cur = cn.cursor()
    try:
        if not _migrate()._table_exists(cur, "tree_read"):
            _migrate()._apply_stmt(cur, _migrate()._TREE_READ_SQL)
            applied.append("tree_read")
        cn.commit()
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
    return applied


def _ensure_label_ord(cn) -> list[str]:
    """#196: label.ord and idx_label_ord. Add the new index before dropping idx_name.

    fk_label_name needs a name_id-leading index. Dropping idx_name first makes
    MySQL refuse the drop. Each step is skipped when it is already done.
    """
    applied: list[str] = []
    cur = cn.cursor()
    try:
        if not _migrate()._table_exists(cur, "label"):
            return applied
        if not _migrate()._column_exists(cur, "label", "ord"):
            cur.execute(
                "ALTER TABLE label ADD COLUMN ord "
                "SMALLINT UNSIGNED NOT NULL DEFAULT 65535 AFTER name_id"
            )
            applied.append("label.ord")
        if not _migrate()._index_exists(cur, "label", "idx_label_ord"):
            cur.execute(
                "ALTER TABLE label ADD KEY idx_label_ord (name_id, ord, created)"
            )
            applied.append("label.idx_label_ord")
        if _migrate()._index_exists(cur, "label", "idx_name"):
            cur.execute("ALTER TABLE label DROP INDEX idx_name")
            applied.append("label.drop_idx_name")
        cn.commit()
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
    return applied


def _ensure_name_trashed(cn) -> list[str]:
    """#879: name.trashed for mill delete soft-trash (restorable; purge hard-deletes)."""
    applied: list[str] = []
    cur = cn.cursor()
    try:
        if not _migrate()._table_exists(cur, "name"):
            return applied
        if not _migrate()._column_exists(cur, "name", "trashed"):
            cur.execute(
                "ALTER TABLE name ADD COLUMN trashed "
                "DATETIME(6) NULL AFTER deleted"
            )
            applied.append("name.trashed")
            cn.commit()
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
    return applied
