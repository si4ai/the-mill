"""The transition table migration (card 1022) and the edge, index and history steps
around it: cards 970, 1133, 1098, 1113, 1171, 1234 and 1454.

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


TRANSITION_1022 = "migrate_1022_transition.sql"
TASK_970 = "migrate_970_task.sql"
HISTORY_1133 = "migrate_1133_history.sql"


def _ensure_act_rename(cn) -> list[str]:
    """#926/#879: activity.act and doing.act gain delete/restore/purge/rename."""
    applied: list[str] = []
    want = (
        "ENUM('create','send','reply','note','park','claim','unclaim','assign','unpark',"
        "'ship','done','back','hold','drop','focus','clear','finish','score','retire',"
        "'reclaim','remove','delete','restore','purge','rename')"
    )
    cur = cn.cursor()
    try:
        for table, default in (("activity", "create"), ("doing", "focus")):
            cur.execute(
                "SELECT COLUMN_TYPE FROM information_schema.COLUMNS "
                "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME=%s AND COLUMN_NAME='act'",
                (table,),
            )
            row = cur.fetchone()
            ctype = (row[0] if row else "") or ""
            # pre-0.8.0 books have no act yet; migrate_080 adds the full ENUM
            low = ctype.lower()
            if (not ctype) or all(a in low for a in ("delete", "restore", "purge", "rename")):
                continue
            _migrate()._apply_stmt(
                cur,
                f"ALTER TABLE `{table}` MODIFY COLUMN act {want} NOT NULL DEFAULT '{default}'",
            )
            applied.append(f"{table}.act+rename")
    finally:
        cur.close()
    return applied



def transition_1022_needed(cn) -> bool:
    """True when wake/transition/System from card 1022 are not yet on the book,
    or push_queue still exists (fold into wake), or wake lacks payload,
    or watcher.type still drifts from the tip ENUM (card 1059 name rows)."""
    cur = cn.cursor()
    try:
        if _migrate()._table_exists(cur, "push_queue"):
            return True
        if not _migrate()._table_exists(cur, "transition") or not _migrate()._table_exists(cur, "wake"):
            return True
        cur.execute(
            "SELECT COUNT(*) FROM information_schema.COLUMNS"
            " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'wake' AND COLUMN_NAME = 'payload'"
        )
        if int(cur.fetchone()[0] or 0) == 0:
            return True
        cur.execute(
            "SELECT COLUMN_TYPE FROM information_schema.COLUMNS"
            " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'activity' AND COLUMN_NAME = 'type'"
        )
        row = cur.fetchone()
        ctype = row[0] if row else ""
        if isinstance(ctype, (bytes, bytearray)):
            ctype = ctype.decode("utf-8")
        if "'wake'" not in str(ctype or ""):
            return True
        cur.execute(
            "SELECT COUNT(*) FROM name WHERE id = 0 AND type = 'desk' AND name = 'System'"
        )
        if int(cur.fetchone()[0] or 0) == 0:
            return True
        cur.execute(
            "SELECT COUNT(*) FROM seat WHERE desk_id = 0"
        )
        if int(cur.fetchone()[0] or 0) == 0:
            return True
        # desk_id on transition must be NOT NULL DEFAULT 0 (owner 2026-11-01)
        cur.execute(
            "SELECT IS_NULLABLE, COLUMN_DEFAULT FROM information_schema.COLUMNS"
            " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'transition' AND COLUMN_NAME = 'desk_id'"
        )
        row = cur.fetchone()
        if row and (str(row[0]).upper() == "YES" or str(row[1] or "") not in ("0", "0.0")):
            return True
        # card 1059: watcher.type must match tip (no 'name'; Oct 3 name-is-not-activity)
        if _migrate()._table_exists(cur, "watcher"):
            cur.execute(
                "SELECT COLUMN_TYPE FROM information_schema.COLUMNS"
                " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'watcher'"
                " AND COLUMN_NAME = 'type'"
            )
            row = cur.fetchone()
            wtype = row[0] if row else ""
            if isinstance(wtype, (bytes, bytearray)):
                wtype = wtype.decode("utf-8")
            tip = "enum('todo','doing','hold','score','wake')"
            if str(wtype or "") != tip:
                return True
        return False
    finally:
        cur.close()



def _ensure_transition_n(cn) -> list[str]:
    """card 1098: transition.n cycle count (default 1). Idempotent ADD COLUMN."""
    applied: list[str] = []
    cur = cn.cursor()
    try:
        if not _migrate()._table_exists(cur, "transition"):
            return applied
        if not _migrate()._column_exists(cur, "transition", "n"):
            cur.execute(
                "ALTER TABLE transition ADD COLUMN n INT UNSIGNED NOT NULL DEFAULT 1"
                " AFTER meta"
            )
            applied.append("transition.n")
            cn.commit()
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
    return applied


def _ensure_label_updated(cn) -> list[str]:
    """card 1153: label.updated, when ord was last set. Idempotent ADD COLUMN; an
    existing row starts at its created stamp (the only ord time the book has)."""
    applied: list[str] = []
    cur = cn.cursor()
    try:
        if not _migrate()._table_exists(cur, "label"):
            return applied
        if not _migrate()._column_exists(cur, "label", "updated"):
            cur.execute(
                "ALTER TABLE label ADD COLUMN updated DATETIME(6) NOT NULL"
                " DEFAULT CURRENT_TIMESTAMP(6) AFTER created"
            )
            cur.execute("UPDATE label SET updated = created")
            applied.append("label.updated")
            cn.commit()
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
    return applied



def _ensure_wake_retry_edge(cn) -> list[str]:
    """card 1111: wake error -> retry_armed / wake_retry. Idempotent INSERT IGNORE."""
    applied: list[str] = []
    cur = cn.cursor()
    try:
        if not _migrate()._table_exists(cur, "transition_edge"):
            return applied
        cur.execute(
            "INSERT IGNORE INTO transition_edge"
            " (activity_type, from_state, to_state, reason)"
            " VALUES ('wake', 'error', 'retry_armed', 'wake_retry')"
        )
        if cur.rowcount:
            applied.append("transition_edge.wake_retry_from_error")
            cn.commit()
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
    return applied


def _ensure_wake_lease_edges(cn) -> list[str]:
    """card 1140: wake lease edges (ring, done, expired, cleared). Idempotent INSERT IGNORE."""
    applied: list[str] = []
    cur = cn.cursor()
    try:
        if not _migrate()._table_exists(cur, "transition_edge"):
            return applied
        cur.execute(
            "INSERT IGNORE INTO transition_edge"
            " (activity_type, from_state, to_state, reason) VALUES"
            " ('wake', 'ring', 'lease_live', 'wake_sent'),"
            " ('wake', 'lease_live', 'done', 'wake_done'),"
            " ('wake', 'lease_live', 'expired', 'wake_expire'),"
            " ('wake', 'lease_live', 'cleared', 'clear')"
        )
        if cur.rowcount:
            applied.append("transition_edge.wake_lease_1140")
            cn.commit()
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
    return applied


def _ensure_connect_take_edges_1453(cn) -> list[str]:
    """card 1453: log a refused sit as busy and a --take as superseded. Idempotent INSERT IGNORE."""
    applied: list[str] = []
    cur = cn.cursor()
    try:
        if not _migrate()._table_exists(cur, "transition_edge"):
            return applied
        cur.execute(
            "INSERT IGNORE INTO transition_edge"
            " (activity_type, from_state, to_state, reason) VALUES"
            " ('doing','connected','connected','busy'),"
            " ('doing','connected','seated','superseded')"
        )
        if cur.rowcount:
            applied.append("transition_edge.connect_take_1453")
            cn.commit()
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
    return applied


def _ensure_wake_retry_taken_edge(cn) -> list[str]:
    """card 1454: a retry_armed wake taken by the desk is a real row (mill_push_take). Idempotent INSERT IGNORE."""
    applied: list[str] = []
    cur = cn.cursor()
    try:
        if not _migrate()._table_exists(cur, "transition_edge"):
            return applied
        cur.execute(
            "INSERT IGNORE INTO transition_edge"
            " (activity_type, from_state, to_state, reason) VALUES"
            " ('wake', 'retry_armed', 'taken', 'wake_deliver')"
        )
        if cur.rowcount:
            applied.append("transition_edge.wake_retry_taken_1454")
            cn.commit()
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
    return applied


def _ensure_wake_rollup_edges(cn) -> list[str]:
    """card 1456: each untaken wake the 7-day roll-up removes ends expired. Idempotent INSERT IGNORE."""
    applied: list[str] = []
    cur = cn.cursor()
    try:
        if not _migrate()._table_exists(cur, "transition_edge"):
            return applied
        cur.execute(
            "INSERT IGNORE INTO transition_edge"
            " (activity_type, from_state, to_state, reason) VALUES"
            " ('wake', 'queued', 'expired', 'wake_expire'),"
            " ('wake', 'sent', 'expired', 'wake_expire'),"
            " ('wake', 'missed', 'expired', 'wake_expire'),"
            " ('wake', 'error', 'expired', 'wake_expire'),"
            " ('wake', 'retry_armed', 'expired', 'wake_expire')"
        )
        if cur.rowcount:
            applied.append("transition_edge.wake_rollup_1456")
            cn.commit()
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
    return applied


# Card 1454: allowed edges no code writes, dropped on the owner's word (2026-12-04). Only the seed
# rows go; transition history rows stay (transition has no key to transition_edge).
DROPPED_EDGES_1454 = (
    ("doing", "active", "active", "doing_newer"),
    ("doing", "active", "finished", "finish_drop"),
    ("doing", "active", "finished", "finish_pass"),
    ("doing", "active", "finished", "finish_reply"),
    ("doing", "active", "waiting", "doing_wait"),
    ("doing", "idle", "active", "doing_put"),
    ("doing", "no_seat", "seated", "join"),
    ("doing", "seated", "reset", "reset_seat"),
    ("doing", "waiting", "waiting", "wait_cycle"),
    ("hold", "any", "same", "hold_peek"),
    ("hold", "held", "expired", "hold_expire"),
    ("hold", "refused", "held", "hold_wait_acquire"),
    ("mail", "any", "refused", "orphan_refuse"),
    ("mail", "any", "refused", "size_limit"),
    ("mail", "live", "deleted", "delete_probe"),
    ("mail", "none", "live", "reply"),
    ("mail", "unread", "unread", "preview"),
    ("score", "any", "refused", "score_refuse"),
    ("todo", "any", "same", "note"),
    ("wake", "any", "coalesced", "wake_coalesce"),
    ("wake", "any", "sitting", "wake_sit"),
    ("wake", "any", "skipped", "wake_skip"),
    ("wake", "fail", "retry_armed", "wake_retry"),
    ("wake", "idle", "push_pending", "wake_queue"),
    ("wake", "lease_live", "idle", "wake_sitting"),
    ("wake", "lease_live", "trail", "wake_trail"),
    ("wake", "left", "ring", "wake_ring"),
    ("wake", "none", "unread_owed", "wake_owed"),
    ("wake", "push_pending", "drained", "wake_deliver"),
    ("wake", "push_pending", "lease_live", "wake_fail"),
    ("wake", "push_pending", "lease_live", "wake_sent"),
    ("wake", "retry_armed", "drained", "wake_drain"),
    ("wake", "retry_armed", "idle", "wake_drain"),
    ("wake", "sitting", "left", "wake_leave"),
    ("wake", "unread_owed", "lease_live", "wake_fail"),
    ("wake", "unread_owed", "lease_live", "wake_sent"),
    ("wake", "unread_owed", "lost_unread", "wake_lost"),
)


def _drop_unwritten_edges_1454(cn) -> list[str]:
    """card 1454: delete the dropped edges from transition_edge. Idempotent; history rows stay readable."""
    applied: list[str] = []
    cur = cn.cursor()
    try:
        if not _migrate()._table_exists(cur, "transition_edge"):
            return applied
        gone = 0
        for edge in _migrate().DROPPED_EDGES_1454:
            cur.execute(
                "DELETE FROM transition_edge WHERE activity_type = %s AND from_state = %s"
                " AND to_state = %s AND reason = %s",
                edge,
            )
            gone += cur.rowcount
        if gone:
            applied.append("transition_edge.drop_unwritten_1454(%d)" % gone)
            cn.commit()
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
    return applied


def _ensure_tw_call_edges(cn) -> list[str]:
    """card 1223: a run's forwarded mill call is a same-state tw_call row. Idempotent INSERT IGNORE."""
    applied: list[str] = []
    cur = cn.cursor()
    try:
        if not _migrate()._table_exists(cur, "transition_edge"):
            return applied
        cur.execute(
            "INSERT IGNORE INTO transition_edge"
            " (activity_type, from_state, to_state, reason) VALUES"
            " ('doing', 'active', 'active', 'tw_call'),"
            " ('doing', 'waiting', 'waiting', 'tw_call')"
        )
        if cur.rowcount:
            applied.append("transition_edge.tw_call_1223")
            cn.commit()
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
    return applied


def _ensure_mail_body_replace_edge(cn) -> list[str]:
    """card 1469: mail handled -> unread / body_replace. Idempotent INSERT IGNORE."""
    applied: list[str] = []
    cur = cn.cursor()
    try:
        if not _migrate()._table_exists(cur, "transition_edge"):
            return applied
        cur.execute(
            "INSERT IGNORE INTO transition_edge"
            " (activity_type, from_state, to_state, reason)"
            " VALUES ('mail', 'handled', 'unread', 'body_replace')"
        )
        if cur.rowcount:
            applied.append("transition_edge.mail_body_replace_1469")
            cn.commit()
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
    return applied


def _ensure_wake_auto_id(cn) -> list[str]:
    """card 1113: wake is payload first, as mail and todo. wake.id is AUTO_INCREMENT, past every wake id in
    activity (rollup deletes wake rows and keeps their activity rows), and fk_wake_activity is gone (the
    wake row is written before its activity row). Idempotent.
    """
    applied: list[str] = []
    cur = cn.cursor()
    try:
        if not _migrate()._table_exists(cur, "wake"):
            return applied
        cur.execute(
            "SELECT 1 FROM information_schema.TABLE_CONSTRAINTS WHERE TABLE_SCHEMA = DATABASE()"
            " AND TABLE_NAME = 'wake' AND CONSTRAINT_NAME = 'fk_wake_activity'"
        )
        if cur.fetchone():
            _migrate()._apply_stmt(cur, "ALTER TABLE wake DROP FOREIGN KEY fk_wake_activity")
            applied.append("wake_drop_fk_activity")
        cur.execute(
            "SELECT EXTRA FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = DATABASE()"
            " AND TABLE_NAME = 'wake' AND COLUMN_NAME = 'id'"
        )
        row = cur.fetchone()
        if row and "auto_increment" not in str(row[0]).lower():
            _migrate()._apply_stmt(cur, "ALTER TABLE wake MODIFY id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT")
            applied.append("wake_auto_id")
        cur.execute("SELECT IFNULL(MAX(id), 0) FROM activity WHERE type = 'wake'")
        top = int(cur.fetchone()[0])
        if top:
            # Only raises the counter: InnoDB keeps it at or past MAX(wake.id) + 1.
            cur.execute(f"ALTER TABLE wake AUTO_INCREMENT = {top + 1}")
        cn.commit()
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
    return applied



def _ensure_wake_cause_id_idx(cn) -> list[str]:
    """card 1171: wake (cause, cause_id, state) for mill_mail_delete's find. Additive; no wipe."""
    applied: list[str] = []
    cur = cn.cursor()
    try:
        if _migrate()._table_exists(cur, "wake") and not _migrate()._index_exists(cur, "wake", "idx_cause_id"):
            cur.execute("ALTER TABLE wake ADD KEY idx_cause_id (cause, cause_id, state)")
            applied.append("wake.idx_cause_id")
        cn.commit()
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
    return applied


def _ensure_name_type_idx(cn) -> list[str]:
    """card 1234: name (type, name) for reading one type's names. Not unique: idx_name stays the only
    unique name key (card 1163). Additive and idempotent; runs after apply_1163, which drops the old idx_type."""
    applied: list[str] = []
    cur = cn.cursor()
    try:
        if _migrate()._table_exists(cur, "name") and not _migrate()._index_exists(cur, "name", "idx_type_name"):
            cur.execute("ALTER TABLE name ADD KEY idx_type_name (type, name)")
            applied.append("name.idx_type_name")
        cn.commit()
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
    return applied


def apply_transition_1022(cn) -> list[str]:
    """card 1022: fold push_queue into wake, transition table, System desk id 0. Idempotent."""
    if not _migrate().transition_1022_needed(cn):
        return []
    applied: list[str] = []
    cur = cn.cursor()
    try:
        # If transition exists with nullable desk_id, widen in place before / with migrate.
        if _migrate()._table_exists(cur, "transition"):
            cur.execute(
                "SELECT IS_NULLABLE FROM information_schema.COLUMNS"
                " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'transition'"
                " AND COLUMN_NAME = 'desk_id'"
            )
            row = cur.fetchone()
            if row and str(row[0]).upper() == "YES":
                cur.execute(
                    "UPDATE transition SET desk_id = 0 WHERE desk_id IS NULL"
                )
                cur.execute(
                    "ALTER TABLE transition MODIFY desk_id BIGINT UNSIGNED NOT NULL DEFAULT 0"
                )
                applied.append("transition.desk_id_not_null")
        for stmt in _migrate().split_script((_migrate().sql_dir() / _migrate().TRANSITION_1022).read_text(encoding="utf-8-sig")):
            _migrate()._apply_stmt(cur, stmt)
            if cur.with_rows:
                cur.fetchall()
        # Fold push_queue rows into activity+wake, then drop push_queue.
        if _migrate()._table_exists(cur, "push_queue"):
            cur.execute(
                "INSERT IGNORE INTO activity (type, id, created, updated, desk_id, roster_id, act) "
                "SELECT 'wake', pq.id, pq.created, pq.created, 0, 1, 'ring' FROM push_queue pq"
            )
            cur.execute(
                "INSERT IGNORE INTO wake (id, type, desk_id, cause, state, payload, created) "
                "SELECT pq.id, 'wake', pq.desk_id, pq.kind, pq.outcome, pq.payload, pq.created "
                "FROM push_queue pq"
            )
            cur.execute("DROP TABLE push_queue")
            applied.append("fold_push_queue_into_wake")
        applied.append(_migrate().TRANSITION_1022)
        cn.commit()
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
    return applied


def task_970_needed(cn) -> bool:
    """Both act enums share the task value (card 970); a missing act column (doing, card 1207) is skipped."""
    cur = cn.cursor()
    try:
        for table in ("activity", "doing"):
            cur.execute(
                "SELECT COLUMN_TYPE FROM information_schema.COLUMNS"
                " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s AND COLUMN_NAME = 'act'",
                (table,),
            )
            row = cur.fetchone()
            if row is None:  # card 1207: doing.act is gone; nothing to widen
                continue
            ctype = row[0]
            if isinstance(ctype, (bytes, bytearray)):
                ctype = ctype.decode("utf-8")
            if "'task'" not in str(ctype):
                return True
        return False
    finally:
        cur.close()


def apply_task_970(cn) -> list[str]:
    """Append task without rewriting or narrowing an existing enum. Idempotent."""
    if not _migrate().task_970_needed(cn):
        return []
    cur = cn.cursor()
    try:
        for stmt in _migrate().split_script((_migrate().sql_dir() / _migrate().TASK_970).read_text(encoding="utf-8-sig")):
            _migrate()._apply_stmt(cur, stmt)
            if cur.with_rows:
                cur.fetchall()
        cn.commit()
        return [_migrate().TASK_970]
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()


def history_1133_needed(cn) -> bool:
    """Card 1133: True while the book lacks activity_history, a body stamp column, todo.meta, the replace act,
    or still has a card document that is not split into body and meta (meta NULL)."""
    cur = cn.cursor()
    try:
        if not _migrate()._table_exists(cur, "activity_history"):
            return True
        cur.execute(
            "SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = DATABASE()"
            " AND ((TABLE_NAME = 'mail' AND COLUMN_NAME IN ('body_updated', 'body_updater_id'))"
            " OR (TABLE_NAME = 'todo' AND COLUMN_NAME IN ('meta', 'body_updated', 'body_updater_id')))"
        )
        if int(cur.fetchone()[0] or 0) < 5:
            return True
        for table in ("activity", "doing"):
            cur.execute(
                "SELECT COLUMN_TYPE FROM information_schema.COLUMNS"
                " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s AND COLUMN_NAME = 'act'",
                (table,),
            )
            row = cur.fetchone()
            if row is None:  # card 1207: doing.act is gone; nothing to widen
                continue
            ctype = row[0]
            if isinstance(ctype, (bytes, bytearray)):
                ctype = ctype.decode("utf-8")
            if "'replace'" not in str(ctype):
                return True
        cur.execute("SELECT EXISTS (SELECT 1 FROM todo WHERE meta IS NULL)")
        return bool(int(cur.fetchone()[0] or 0))
    finally:
        cur.close()


def apply_history_1133(cn) -> list[str]:
    """Card 1133: body stamps, todo meta, activity_history and the replace act; splits each card document into
    body (the text) and meta (the rest). Each step checks the book first. Idempotent."""
    if not _migrate().history_1133_needed(cn):
        return []
    cur = cn.cursor()
    try:
        for stmt in _migrate().split_script((_migrate().sql_dir() / _migrate().HISTORY_1133).read_text(encoding="utf-8-sig")):
            _migrate()._apply_stmt(cur, stmt)
            if cur.with_rows:
                cur.fetchall()
        cn.commit()
        return [_migrate().HISTORY_1133]
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
