"""GET /api/floor - CALL mill_* only. DATETIME(6) on the wire.

The former records/floor.py, split into this package with no behavior change:

- part_fingerprints.py: Part fingerprints for the floor: parse ?fp=, mill_floor_fp per part, and name state.
- list_paging.py: Lean list paging: ?limit= and ?cursor= for floor lists, /api/activity rows, and lean list text.
- tree_paging.py: Progressive tree paging: ?depth=, ?parent_id= and ?window= for tree-mail and tree-todo.
- tree_glance.py: Floor glance pieces: glance trees and node labels, watchers, the glance summary, the timeline, the name catalog.
- project_floor.py: GET /api/floor for one or more projects.
- scope_floor.py: Floor for a role or a station scope, and the per-roster reads behind it.
- part_builders.py: Builders for each floor part: mailbox, todos, typed trees, names, events, holds, scores, agents, rooms.
- v1_mail_todo_parts.py: /api/v1 isolates for rooms, mailbox, mail trees, todo trees and todos.
- v1_office_parts.py: /api/v1 isolates for agents, scores, Score tab activity and runs, holds, labels, watchers, events and names.
- v1_map_timeline_detail.py: Joined /api/v1 map and timeline, one letter or card detail, and the office glance.

Every former top-level name is re-exported here. Moved code reads those names
through this module's namespace on each call, so imports and monkeypatches on
agent_coord.server.records.floor keep working.
"""
from __future__ import annotations
from datetime import datetime, timedelta
from typing import Any
from agent_coord.const import (
    CONST_HOLD,
    CONST_DOING,
    CONST_MAIL,
    CONST_OFFICE,
    CONST_SCORE,
    CONST_TODO,
    CONST_TREE,
)
from .. import join as rec_join
from .. import mail as rec_mail
from .. import name as rec_name
from .. import activity as rec_activity
from .. import score as rec_score
from .. import hold as rec_hold
from .. import todo as rec_todo
from .. import tree as rec_tree
from .. import watcher as rec_watcher
from agent_coord.helpers.names import MillName
from agent_coord.helpers.ident import iso6
from ..wall_scope import ALL as SCOPE_ALL, WallScope

import sys as _sys
from importlib import import_module as _import_module
from importlib.util import module_from_spec as _module_from_spec, spec_from_file_location as _spec_from_file_location
from pathlib import Path as _Path


def _load_part(part: str):
    """Import one module of this package for this floor module.

    The package itself imports agent_coord.server.records.floor.<part>. A copy
    of this file loaded under another module name (from __file__) gets its own
    copy of each part, whose names resolve to that copy.
    """
    if __name__ == "agent_coord.server.records.floor":
        return _import_module("agent_coord.server.records.floor." + part)
    name = __name__ + ".__part_" + part
    spec = _spec_from_file_location(name, _Path(__file__).with_name(part + ".py"))
    mod = _module_from_spec(spec)
    _sys.modules[name] = mod
    spec.loader.exec_module(mod)
    mod._OWNER_DICT = globals()
    return mod

_part = _load_part("part_fingerprints")
_FP_PARTS = _part._FP_PARTS
parse_floor_fps = _part.parse_floor_fps
_part_fp = _part._part_fp
_projects_part_fp = _part._projects_part_fp
_name_state = _part._name_state
del _part

_part = _load_part("list_paging")
LIST_TEXT_MAX = _part.LIST_TEXT_MAX
LIST_PAGE_DEFAULT = _part.LIST_PAGE_DEFAULT
LIST_PAGE_MAX = _part.LIST_PAGE_MAX
parse_list_page = _part.parse_list_page
page_by_cursor = _part.page_by_cursor
_FLOOR_PAGE_ORDER = _part._FLOOR_PAGE_ORDER
_floor_primary_page_part = _part._floor_primary_page_part
_events_cursor_key = _part._events_cursor_key
_names_cursor_key = _part._names_cursor_key
_activity_row_id = _part._activity_row_id
apply_floor_list_page = _part.apply_floor_list_page
lean_text = _part.lean_text
page_activity_rows = _part.page_activity_rows
del _part

_part = _load_part("tree_paging")
TREE_DEPTH_DEFAULT = _part.TREE_DEPTH_DEFAULT
parse_tree_depth = _part.parse_tree_depth
parse_tree_parent_id = _part.parse_tree_parent_id
TREE_WINDOW_DURATIONS = _part.TREE_WINDOW_DURATIONS
parse_tree_window = _part.parse_tree_window
filter_trees_by_window = _part.filter_trees_by_window
filter_trees_by_desks = _part.filter_trees_by_desks
_parse_parent_type_id = _part._parse_parent_type_id
_tree_stream_cursor_key = _part._tree_stream_cursor_key
_ensure_node_has_children = _part._ensure_node_has_children
_flatten_trees_stream = _part._flatten_trees_stream
_repack_trees_page = _part._repack_trees_page
page_trees_progressive = _part.page_trees_progressive
del _part

_part = _load_part("tree_glance")
_nm = _part._nm
_gid = _part._gid
window_bucket = _part.window_bucket
_name_catalog = _part._name_catalog
_clip = _part._clip
_meta_for = _part._meta_for
_filter_tree_nodes = _part._filter_tree_nodes
_tree_face = _part._tree_face
_floor_trees = _part._floor_trees
build_watchers = _part.build_watchers
_keep = _part._keep
_glance = _part._glance
_timeline = _part._timeline
del _part

_part = _load_part("project_floor")
floor = _part.floor
del _part

_part = _load_part("scope_floor")
floor_scope = _part.floor_scope
v1_by_scope = _part.v1_by_scope
_by_aff = _part._by_aff
_aff_names = _part._aff_names
_mail_by_aff = _part._mail_by_aff
_todo_by_aff = _part._todo_by_aff
_score_by_aff = _part._score_by_aff
_v1_project_scope = _part._v1_project_scope
_v1_envelope = _part._v1_envelope
_v1_aff_ids = _part._v1_aff_ids
del _part

_part = _load_part("part_builders")
build_mailbox = _part.build_mailbox
_desk_unread = _part._desk_unread
build_todos = _part.build_todos
build_trees_typed = _part.build_trees_typed
build_names = _part.build_names
SCOPE_EVENTS_LIMIT = _part.SCOPE_EVENTS_LIMIT
stamp_event_state = _part.stamp_event_state
build_events = _part.build_events
build_holds = _part.build_holds
build_scores = _part.build_scores
build_agents = _part.build_agents
build_rooms = _part.build_rooms
del _part

_part = _load_part("v1_mail_todo_parts")
v1_rooms = _part.v1_rooms
v1_mailbox = _part.v1_mailbox
v1_tree_mail = _part.v1_tree_mail
v1_tree_todo = _part.v1_tree_todo
v1_todos = _part.v1_todos
del _part

_part = _load_part("v1_office_parts")
v1_agents = _part.v1_agents
v1_scores = _part.v1_scores
_roster_list = _part._roster_list
v1_activity_buckets = _part.v1_activity_buckets
v1_score_runs = _part.v1_score_runs
v1_holds = _part.v1_holds
v1_labels = _part.v1_labels
narrow_label_rows = _part.narrow_label_rows
v1_watchers = _part.v1_watchers
v1_events = _part.v1_events
v1_names = _part.v1_names
del _part

_part = _load_part("v1_map_timeline_detail")
v1_map = _part.v1_map
v1_timeline = _part.v1_timeline
v1_mail = _part.v1_mail
v1_todo = _part.v1_todo
office_glance = _part.office_glance
del _part
