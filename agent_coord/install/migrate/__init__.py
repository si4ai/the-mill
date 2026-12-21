"""Mill schema ensure. Init and Coord both run this. No session tokens here.

Fresh office / attempt 2: apply agent_coord/server/sql/ (wipe + tables + fn_ + sp_).
sql/ is not a migrate ladder.

Split into this package (agent_coord/install/migrate/) with no behavior change. Every
name of the former migrate.py is re-exported here, so existing imports keep working.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from agent_coord.install.migrate import sql_files as _sql_files
from agent_coord.install.migrate import routine_refresh as _routine_refresh
from agent_coord.install.migrate import column_steps as _column_steps
from agent_coord.install.migrate import roster_doing_upgrades as _roster_doing_upgrades
from agent_coord.install.migrate import schema_080 as _schema_080
from agent_coord.install.migrate import sql_stamp as _sql_stamp
from agent_coord.install.migrate import transition_1022 as _transition_1022
from agent_coord.install.migrate import name_types_1163 as _name_types_1163
from agent_coord.install.migrate import doing_1207 as _doing_1207
from agent_coord.install.migrate import score_1212_1214 as _score_1212_1214

_IDENT = _sql_files._IDENT
_ALTER_TABLE = _sql_files._ALTER_TABLE
_ADD_COLUMN = _sql_files._ADD_COLUMN
_ADD_KEY = _sql_files._ADD_KEY
_split_sql = _sql_files._split_sql
schema_path = _sql_files.schema_path
sql_dir = _sql_files.sql_dir
sql_apply_order = _sql_files.sql_apply_order
split_script = _sql_files.split_script
apply_records = _sql_files.apply_records
_drop_functions = _sql_files._drop_functions
_ident = _sql_files._ident
_table_exists = _sql_files._table_exists
_column_exists = _sql_files._column_exists
_index_exists = _sql_files._index_exists
_apply_stmt = _sql_files._apply_stmt
del _sql_files

_ensure_watcher_hint = _routine_refresh._ensure_watcher_hint
_SP_AFTER_EDGES = _routine_refresh._SP_AFTER_EDGES
_SP_FULL_REFRESH = _routine_refresh._SP_FULL_REFRESH
_PAYLOAD_ACTIVITY_FKS = _routine_refresh._PAYLOAD_ACTIVITY_FKS
_fk_exists = _routine_refresh._fk_exists
_ensure_payload_fk_drop = _routine_refresh._ensure_payload_fk_drop
_ensure_sp_after_edges = _routine_refresh._ensure_sp_after_edges
_ensure_sp_full = _routine_refresh._ensure_sp_full
_FN_REFRESH = _routine_refresh._FN_REFRESH
_ensure_fn_refresh = _routine_refresh._ensure_fn_refresh
_ensure_activity_soft_delete = _routine_refresh._ensure_activity_soft_delete
_FK_RULES = _routine_refresh._FK_RULES
_cols = _routine_refresh._cols
_fk_delete_rule = _routine_refresh._fk_delete_rule
_ensure_fk_rules = _routine_refresh._ensure_fk_rules
del _routine_refresh

_ensure_mail_read_stamp = _column_steps._ensure_mail_read_stamp
_ensure_mail_sp = _column_steps._ensure_mail_sp
_ensure_push_expired = _column_steps._ensure_push_expired
_ensure_join_token_hash = _column_steps._ensure_join_token_hash
_ensure_join_endpoint_key = _column_steps._ensure_join_endpoint_key
_ensure_seat_wake_on_default = _column_steps._ensure_seat_wake_on_default
_ensure_join_wake_on = _column_steps._ensure_join_wake_on
_WAITING_TYPE = _column_steps._WAITING_TYPE
_ensure_doing_waiting = _column_steps._ensure_doing_waiting
_TREE_READ_SQL = _column_steps._TREE_READ_SQL
_ensure_mail_to_unread = _column_steps._ensure_mail_to_unread
_ensure_activity_roster = _column_steps._ensure_activity_roster
_SCORE_POINT_SQL = _column_steps._SCORE_POINT_SQL
_ensure_mail_to_asked = _column_steps._ensure_mail_to_asked
_ensure_mail_to_turn = _column_steps._ensure_mail_to_turn
_ensure_todo_done_when = _column_steps._ensure_todo_done_when
_ensure_todo_claimed_at = _column_steps._ensure_todo_claimed_at
_ensure_score_series = _column_steps._ensure_score_series
_ensure_score_one_name = _column_steps._ensure_score_one_name
_ensure_tree_read = _column_steps._ensure_tree_read
_ensure_label_ord = _column_steps._ensure_label_ord
_ensure_name_trashed = _column_steps._ensure_name_trashed
del _column_steps

ROSTER_070 = _roster_doing_upgrades.ROSTER_070
DOING_818 = _roster_doing_upgrades.DOING_818
roster_070_needed = _roster_doing_upgrades.roster_070_needed
apply_roster_070 = _roster_doing_upgrades.apply_roster_070
reload_routines = _roster_doing_upgrades.reload_routines
doing_818_needed = _roster_doing_upgrades.doing_818_needed
apply_doing_818 = _roster_doing_upgrades.apply_doing_818
del _roster_doing_upgrades

MIGRATE_080 = _schema_080.MIGRATE_080
STEPS_080 = _schema_080.STEPS_080
_REFUSE_080 = _schema_080._REFUSE_080
Migrate080Refused = _schema_080.Migrate080Refused
_perf_on = _schema_080._perf_on
_lock_status = _schema_080._lock_status
_timed_080 = _schema_080._timed_080
_helpers_080 = _schema_080._helpers_080
_preflight_rows = _schema_080._preflight_rows
_report_080 = _schema_080._report_080
_is_main_book = _schema_080._is_main_book
preflight_080 = _schema_080.preflight_080
_triggers_080 = _schema_080._triggers_080
_book_is_1163 = _schema_080._book_is_1163
apply_080 = _schema_080.apply_080
del _schema_080

SQL_FIX = _sql_stamp.SQL_FIX
_STAMP_FN = _sql_stamp._STAMP_FN
sql_digest = _sql_stamp.sql_digest
_stamp_sql = _sql_stamp._stamp_sql
_ROUTINES_FN = _sql_stamp._ROUTINES_FN
_ROUTINE_RE = _sql_stamp._ROUTINE_RE
shipped_routines = _sql_stamp.shipped_routines
_routine_rows = _sql_stamp._routine_rows
routines_fingerprint = _sql_stamp.routines_fingerprint
_stamp_routines = _sql_stamp._stamp_routines
_read_stamp = _sql_stamp._read_stamp
sql_state = _sql_stamp.sql_state
_PLAN_STEP = _sql_stamp._PLAN_STEP
ensure_plan = _sql_stamp.ensure_plan
install_sql = _sql_stamp.install_sql
del _sql_stamp

TRANSITION_1022 = _transition_1022.TRANSITION_1022
TASK_970 = _transition_1022.TASK_970
HISTORY_1133 = _transition_1022.HISTORY_1133
_ensure_act_rename = _transition_1022._ensure_act_rename
transition_1022_needed = _transition_1022.transition_1022_needed
_ensure_transition_n = _transition_1022._ensure_transition_n
_ensure_label_updated = _transition_1022._ensure_label_updated
_ensure_wake_retry_edge = _transition_1022._ensure_wake_retry_edge
_ensure_wake_lease_edges = _transition_1022._ensure_wake_lease_edges
_ensure_connect_take_edges_1453 = _transition_1022._ensure_connect_take_edges_1453
_ensure_wake_retry_taken_edge = _transition_1022._ensure_wake_retry_taken_edge
_ensure_wake_rollup_edges = _transition_1022._ensure_wake_rollup_edges
DROPPED_EDGES_1454 = _transition_1022.DROPPED_EDGES_1454
_drop_unwritten_edges_1454 = _transition_1022._drop_unwritten_edges_1454
_ensure_tw_call_edges = _transition_1022._ensure_tw_call_edges
_ensure_mail_body_replace_edge = _transition_1022._ensure_mail_body_replace_edge
_ensure_wake_auto_id = _transition_1022._ensure_wake_auto_id
_ensure_wake_cause_id_idx = _transition_1022._ensure_wake_cause_id_idx
_ensure_name_type_idx = _transition_1022._ensure_name_type_idx
apply_transition_1022 = _transition_1022.apply_transition_1022
task_970_needed = _transition_1022.task_970_needed
apply_task_970 = _transition_1022.apply_task_970
history_1133_needed = _transition_1022.history_1133_needed
apply_history_1133 = _transition_1022.apply_history_1133
del _transition_1022

Migrate1163Refused = _name_types_1163.Migrate1163Refused
NAME_RANK_1163 = _name_types_1163.NAME_RANK_1163
_NAME_POINTERS_1163 = _name_types_1163._NAME_POINTERS_1163
_RESHAPE_1163 = _name_types_1163._RESHAPE_1163
free_name_suffix = _name_types_1163.free_name_suffix
_index_cols = _name_types_1163._index_cols
_drop_fk = _name_types_1163._drop_fk
_name_taken = _name_types_1163._name_taken
_trigger_statement = _name_types_1163._trigger_statement
_install_name_fixed = _name_types_1163._install_name_fixed
_ensure_focus_label_column = _name_types_1163._ensure_focus_label_column
_link_focus_labels = _name_types_1163._link_focus_labels
_rename_name_collisions = _name_types_1163._rename_name_collisions
_preflight_name_types = _name_types_1163._preflight_name_types
_drop_index_if = _name_types_1163._drop_index_if
_reshape_1163 = _name_types_1163._reshape_1163
name_type_trigger_sql = _name_types_1163.name_type_trigger_sql
_install_name_type_triggers = _name_types_1163._install_name_type_triggers
_drop_kind_checks = _name_types_1163._drop_kind_checks
apply_1163 = _name_types_1163.apply_1163
del _name_types_1163

_MOVE_ACTS_1207 = _doing_1207._MOVE_ACTS_1207
_MOVE_EDGE_1207 = _doing_1207._MOVE_EDGE_1207
_TAKE_OVER_1207 = _doing_1207._TAKE_OVER_1207
_CLAIM_REASONS_1207 = _doing_1207._CLAIM_REASONS_1207
_EDGES_1207 = _doing_1207._EDGES_1207
_NAME_REASONS_1207 = _doing_1207._NAME_REASONS_1207
SEAT_DOING_SQL_1207 = _doing_1207.SEAT_DOING_SQL_1207
DOING_COLS_SQL_1207 = _doing_1207.DOING_COLS_SQL_1207
_alter_1207 = _doing_1207._alter_1207
_drain = _doing_1207._drain
_BOOK_TO_UTC_1207 = _doing_1207._BOOK_TO_UTC_1207
_reanchor_connect_1207 = _doing_1207._reanchor_connect_1207
apply_1207 = _doing_1207.apply_1207
apply_1200 = _doing_1207.apply_1200
del _doing_1207

apply_1212 = _score_1212_1214.apply_1212
_drop_score_triggers = _score_1212_1214._drop_score_triggers
_delete_score_row = _score_1212_1214._delete_score_row
_merge_score_row = _score_1212_1214._merge_score_row
_activity_desk_matches = _score_1212_1214._activity_desk_matches
_report_non_numeric_values = _score_1212_1214._report_non_numeric_values
_seat_holds = _score_1212_1214._seat_holds
_cleanup_score_rows = _score_1212_1214._cleanup_score_rows
apply_1214 = _score_1212_1214.apply_1214
del _score_1212_1214

def _package_files() -> list[Path]:
    """Every module of this package, __init__.py first, then by name. Their bytes are
    part of the SQL digest (#614), as the former migrate.py's bytes were."""
    here = Path(__file__).resolve().parent
    rest = sorted(p for p in here.glob("*.py") if p.name != "__init__.py")
    return [here / "__init__.py"] + rest


def ensure(cn) -> dict[str, Any]:
    """The one migration entry: tables, then routines, then the stamp of this
    pack's SQL digest (#614). mill install and mill install sql --apply call it."""
    res = _ensure_steps(cn)
    _stamp_sql(cn, sql_digest())
    _stamp_routines(cn)
    return res


def _ensure_steps(cn) -> dict[str, Any]:
    """0.4 book. Skip if activity exists (do not re-apply SPs). Else apply sql/."""
    import os

    cur = cn.cursor()
    applied: list[str] = []
    try:
        wipe = (os.environ.get("MILL_RECORDS_WIPE") or "").strip() == "1"
        if _table_exists(cur, "activity") and not wipe:
            cur.close()
            # #818: read before any step. A book whose routines are not this
            # pack's (another pack, or a run killed mid-reload) gets the full reload.
            current = bool(sql_state(cn).get("ok"))
            # 0.7.0 roster first: later steps name roster_id and the roster type.
            applied.extend(apply_roster_070(cn))
            # Column before the procedure refresh, so mill_label_select can read l.ord.
            applied.extend(_ensure_label_ord(cn))
            # card 1153: label.updated before the refresh too (mill_label_put sets it on a re-rank).
            applied.extend(_ensure_label_updated(cn))
            # Column before the procedure refresh: mill_join_wake_* name it (#618).
            applied.extend(_ensure_join_endpoint_key(cn))
            applied.extend(_ensure_join_wake_on(cn))
            # #818 D1: before the routine reload (mill_mail_to_copied, mill_doing_now read it).
            applied.extend(_ensure_mail_to_asked(cn))
            # card 1224: the room turn columns (additive).
            applied.extend(_ensure_mail_to_turn(cn))
            # #818 D2: before the routine reload (mill_todo_update, mill_doing_now read it).
            applied.extend(_ensure_todo_claimed_at(cn))
            # #867: before the routine reload (mill_todo_select, cmd_pass read them).
            applied.extend(_ensure_todo_done_when(cn))
            # #818 after the join column steps (the seat copy reads them).
            did_818 = apply_doing_818(cn)
            applied.extend(did_818)
            applied.extend(_ensure_seat_wake_on_default(cn, moved_818=bool(did_818)))
            # #822 columns before the routine reload (mill_doing_put names waiting_why).
            applied.extend(_ensure_doing_waiting(cn))
            if did_818 or not current:
                # The five files that CALL mill_transition_put wait until
                # _ensure_sp_after_edges, after the edge add and prune.
                applied.extend(reload_routines(cn, skip_files=_SP_AFTER_EDGES))
            applied.extend(_ensure_score_series(cn))
            applied.extend(_ensure_payload_fk_drop(cn))
            applied.extend(_ensure_watcher_hint(cn))
            applied.extend(_ensure_fn_refresh(cn))
            applied.extend(_ensure_sp_full(cn))
            # card 1276: the column before mill_mail_insert names it.
            applied.extend(_ensure_mail_read_stamp(cn))
            applied.extend(_ensure_mail_sp(cn))
            applied.extend(_ensure_push_expired(cn))
            applied.extend(_ensure_activity_soft_delete(cn))
            applied.extend(_ensure_name_trashed(cn))
            applied.extend(_ensure_act_rename(cn))
            applied.extend(_ensure_fk_rules(cn))
            applied.extend(_ensure_join_token_hash(cn))
            applied.extend(_ensure_tree_read(cn))
            applied.extend(_ensure_mail_to_unread(cn))
            applied.extend(_ensure_activity_roster(cn))
            # After the routine reload: retire goes through mill_score_delete.
            applied.extend(_ensure_score_one_name(cn))
            # 0.8.0 schema last: every step above leaves a main-shape (0.7.18) book.
            applied.extend(apply_080(cn))
            # card 1022: wake + transition + System desk 0 (after 0.8.0 shape).
            did_1022 = apply_transition_1022(cn)
            applied.extend(did_1022)
            applied.extend(apply_task_970(cn))
            # card 1133: after 970 so replace follows task in both act enums, as in tables.sql.
            applied.extend(apply_history_1133(cn))
            # card 1098: transition.n (after 1022 table exists)
            applied.extend(_ensure_transition_n(cn))
            applied.extend(_ensure_wake_retry_edge(cn))
            applied.extend(_ensure_wake_lease_edges(cn))
            applied.extend(_ensure_wake_rollup_edges(cn))
            applied.extend(_ensure_wake_retry_taken_edge(cn))
            applied.extend(_ensure_tw_call_edges(cn))
            applied.extend(_ensure_mail_body_replace_edge(cn))
            applied.extend(_drop_unwritten_edges_1454(cn))
            applied.extend(_ensure_connect_take_edges_1453(cn))
            # card 1099: new CALL mill_transition_put bodies only after the edges above.
            applied.extend(_ensure_sp_after_edges(cn))
            # card 1113: wake.id is AUTO_INCREMENT, payload first (after the 1022 wake table).
            applied.extend(_ensure_wake_auto_id(cn))
            # card 1171: after the 1022 wake table exists.
            applied.extend(_ensure_wake_cause_id_idx(cn))
            if did_1022:
                applied.extend(reload_routines(cn))
            applied.extend(apply_1163(cn))
            # card 1234: after 1163, so an upgraded book ends with the same name keys as tables.sql.
            applied.extend(_ensure_name_type_idx(cn))
            applied.extend(apply_1200(cn))
            # card 1207: after the routine reload (mill_doing_anchor, MILL_FX_META) and the 1022 edges.
            applied.extend(apply_1207(cn))
            applied.extend(apply_1212(cn))
            applied.extend(apply_1214(cn))
            return {"version": 1, "applied": applied, "book": "activity"}
        rec = apply_records(cn, wipe=wipe)
        applied.extend(rec.get("applied") or [])
        cn.commit()
        return {"version": 1, "applied": applied, "book": "activity"}
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
