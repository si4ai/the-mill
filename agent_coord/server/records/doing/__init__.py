"""Doing (card 1207, the owner 2026-11-13): a doing row is one tw.exe (TaskWrapper) run, written only by
mill_doing_task through task_event. The row is the start; later states and the end are transition rows. A desk's
current doings are its rows with no terminal transition (finished, failed, stale, cleared); a desk may run many.
There is no --doing, no focus, clear or finish row, and no seat pointer.

Reads: mill connected (now), its history, and the tw cap and sweep helpers.
"""

from __future__ import annotations

from ..db import call, rows_done

from .sweeps import (
    TASK_CAP,
    _TASK_TERMINAL,
    live_tasks,
    STALE_AFTER_S,
    CAP_HINT_N,
    _SEAT_OFFLINE_S,
    _TASK_LIVE,
    _live_task_ages,
    sweep_stale_tasks,
    _lock_seat,
    sweep_offline_desks,
    RECONCILE_MAX,
    reconcile_tasks,
    _age,
    cap_msg,
    cap_hint,
)
from .queries import (
    now,
    history,
    OFFLINE_TASKS_SQL,
    offline_tasks,
    DOINGS_CAP,
    _utc_iso,
    live_doings,
)
from .events import (
    task_event,
)
from .calls import (
    CALL_WATCH_MAX,
    RUN_CALLS_SHOWN,
    _LIVE,
    call_watch_id,
    parent_watch_id,
    open_call,
    note_call,
    _meta_obj,
    _watch_from_join,
    _START_KEYS,
    _attach_start,
    _stored_parent,
)
from .rollups import (
    _json_int,
    _int_or_none,
    run_fields,
    history_fields,
    SCORE_VALUE_MAX,
    command_rollup,
    command_score_value,
    _run_from_hops,
    _descendant_keys,
    run_tree,
    RUN_ROLLUP_KEYS,
    run_rollup,
    token_rollup,
    TOKEN_DAYS,
)
from . import daily_buckets
from .time_scores import write_time_scores


__all__ = [
    "now",
    "history",
    "TASK_CAP",
    "_TASK_TERMINAL",
    "live_tasks",
    "STALE_AFTER_S",
    "CAP_HINT_N",
    "_SEAT_OFFLINE_S",
    "_TASK_LIVE",
    "_live_task_ages",
    "sweep_stale_tasks",
    "_lock_seat",
    "sweep_offline_desks",
    "RECONCILE_MAX",
    "reconcile_tasks",
    "_age",
    "cap_msg",
    "cap_hint",
    "OFFLINE_TASKS_SQL",
    "offline_tasks",
    "DOINGS_CAP",
    "_utc_iso",
    "live_doings",
    "task_event",
    "CALL_WATCH_MAX",
    "RUN_CALLS_SHOWN",
    "_LIVE",
    "call_watch_id",
    "parent_watch_id",
    "open_call",
    "note_call",
    "_meta_obj",
    "_watch_from_join",
    "_START_KEYS",
    "_attach_start",
    "_stored_parent",
    "_json_int",
    "_int_or_none",
    "run_fields",
    "history_fields",
    "SCORE_VALUE_MAX",
    "command_rollup",
    "command_score_value",
    "_run_from_hops",
    "_descendant_keys",
    "run_tree",
    "RUN_ROLLUP_KEYS",
    "run_rollup",
]
