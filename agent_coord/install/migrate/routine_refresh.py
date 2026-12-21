"""Refreshing procedures, functions and foreign keys on an existing book: the watcher
hint, the whole-file procedure refreshes, the payload foreign key drop, the function
refresh and the activity soft delete.

Split out of agent_coord/install/migrate.py with no behavior change.
"""
from __future__ import annotations

import re

from typing import Any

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


def _ensure_watcher_hint(cn) -> list[str]:
    """Alpha additive: watcher.hint + mill_watcher_* refresh (no full wipe)."""
    applied: list[str] = []
    cur = cn.cursor()
    try:
        _migrate()._apply_stmt(
            cur,
            "ALTER TABLE watcher ADD COLUMN hint "
            "VARCHAR(4096) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci NULL",
        )
        if _migrate()._column_exists(cur, "watcher", "hint"):
            applied.append("watcher.hint")
        # Refresh watcher procedures from sp_activity.sql (set_hint + select hint)
        sp = _migrate().sql_dir() / "sp_activity.sql"
        if sp.is_file():
            blob = sp.read_text(encoding="utf-8-sig")
            keep = (
                "mill_watcher_put",
                "mill_watcher_roster",
                "mill_watcher_delete",
                "mill_watcher_select",
                "mill_watcher_set_hint",
            )
            for stmt in _migrate().split_script(blob):
                s = stmt.strip()
                low = s.lower()
                if any(k in low for k in ("drop procedure if exists mill_watcher", "create procedure mill_watcher")):
                    if any(k in low for k in keep) or "mill_watcher" in low:
                        _migrate()._apply_stmt(cur, stmt)
            applied.append("sp_watcher_hint")
        cn.commit()
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
    return applied



# Whole-file procedure refresh. Every DROP/CREATE PROCEDURE in these files is
# re-applied on each ensure. mill_join_upsert and mill_member_put/delete once
# called mill_watcher_put/delete('name', ...). Tip mill_watcher_* take
# ENUM('todo','doing','hold','score') (#818; 'join' before), so a stale caller fails the seat mint.
# sp_name.sql rides along (name_type shape: mill_name_host/delete/rename/reclaim).
# Order: after _ensure_watcher_hint so the callees are tip first.
# sp_hold.sql: an existing book must pick up the #194 re-hold refresh in mill_hold_upsert.
# sp_label.sql: mill_label_delete must refuse an unknown name (#202).
# sp_mail.sql: mill_mail_select takes the desk only (#201). A 3-arg leftover must be replaced.
# sp_mail/sp_todo/sp_score (#216): payload-first inserts and no FOREIGN_KEY_CHECKS toggles
# in any writer, so every procedure in those files must reach an existing book.
# Card 1099: these five files CALL mill_transition_put. They must not install
# until transition_edge has the tip add and prune (see _ensure_sp_after_edges).
_SP_AFTER_EDGES: tuple[str, ...] = (
    "sp_cmd.sql",
    "sp_doing.sql",
    "sp_hold.sql",
    "sp_mail.sql",
    "sp_push.sql",
)

_SP_FULL_REFRESH: tuple[str, ...] = (
    "sp_name.sql",
    "sp_member.sql",
    "sp_todo.sql",
    "sp_join.sql",
    "sp_score.sql",
    "sp_label.sql",
    "sp_tree.sql",
)

# #216: activity is the timeline, not a parent. A payload row is written first and its
# table assigns the id, so these FKs from payload to activity are dropped on an existing
# book. fk_label_activity and fk_tree_activity stay (they point at a row that exists).
_PAYLOAD_ACTIVITY_FKS: tuple[tuple[str, str], ...] = (
    ("mail", "fk_mail_activity"),
    ("todo", "fk_todo_activity"),
    ("join", "fk_join_activity"),  # pre-#818 books; the 818 migration renames join to doing
    ("hold", "fk_hold_activity"),
    ("score", "fk_score_activity"),
)


def _ensure_payload_fk_drop(cn) -> list[str]:
    """#216: drop payload -> activity FKs when present. Idempotent (no-op once gone)."""
    applied: list[str] = []
    cur = cn.cursor()
    try:
        for table, name in _migrate()._PAYLOAD_ACTIVITY_FKS:
            if not _migrate()._table_exists(cur, table):
                continue
            if _migrate()._fk_exists(cur, table, name):
                cur.execute(f"ALTER TABLE `{_migrate()._ident(table)}` DROP FOREIGN KEY `{_migrate()._ident(name)}`")
                applied.append(f"drop:{name}")
        cn.commit()
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
    return applied



def _ensure_sp_after_edges(cn) -> list[str]:
    """card 1099: install the procedures that CALL mill_transition_put, only after
    the tip transition_edge add and prune have been committed."""
    applied: list[str] = []
    cur = cn.cursor()
    try:
        if not _migrate()._table_exists(cur, "transition_edge"):
            return applied
        for path_name in _migrate()._SP_AFTER_EDGES:
            sp = _migrate().sql_dir() / path_name
            if not sp.is_file():
                continue
            blob = sp.read_text(encoding="utf-8-sig")
            for stmt in _migrate().split_script(blob):
                low = stmt.strip().lower()
                if low.startswith("drop procedure") or low.startswith("create procedure"):
                    _migrate()._apply_stmt(cur, stmt)
            applied.append(path_name)
        cn.commit()
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
    return applied


def _ensure_sp_full(cn) -> list[str]:
    """Alpha: refresh every procedure in _SP_FULL_REFRESH from tip (no tables, no wipe)."""
    applied: list[str] = []
    cur = cn.cursor()
    try:
        for path_name in _migrate()._SP_FULL_REFRESH:
            sp = _migrate().sql_dir() / path_name
            if not sp.is_file():
                continue
            blob = sp.read_text(encoding="utf-8-sig")
            for stmt in _migrate().split_script(blob):
                low = stmt.strip().lower()
                if low.startswith("drop procedure") or low.startswith("create procedure"):
                    _migrate()._apply_stmt(cur, stmt)
            applied.append(path_name)
        cn.commit()
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
    return applied


# #722: functions an existing book refreshes from tip (Office alias of roster id 1).
_FN_REFRESH: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("fn_name.sql", ("mill_name_get", "mill_name_put")),
    # #818 PR B: when a doing entry ended (its own event, or cleared).
    ("sp_doing.sql", ("mill_doing_end", "mill_doing_cleared")),
)


def _ensure_fn_refresh(cn) -> list[str]:
    """Refresh the named stored functions from tip (no tables, no wipe)."""
    applied: list[str] = []
    cur = cn.cursor()
    try:
        for path_name, keep in _migrate()._FN_REFRESH:
            sp = _migrate().sql_dir() / path_name
            if not sp.is_file():
                continue
            blob = sp.read_text(encoding="utf-8-sig")
            for stmt in _migrate().split_script(blob):
                low = stmt.strip().lower()
                m = re.match(r"(?:drop|create)\s+function\s+(?:if\s+exists\s+)?`?(\w+)", low)
                if m and m.group(1) in keep:
                    _migrate()._apply_stmt(cur, stmt)
            applied.append(path_name + ":functions")
        cn.commit()
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
    return applied


def _ensure_activity_soft_delete(cn) -> list[str]:
    """Alpha additive: activity.deleted + soft-delete *_delete + mill_activity_select/mill_between state."""
    applied: list[str] = []
    cur = cn.cursor()
    try:
        _migrate()._apply_stmt(
            cur,
            "ALTER TABLE activity ADD COLUMN deleted "
            "DATETIME(6) NULL AFTER updated",
        )
        if _migrate()._column_exists(cur, "activity", "deleted"):
            applied.append("activity.deleted")
        # BEFORE DELETE tree guards (human addendum / soft-delete #89).
        tables = _migrate().sql_dir() / "tables.sql"
        if tables.is_file():
            blob = tables.read_text(encoding="utf-8-sig")
            keep = (
                "todo_no_delete_in_tree",
                "mail_no_delete_in_tree",
                "hold_no_delete_in_tree",
                "hold_no_delete",
                "join_no_delete_in_tree",  # DROP only: pre-#818 books (#818 renames join to doing)
                "doing_no_delete_in_tree",
                "score_no_delete_in_tree",
                "name_no_delete",
            )
            for stmt in _migrate().split_script(blob):
                low = stmt.strip().lower()
                if not (
                    low.startswith("drop trigger") or low.startswith("create trigger")
                ):
                    continue
                if any(k in low for k in keep):
                    _migrate()._apply_stmt(cur, stmt)
            applied.append("no_delete_in_tree_triggers")
        # Refresh delete + select procedures (bucket/span untouched).
        for path_name, keep in (
            # 0.6.13 writer gaps: mail insert (payload first, LAST_INSERT_ID, then activity #216; project|role),
            # to_put (no project mint), hold release + reclaim gate, score delete (p_id, p_desk).
            # card 1099: mill_mail_delete is not here; it CALLs mill_transition_put and installs in
            # _ensure_sp_after_edges with the rest of sp_mail.sql.
            ("sp_mail.sql", ("mill_mail_insert", "mill_mail_to_put")),
            # Delete SPs take the card off every tree plan (mill_tree_detach, children move up).
            ("sp_tree.sql", ("mill_tree_remove", "mill_tree_detach")),
            ("sp_todo.sql", ("mill_todo_delete", "mill_todo_select", "mill_todo_insert", "mill_todo_insert_attached")),
            ("sp_score.sql", (
                "mill_score_delete",
                "mill_score_upsert",
                "mill_score_admin_upsert",
                "mill_score_select",
                "mill_score_event",
                "mill_wall_event",
                "mill_score_evidence_purge",
            )),  # F2 revive in upsert; #204 purge is not part of the write
            ("sp_join.sql", ("mill_join_reset",)),
            ("sp_hold.sql", ("mill_hold_delete", "mill_hold_release_other")),
            ("sp_name.sql", ("mill_name_reclaim",)),
            ("sp_floor_scope.sql", ("mill_floor_part",)),  # perf: JOIN mill_floor_desk, mail dests
            # state any type (#91); mill_span reads Office by id 1 (#722).
            ("sp_activity.sql", ("mill_activity_select", "mill_activity_get", "mill_between", "mill_span")),
        ):
            sp = _migrate().sql_dir() / path_name
            if not sp.is_file():
                continue
            blob = sp.read_text(encoding="utf-8-sig")
            for stmt in _migrate().split_script(blob):
                s = stmt.strip()
                low = s.lower()
                if not (
                    low.startswith("drop procedure") or low.startswith("create procedure")
                ):
                    continue
                if any(k in low for k in keep):
                    _migrate()._apply_stmt(cur, stmt)
            applied.append(path_name + ":soft_delete_state")
        cn.commit()
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
    return applied



# FK delete rules flipped on an existing book (tables.sql covers a new book).
# (table, constraint, columns, ref_table, ref_columns, rule)
# Every mill FK to name is RESTRICT. Payloads have no FK to activity (#216, see
# _PAYLOAD_ACTIVITY_FKS); do not list one here or ensure would add it back.
# Kept as they are: fk_label_activity (CASCADE), fk_mail_to_mail (CASCADE), human_* FKs.
_FK_RULES: tuple[tuple[str, str, str, str, str, str], ...] = (
    ("seat", "fk_seat_desk", "desk_id", "name", "id", "RESTRICT"),  # #96 (#818: was join)
    ("doing", "fk_doing_desk", "desk_id", "name", "id", "RESTRICT"),  # #818
    ("doing", "fk_doing_roster", "roster_id", "name", "id", "RESTRICT"),  # #818
    ("score_evidence", "fk_score_evidence_score", "score_id", "score", "id", "RESTRICT"),  # #95
    ("score_point", "fk_score_point_score", "score_id", "score", "id", "RESTRICT"),  # #288
    ("score_point", "fk_score_point_desk", "desk_id", "name", "id", "RESTRICT"),  # #288
    ("activity", "fk_activity_desk", "desk_id", "name", "id", "RESTRICT"),  # F1
    ("activity", "fk_activity_roster", "roster_id", "name", "id", "RESTRICT"),
    ("member", "fk_member_name", "name_id", "name", "id", "RESTRICT"),
    ("member", "fk_member_desk", "desk_id", "name", "id", "RESTRICT"),
    ("label", "fk_label_name", "name_id", "name", "id", "RESTRICT"),
    ("tree", "fk_tree_name", "name_id", "name", "id", "RESTRICT"),
    ("tree", "fk_tree_activity", "type,id", "activity", "type,id", "RESTRICT"),
    ("watcher", "fk_watcher_desk", "desk_id", "name", "id", "RESTRICT"),
    ("mail", "fk_mail_desk", "desk_id", "name", "id", "RESTRICT"),
    ("mail", "fk_mail_roster", "roster_id", "name", "id", "RESTRICT"),
    ("mail_to", "fk_mail_to_desk", "desk_id", "name", "id", "RESTRICT"),
    ("todo", "fk_todo_roster", "roster_id", "name", "id", "RESTRICT"),
    ("todo", "fk_todo_updated", "updated_id", "name", "id", "RESTRICT"),
    ("todo", "fk_todo_creator", "creator_id", "name", "id", "RESTRICT"),
    ("todo", "fk_todo_assigned", "assigned_id", "name", "id", "RESTRICT"),
    ("hold", "fk_hold_desk", "desk_id", "name", "id", "RESTRICT"),
    ("hold", "fk_hold_res", "resource_id", "name", "id", "RESTRICT"),
    ("score", "fk_score_roster", "roster_id", "name", "id", "RESTRICT"),
    ("score", "fk_score_desk", "desk_id", "seat", "desk_id", "RESTRICT"),
    ("wake", "fk_wake_desk", "desk_id", "seat", "desk_id", "RESTRICT"),
)


def _cols(spec: str) -> str:
    return ", ".join(f"`{_migrate()._ident(c)}`" for c in spec.split(","))


def _fk_delete_rule(cur, table: str, name: str) -> str | None:
    cur.execute(
        "SELECT DELETE_RULE FROM information_schema.REFERENTIAL_CONSTRAINTS "
        "WHERE CONSTRAINT_SCHEMA = DATABASE() AND TABLE_NAME=%s AND CONSTRAINT_NAME=%s "
        "LIMIT 1",
        (table, name),
    )
    row = cur.fetchone()
    return None if row is None else str(row[0]).upper()


def _ensure_fk_rules(cn) -> list[str]:
    """Alpha: drop + re-add FKs whose ON DELETE rule changed (#95 / #96 / F1 / name RESTRICT). Idempotent."""
    applied: list[str] = []
    cur = cn.cursor()
    try:
        for table, name, col, ref, ref_col, rule in _migrate()._FK_RULES:
            if not _migrate()._table_exists(cur, table):
                continue
            # Card 1214 drops score.roster_id. Do not add fk_score_roster back.
            if any(not _migrate()._column_exists(cur, table, c.strip()) for c in col.split(",")):
                continue
            have = _migrate()._fk_delete_rule(cur, table, name)
            if have == rule or (rule == "RESTRICT" and have == "NO ACTION"):
                continue
            if have is not None:
                cur.execute(f"ALTER TABLE `{table}` DROP FOREIGN KEY `{name}`")
            cur.execute(
                f"ALTER TABLE `{table}` ADD CONSTRAINT `{name}` FOREIGN KEY ({_migrate()._cols(col)}) "
                f"REFERENCES `{ref}` ({_migrate()._cols(ref_col)}) ON DELETE {rule}"
            )
            applied.append(f"{name}:{rule}")
        cn.commit()
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
    return applied


def _fk_exists(cur, table: str, name: str) -> bool:
    cur.execute(
        "SELECT 1 FROM information_schema.TABLE_CONSTRAINTS "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s AND CONSTRAINT_NAME = %s "
        "AND CONSTRAINT_TYPE = 'FOREIGN KEY' LIMIT 1",
        (table, name),
    )
    return cur.fetchone() is not None
