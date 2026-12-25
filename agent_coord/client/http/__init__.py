# -*- coding: utf-8 -*-
"""mill CLI over HTTPS. GitLab-style access token: Authorization: Bearer.

mill join mints the token (like creating a GitLab PAT / PyPI token).
Stored in ~/.mill/session/<owner>.token only. Never AGENT_COORD_TOKEN - agents share env.
Never print the token.
"""

from __future__ import annotations

from agent_coord.config import mill_home, settings
from agent_coord.client.tokens import (
    read_session_token,
    resolve_desk_owner,
    write_active_desk,
    write_session_token,
)

from .transport import (
    mill_url,
    mill_ca_file,
    mill_ssl_context,
    REDIRECT_REFUSED,
    _open,
    mill_api_key,
    mill_http_call,
    warn_wall_version,
)
from .invite_ca import (
    invite_on_url,
    seat_on_url,
    desk_on_url,
    parse_mill_ca_pem,
    pem_on_url,
    ca_fingerprint,
    ca_fp_on_url,
    fetch_mill_ca,
    materialize_mill_ca,
)
from .inbox_rooms import (
    _unwrap_cli_raw,
    inbox_room_pointers,
    _room_desk,
    inbox_rooms_file,
    load_inbox_rooms,
    save_inbox_rooms,
    merge_inbox_rooms,
    UNNAMED_ROOM,
    inbox_rooms_summary,
)
from .todo_query import (
    _todo_rosters,
    TODO_ROSTERS_PER_READ,
    _todo_call,
    todo_find_text,
    FIND_SNIPPET,
    _FIND_RANK,
    _find_snippet,
    _find_card,
    _todo_find,
    _said_command,
)
from .dispatch import (
    _refused_hold,
    _hold_refusal,
    _refused_drop,
    mill_http_from_args,
)
from .connect import (
    seat_then_focus,
    check_project_on_socket,
    _link_before_sit,
    link_before_sit,
    _open_tw_link,
    _sit_mill_here,
    mill_here_over_http,
)

__all__ = [
    "mill_url",
    "mill_ca_file",
    "mill_ssl_context",
    "REDIRECT_REFUSED",
    "_open",
    "mill_api_key",
    "mill_http_call",
    "warn_wall_version",
    "invite_on_url",
    "seat_on_url",
    "desk_on_url",
    "parse_mill_ca_pem",
    "pem_on_url",
    "ca_fingerprint",
    "ca_fp_on_url",
    "fetch_mill_ca",
    "materialize_mill_ca",
    "_unwrap_cli_raw",
    "inbox_room_pointers",
    "_room_desk",
    "inbox_rooms_file",
    "load_inbox_rooms",
    "save_inbox_rooms",
    "merge_inbox_rooms",
    "UNNAMED_ROOM",
    "inbox_rooms_summary",
    "_refused_hold",
    "_hold_refusal",
    "_refused_drop",
    "_todo_rosters",
    "TODO_ROSTERS_PER_READ",
    "_todo_call",
    "todo_find_text",
    "FIND_SNIPPET",
    "_FIND_RANK",
    "_find_snippet",
    "_find_card",
    "_todo_find",
    "_said_command",
    "mill_http_from_args",
    "seat_then_focus",
    "check_project_on_socket",
    "_link_before_sit",
    "link_before_sit",
    "_open_tw_link",
    "_sit_mill_here",
    "mill_here_over_http",
]
