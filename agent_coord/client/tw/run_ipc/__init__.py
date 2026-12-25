# -*- coding: utf-8 -*-
"""Per-run endpoint for mill calls from a tw run's descendants (card 1223).

The sitting connect keeps the bearer. This process checks the caller and
forwards an allowlisted command over the connect it already has. The desk
pipe is a different socket and is not a mill front door.
"""

from __future__ import annotations

from .limits import (
    LINE_MAX,
    REPLY_MAX,
    INFLIGHT,
    LISTEN,
    UNIX_PATH_MAX,
    ALLOW,
    ERR_REFUSED,
    not_allowed,
    ERR_CAP,
    ERR_LONG,
    ERR_REPLY_LONG,
    ERR_PEER,
    ERR_ENDED,
    ERR_SERVER,
    ERR_BAD,
    _DROP,
    _StartFn,
    _home,
    _own,
)
from .process_tree import (
    process_start,
    _win_start,
    _linux_start,
    _darwin_start,
    process_table,
    _linux_table,
    _ps_table,
    is_descendant,
    _read_pointer,
    lookup_parent,
)
from .frames import (
    _clean,
    _args,
    call_frame,
    _read_line,
    _write_line,
    _server_ok,
    _socket_address,
)
from .parent_call import (
    _open_pipe,
    _open_unix,
    call_parent,
    try_forward,
    _paired_session_status,
    report_status,
)
from .relay import (
    RelaySession,
    relay_call,
    open_child,
)
from .run_gate import (
    RunGate,
)

__all__ = [
    "LINE_MAX",
    "REPLY_MAX",
    "INFLIGHT",
    "LISTEN",
    "UNIX_PATH_MAX",
    "ALLOW",
    "ERR_REFUSED",
    "not_allowed",
    "ERR_CAP",
    "ERR_LONG",
    "ERR_REPLY_LONG",
    "ERR_PEER",
    "ERR_ENDED",
    "ERR_SERVER",
    "ERR_BAD",
    "_DROP",
    "_StartFn",
    "_home",
    "_own",
    "process_start",
    "_win_start",
    "_linux_start",
    "_darwin_start",
    "process_table",
    "_linux_table",
    "_ps_table",
    "is_descendant",
    "_read_pointer",
    "lookup_parent",
    "_clean",
    "_args",
    "call_frame",
    "_read_line",
    "_write_line",
    "_server_ok",
    "_socket_address",
    "_open_pipe",
    "_open_unix",
    "call_parent",
    "try_forward",
    "_paired_session_status",
    "report_status",
    "RelaySession",
    "relay_call",
    "open_child",
    "RunGate",
]
