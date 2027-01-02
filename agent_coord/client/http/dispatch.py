# -*- coding: utf-8 -*-
"""CLI args to HTTP RPC dispatch and hold/drop refusal exit codes."""
from __future__ import annotations

import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from agent_coord.config import mill_home, settings
from agent_coord.helpers.errors import CoordError
from agent_coord.helpers.ident import slug
from agent_coord.client.tokens import (
    read_session_token,
    resolve_desk_owner,
    write_active_desk,
    write_session_token,
)

import agent_coord.client.http as _http


def _refused_hold(args: Any, row: dict[str, Any]) -> bool:
    """A hold that did not take exits 1. The JSON stays on stdout, like drop (#193).

    A peek is a read. Free or held, it exits 0 (#223).
    """
    from agent_coord.client.outbound import canonical_command

    if canonical_command(str(getattr(args, "cmd", "") or "")) != "hold":
        return False
    if bool(getattr(args, "peek", False)):
        return False
    res = row.get("result") if "result" in row else row
    if isinstance(res, dict) and res.get("peek") is True:
        return False
    return isinstance(res, dict) and res.get("held") is False

def _hold_refusal(row: dict[str, Any]) -> dict[str, Any]:
    res = row.get("result") if isinstance(row.get("result"), dict) else row
    owner = str((res or {}).get("holder") or (res or {}).get("owner") or "someone")
    out = dict(row)
    result = dict(res or {})
    result["held"] = False
    result.setdefault("refused", "held")
    result.setdefault("reason", f"held by {owner}, not you")
    out["result"] = result
    return out

def _refused_drop(args: Any, row: dict[str, Any]) -> bool:
    """A drop that released nothing exits 1. Top-level ok is false (#227)."""
    from agent_coord.client.outbound import canonical_command

    if canonical_command(str(getattr(args, "cmd", "") or "")) != "drop":
        return False
    res = row.get("result") if "result" in row else row
    return isinstance(res, dict) and res.get("released") is False

def mill_http_from_args(args: Any) -> int:
    from agent_coord.client.outbound import body_from_args

    find = _http.todo_find_text(args)
    from agent_coord.client import todo_rows

    # #295: the board lists short rows, paged; --full keeps today's reply.
    short_rows = todo_rows.applies(args, find)
    page_block: dict | None = None
    from agent_coord.client import mail_rows

    # #295 follow-ups: inbox and mail-thread --room.
    inbox_short = mail_rows.inbox_applies(args)
    room_short = mail_rows.room_applies(args)
    from agent_coord.client import rooms_rows

    rooms_short = rooms_rows.applies(args)
    rooms_digest = rooms_rows.digest_applies(args)
    mail_block: dict | None = None
    rooms_block: dict | None = None
    # Lock: never let argv --owner rewrite session active / Bearer.
    body = body_from_args(args)
    if room_short:
        # Card 999: the office cuts the page, so one reply is never the whole room.
        body["room_page"] = max(1, int(getattr(args, "page", 0) or 0))
    from agent_coord.client import body_read

    body_read.prepare_replace(body)
    if (
        str(body.get("verb") or "") in ("send", "reply")
        and bool(getattr(args, "handoff", False))
        and isinstance(body.get("body"), str)
    ):
        from agent_coord.client.handoff import validate_handoff
        from agent_coord.helpers.errors import CoordError

        handoff_errs = validate_handoff(body["body"])
        if handoff_errs:
            raise CoordError("handoff contract invalid: " + "; ".join(handoff_errs))
    mine = todo_rows.mine_applies(args)
    row = _http._todo_call(args, body)
    from agent_coord.helpers.activity_label import absorb_rows, emit_warnings

    row = absorb_rows(row)
    # A failure keeps stderr to one ASCII line. label_warnings ride the stdout object.
    if not (isinstance(row, dict) and (row.get("ok") is False or row.get("error"))):
        emit_warnings(row)
        if (
            str(body.get("verb") or "") in ("send", "reply")
            and not bool(getattr(args, "allow_long", False))
            and isinstance(body.get("body"), str)
        ):
            from agent_coord.client.mail_budget import assess_mail_body, emit_budget_hint

            emit_budget_hint(assess_mail_body(body["body"]))
    body_read.remember(str(body.get("sender_desk") or body.get("owner") or ""), args, row)
    if mine and isinstance(row, dict) and row.get("ok") is True:
        # #373: only the sitting desk's cards, before --find and paging cut the list.
        from agent_coord.client import focus as _focus

        desk = todo_rows.sitting_desk(body)
        rank: list = []
        if _focus.wears(row.get("result") or [], desk):
            # #374: one label read for the rank, only when a listed card wears the desk's label.
            # a borrowed seat (--desk, no sit) borrows again for the label read (card 1130).
            lend = {"sender_desk": body["sender_desk"]} if body.get("sender_desk") else {}
            rank = _focus.label_rank(lambda b: _http.mill_http_call(dict(b, owner=desk, **lend)), desk)
        row = todo_rows.keep_mine(
            row,
            desk,
            rank,
            str(getattr(args, "status", "") or "").strip(),
            have_done=bool(getattr(args, "done", False)),
            have_all=bool(getattr(args, "all", False)),
        )
    if find:
        row = _http._todo_find(
            row,
            find,
            have_done=bool(getattr(args, "done", False)),
            have_all=bool(getattr(args, "all", False)),
        )
    if short_rows and isinstance(row, dict) and row.get("ok") is True and isinstance(row.get("result"), list):
        part, page_block = todo_rows.cut(row["result"], int(getattr(args, "page", 0) or 0))
        row = dict(row, result=part)
    row = _http._said_command(row, str(getattr(args, "said_command", "") or ""))
    if bool(getattr(args, "raw", False)):
        row = _http._unwrap_cli_raw(row)
    elif (
        str(getattr(args, "cmd", "") or "") == "inbox"
        and isinstance(row, dict)
        and row.get("ok") is True
    ):
        page = _http.inbox_room_pointers(row.get("result"))
        desk = str((body or {}).get("owner") or "").strip()
        # Empty desk: page only, no disk. A named desk keeps rooms after unread is gone (#147).
        if _http.inbox_rooms_file(desk) is None:
            rooms = page
        else:
            rooms = _http.merge_inbox_rooms(_http.load_inbox_rooms(desk), page)
            _http.save_inbox_rooms(desk, rooms)
        if rooms:
            row = dict(row)
            # Card 1612: the stash keeps every room; the default reply prints one summary line.
            # --full keeps the whole reply as before (#295 golden), rooms list included.
            if bool(getattr(args, "rooms", False)) or bool(getattr(args, "full", False)):
                row["rooms"] = rooms
            else:
                row["rooms"] = _http.inbox_rooms_summary(rooms, page)
        if inbox_short and isinstance(row.get("result"), list):
            # Room pointers above cover every fetched letter; the page is cut after.
            part, mail_block = mail_rows.cut(row["result"], int(getattr(args, "page", 0) or 0))
            row = dict(row, result=part)
    if (
        room_short
        and isinstance(row, dict)
        and row.get("ok") is True
        and isinstance(row.get("result"), dict)
        and isinstance(row["result"].get("chain"), list)
    ):
        cut_by_office = mail_rows.server_page(row["result"])
        if cut_by_office is not None:
            # Card 999: the office sent one page already; an older office sent the room.
            part = row["result"]["chain"]
            mail_block = mail_rows.room_page_block(cut_by_office)
            shaped = {k: v for k, v in row["result"].items() if k != "room_page"}
            row = dict(row, result=mail_rows.short_room(dict(shaped, chain=part)))
        else:
            part, mail_block = mail_rows.cut_newest(
                row["result"]["chain"], int(getattr(args, "page", 0) or 0)
            )
            row = dict(row, result=mail_rows.short_room(dict(row["result"], chain=part)))
        row["page"] = mail_block
        mail_block = None
    if (
        rooms_digest
        and isinstance(row, dict)
        and row.get("ok") is True
        and isinstance(row.get("result"), dict)
        and isinstance(row["result"].get("rooms"), list)
    ):
        shaped = dict(
            row["result"],
            rooms=rooms_rows.digest_short(row["result"]["rooms"]),
            digest=True,
        )
        row = dict(row, result=shaped)
    if (
        rooms_short
        and isinstance(row, dict)
        and row.get("ok") is True
        and isinstance(row.get("result"), dict)
        and isinstance(row["result"].get("rooms"), list)
    ):
        part, rooms_block = rooms_rows.cut(
            row["result"]["rooms"], int(getattr(args, "page", 0) or 0)
        )
        shaped = dict(row["result"], rooms=rooms_rows.short(part))
        row = dict(row, result=shaped, page=rooms_block)
        rooms_block = None
    from agent_coord.client import member_rows

    from agent_coord.cli.format_md import (
        explicit_json_requested,
        render_markdown,
        resolve_output_format,
    )

    out_fmt = resolve_output_format(args)
    if (
        member_rows.applies(args)
        and not explicit_json_requested(args)
        and isinstance(row, dict)
        and row.get("ok") is True
        and isinstance(row.get("result"), list)
    ):
        if out_fmt == "md":
            print(render_markdown("member", row, args=args), flush=True)
        else:
            print(member_rows.render(row["result"]), end="", flush=True)
        return 0
    if (
        str(getattr(args, "cmd", "") or "") == "trail"
        and not explicit_json_requested(args)
        and not bool(getattr(args, "raw", False))
        and isinstance(row, dict)
        and row.get("ok") is True
        and isinstance(row.get("result"), dict)
    ):
        from agent_coord.helpers.trail_text import render

        from agent_coord.client.older import attach_older_once

        noted = attach_older_once(row)
        if noted.get("older"):
            print(noted["older"], file=sys.stderr, flush=True)
        print(render(row["result"]), flush=True)
        return 0
    cmd_now = str(getattr(args, "cmd", "") or "")
    if (
        cmd_now in ("todo", "inbox", "hold", "rooms")
        and not bool(getattr(args, "raw", False))
        and isinstance(row, dict)
        and row.get("ok") is True
        and "result" in row
        and not (cmd_now == "hold" and str(getattr(args, "resource", "") or ""))
        and not (cmd_now == "todo" and str(getattr(args, "need", "") or ""))
        # --find keeps its ranked flat list unless a --group-by was asked (ux12).
        and not (find and not str(getattr(args, "group_by", "") or ""))
        # --mine keeps focus rank order unless a --group-by was asked (#374).
        and not (mine and not str(getattr(args, "group_by", "") or ""))
    ):
        from agent_coord.client.grouping import apply as _group

        res, note = _group(cmd_now, row["result"], str(getattr(args, "group_by", "") or ""))
        row = dict(row)
        row["result"] = res
        if note:
            row["note"] = note
    if page_block is not None:
        row = dict(row, result=todo_rows.short(row["result"], str(page_block.get("roster") or "")))
        row["page"] = page_block
    if mail_block is not None:
        row = dict(row, result=mail_rows.short_inbox(row["result"]))
        row["page"] = mail_block
    if isinstance(row, dict):
        from agent_coord.client.older import attach_older_once

        row = attach_older_once(row)
    if cmd_now == "claim":
        # Card 1446: a claim with planned files shows the rco overlap hint; it never blocks.
        from agent_coord.client import rco_hint

        row = rco_hint.attach(row, args, _http.mill_http_call, body)
    refused_hold = isinstance(row, dict) and _http._refused_hold(args, row)
    if refused_hold:
        row = _http._hold_refusal(row)
        # Envelope ok matches result.ok. The holder name stays on stdout (#207, #193).
        row["ok"] = False
    release_key = getattr(args, "_release_key", None)
    res_now = row.get("result") if isinstance(row, dict) else None
    if release_key and isinstance(res_now, dict) and res_now.get("held") is True:
        # Printed once to the caller; never stored or logged.
        row = dict(row, result=dict(res_now, release_key=release_key))
    refused_drop = isinstance(row, dict) and _http._refused_drop(args, row)
    if refused_drop:
        row = dict(row)
        row["ok"] = False
    if isinstance(row, dict):
        public = {k: v for k, v in row.items() if k != "token"}
        if "bytes" in public:
            # #329: --find, grouping and room pointers reshape the reply here, so
            # bytes is the size of the line printed. When the wall sent more
            # (--find filters on the desk), wire_bytes keeps what the read cost.
            from agent_coord.server.mill_json import with_bytes

            wire = public.pop("bytes")
            printed, n = with_bytes(public)
            if isinstance(wire, int) and wire != n:
                printed, n = with_bytes(dict(public, wire_bytes=wire))
            public = printed
        # A failure is one stdout object and one stderr line (card 1238).
        # A refused hold or drop stays on stdout with ok false and exit 1 (#193, #227).
        failed = (
            (row.get("ok") is False or bool(row.get("error")))
            and not refused_hold
            and not refused_drop
        )
        if failed:
            from agent_coord.client.fail_out import emit_failure

            emit_failure(args=args, text=str(row.get("error") or ""), envelope=public)
            return 1
        if out_fmt == "md":
            print(render_markdown(cmd_now, public, args=args), flush=True)
        else:
            print(json.dumps(public, default=str), flush=True)
        if refused_hold or _http._refused_drop(args, row):
            return 1
        return 0
    if out_fmt == "md":
        print(render_markdown(cmd_now, row, args=args), flush=True)
    else:
        print(json.dumps(row, default=str), flush=True)
    return 0
