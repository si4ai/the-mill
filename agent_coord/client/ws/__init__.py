# -*- coding: utf-8 -*-
"""mill connect backchannel: sit on mill-wall /ws/{desk}. Recv enqueues; drain prints.

Desk-acting commands use JSON RPC on that same sitting socket via a localhost bridge.
The bridge records the parent pid of the mill connect process. A command may use
only the bridge whose parent pid equals its own parent pid. On Windows the
parent pid skips console-script launchers (mill.exe), so `mill` and
`python -m agent_coord` agree on the shell. mill_ws_call never
opens a second /ws and never reads the host active file to choose a desk.
"""
from __future__ import annotations

import asyncio
import json
import os
import socket
import sys
import threading
import time
import uuid
from collections.abc import Collection
from pathlib import Path
from typing import Any

from agent_coord.client.fsreplace import replace_file
from agent_coord.helpers.ident import desk as slug_desk
from agent_coord.server.hint_buf import HintBuf, drain_loop, drop_notice, finish_sit_exit
from agent_coord.server.push import dest_log, perf_log

import sys as _sys
from importlib import import_module as _import_module
from importlib.util import module_from_spec as _module_from_spec, spec_from_file_location as _spec_from_file_location
from pathlib import Path as _Path


def _load_part(part: str):
    """Import one module of this package for this ws module.

    The package itself imports agent_coord.client.ws.<part>. A copy of this
    file loaded under another module name (from __file__) gets its own copy of
    each part, whose names resolve to that copy, so each loaded copy keeps its
    own ready and sync gate state.
    """
    if __name__ == "agent_coord.client.ws":
        return _import_module("agent_coord.client.ws." + part)
    name = __name__ + ".__part_" + part
    spec = _spec_from_file_location(name, _Path(__file__).with_name(part + ".py"))
    mod = _module_from_spec(spec)
    _sys.modules[name] = mod
    spec.loader.exec_module(mod)
    mod._OWNER_DICT = globals()
    return mod

_part = _load_part('bridge_files')
_stored_desk = _part._stored_desk
rpc_bridge_path = _part.rpc_bridge_path
_shell_ppid = _part._shell_ppid
_pid_alive = _part._pid_alive
write_rpc_bridge = _part.write_rpc_bridge
_load_rpc_bridge = _part._load_rpc_bridge
read_rpc_bridge = _part.read_rpc_bridge
_rpc_bridge_files = _part._rpc_bridge_files
own_bridge = _part.own_bridge
bridge_for_parent = _part.bridge_for_parent
_peek_json = _part._peek_json
dead_connect_for_parent = _part.dead_connect_for_parent
clear_rpc_bridge = _part.clear_rpc_bridge
del _part

_part = _load_part('connect_markers')
SITTING_BRIDGE_RETRY_WAIT_S = _part.SITTING_BRIDGE_RETRY_WAIT_S
SITTING_FIRST_WAIT_S = _part.SITTING_FIRST_WAIT_S
CONNECT_START_WAIT_S = _part.CONNECT_START_WAIT_S
CONNECT_START_POLL_S = _part.CONNECT_START_POLL_S
connect_starting_path = _part.connect_starting_path
write_connect_starting = _part.write_connect_starting
clear_connect_starting = _part.clear_connect_starting
_starting_files = _part._starting_files
_load_starting = _part._load_starting
starting_for_parent = _part.starting_for_parent
wait_for_sitting_desk = _part.wait_for_sitting_desk
BUSY_SETTLE_S = _part.BUSY_SETTLE_S
BUSY_NOTE_S = _part.BUSY_NOTE_S
connect_busy_path = _part.connect_busy_path
write_connect_busy = _part.write_connect_busy
busy_for_parent = _part.busy_for_parent
connect_fail_path = _part.connect_fail_path
write_connect_fail = _part.write_connect_fail
fail_for_parent = _part.fail_for_parent
del _part

_part = _load_part('ready_sync')
_READY_DESKS = _part._READY_DESKS
READY_ROSTER = _part.READY_ROSTER
READY_NOTE = _part.READY_NOTE
with_connect_roster = _part.with_connect_roster
note_bridge_ready = _part.note_bridge_ready
foreground_tip = _part.foreground_tip
sync_view = _part.sync_view
_SYNC_LOCK = _part._SYNC_LOCK
_SYNC_GATE = _part._SYNC_GATE
hold_sync_lines = _part.hold_sync_lines
gate_line = _part.gate_line
release_sync_lines = _part.release_sync_lines
drop_sync_lines = _part.drop_sync_lines
del _part

_part = _load_part('close_reconnect')
WS_IN_USE_CLOSE = _part.WS_IN_USE_CLOSE
_TERMINAL_CLOSE = _part._TERMINAL_CLOSE
_RECONNECT_CAP_S = _part._RECONNECT_CAP_S
_RECONNECT_HEALTHY_S = _part._RECONNECT_HEALTHY_S
_STALE_SEAT_S = _part._STALE_SEAT_S
close_code_of = _part.close_code_of
reconnect_delay_s = _part.reconnect_delay_s
reconnect_stopped = _part.reconnect_stopped
ws_host = _part.ws_host
open_retry_notice = _part.open_retry_notice
retry_notice_seconds = _part.retry_notice_seconds
foreground_close_result = _part.foreground_close_result
_CLOSE_EXIT = _part._CLOSE_EXIT
_CLOSE_ERROR = _part._CLOSE_ERROR
close_error = _part.close_error
close_line = _part.close_line
bridge_close_error = _part.bridge_close_error
_sent_code_of = _part._sent_code_of
del _part

_part = _load_part('rpc_frames_retry')
_is_rpc_reply = _part._is_rpc_reply
_is_push_frame = _part._is_push_frame
BRIDGE_INFLIGHT = _part.BRIDGE_INFLIGHT
BRIDGE_LISTEN = _part.BRIDGE_LISTEN
BRIDGE_BUSY = _part.BRIDGE_BUSY
_json_line = _part._json_line
bad_frame_notice = _part.bad_frame_notice
fail_lone_rpc = _part.fail_lone_rpc
rpc_timeout_error = _part.rpc_timeout_error
stash_rpc_reply = _part.stash_rpc_reply
pop_rpc_reply = _part.pop_rpc_reply
_retry_key = _part._retry_key
_retry_path = _part._retry_path
load_retry_id = _part.load_retry_id
save_retry_id = _part.save_retry_id
IDEMPOTENT_COMMANDS = _part.IDEMPOTENT_COMMANDS
RETRY_WINDOW_S = _part.RETRY_WINDOW_S
retry_was_done = _part.retry_was_done
clear_retry_id = _part.clear_retry_id
del _part

_part = _load_part('sit_session')
_bc_log = _part._bc_log
_notify_drop = _part._notify_drop
_sit_session = _part._sit_session
del _part

_part = _load_part('connect_loop')
refuse_url = _part.refuse_url
mill_ws_url = _part.mill_ws_url
run_ws_loop = _part.run_ws_loop
start_ws_thread = _part.start_ws_thread
del _part

_part = _load_part('wait_one_hint')
_undelivered = _part._undelivered
_push_queued = _part._push_queued
wait_one_hint = _part.wait_one_hint
del _part

_part = _load_part('bridge_call')
ENVELOPE_KEYS = _part.ENVELOPE_KEYS
own_bridge_call = _part.own_bridge_call
mill_ws_call = _part.mill_ws_call
del _part
