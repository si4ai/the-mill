"""Sitting connect's local task-wrapper link. Protocol is shared. The transport is not."""

from __future__ import annotations

from agent_coord.client.route_chain import add_route

from .pointer import (
    _DESK,
    _desk,
    pointer_path,
    _pid_path,
    _read_pid_file,
    _write_pid_beside,
    _json_pid,
    _recorded_connect_pid,
    _expected_connect_pid,
)
from .frames import (
    _close_conn,
    _server_pid,
    _open_transport,
    _argv_text,
    _byte_count,
    _numeric,
    _watch_id,
    _read_some,
    _read_line,
    _discard_rest,
    _Peer,
)
from .session import (
    Session,
)
from .serving import (
    _session_link,
    open_session,
    _SERVING,
    serve,
    wait_open,
)
from .link_lifecycle import (
    _STOP_REASONS,
)
from .link_class import (
    ERRORS_WAIT_S,
    SEND_RETRY_FIRST_S,
    SEND_RETRY_MAX_S,
    Link,
)

__all__ = [
    "_DESK",
    "_STOP_REASONS",
    "_desk",
    "pointer_path",
    "_pid_path",
    "_read_pid_file",
    "_write_pid_beside",
    "_json_pid",
    "_recorded_connect_pid",
    "_expected_connect_pid",
    "_close_conn",
    "_server_pid",
    "_open_transport",
    "_argv_text",
    "_byte_count",
    "_numeric",
    "_watch_id",
    "_read_some",
    "_read_line",
    "_discard_rest",
    "_Peer",
    "Session",
    "ERRORS_WAIT_S",
    "SEND_RETRY_FIRST_S",
    "SEND_RETRY_MAX_S",
    "Link",
    "_session_link",
    "open_session",
    "_SERVING",
    "serve",
    "wait_open",
    "add_route",
]
