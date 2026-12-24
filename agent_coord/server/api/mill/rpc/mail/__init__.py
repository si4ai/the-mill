# -*- coding: utf-8 -*-
"""mail commands: inbox, send, reply, mail-thread, mark, rooms, delete, restore,
purge and replace-body, with the presence and redaction helpers they share.
"""

from __future__ import annotations

from .inbox import (
    _h_inbox,
)
from .presence import (
    _offline_warning,
    _webhook_wake_line,
    _webhook_fail_line,
    _presence_lines,
    _offline_dests,
)
from .send import (
    _h_send,
    _turn_plan,
    _turn_apply,
    _copy_desks,
    _room_exists_text,
    _send_room_free,
)
from .reply import (
    _mail_reader,
    _ends_read,
    _read_redact,
    _h_reply,
)
from .thread import (
    _mail_thread_resolve,
    MAIL_THREAD_SCOPES,
    MAIL_THREAD_SUMMARY_LATEST,
    MAIL_THREAD_REPLY_BYTES,
    MAIL_THREAD_PAGE,
    MAIL_ROOM_NAME_MAX,
    _branch_since,
    _omit_own_sent,
    _mail_thread_scope,
    _mail_thread_pick,
    _mark_shown,
    _mail_thread_room_page,
    _mail_thread_cut_page,
    _mail_thread_size_guard,
    _h_mail_thread,
)
from .state import (
    _mark_ids,
    _h_mark,
    _h_delete,
    _h_restore,
    _h_purge,
    _h_rooms,
)
from .body_edit import (
    _body_duplicate,
    _body_editor,
    _todo_roster_name,
    _h_replace_body,
)

__all__ = [
    "_h_inbox",
    "_offline_warning",
    "_webhook_wake_line",
    "_webhook_fail_line",
    "_presence_lines",
    "_offline_dests",
    "_h_send",
    "_turn_plan",
    "_turn_apply",
    "_copy_desks",
    "_room_exists_text",
    "_send_room_free",
    "_mail_reader",
    "_ends_read",
    "_read_redact",
    "_h_reply",
    "_mail_thread_resolve",
    "MAIL_THREAD_SCOPES",
    "MAIL_THREAD_SUMMARY_LATEST",
    "MAIL_THREAD_REPLY_BYTES",
    "MAIL_THREAD_PAGE",
    "MAIL_ROOM_NAME_MAX",
    "_branch_since",
    "_omit_own_sent",
    "_mail_thread_scope",
    "_mail_thread_pick",
    "_mark_shown",
    "_mail_thread_room_page",
    "_mail_thread_cut_page",
    "_mail_thread_size_guard",
    "_h_mail_thread",
    "_mark_ids",
    "_h_mark",
    "_h_delete",
    "_h_restore",
    "_h_purge",
    "_h_rooms",
    "_body_duplicate",
    "_body_editor",
    "_todo_roster_name",
    "_h_replace_body",
]
