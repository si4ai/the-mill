# -*- coding: utf-8 -*-
"""Desk outbound: skill.md commands -> POST /mill/v1/<command>.

mill-wall may still accept /api/mill/<command> as an alias.
"""
from __future__ import annotations

import os
from typing import Any

from agent_coord.helpers.ident import slug

PATH = "/mill/v1"
_ALIAS_PATH = "/api/mill"

# skill.md outbound (canonical)
COMMANDS = frozenset(
    {
        "open",
        "park",
    "unpark",
        "claim",
        "assign",
        "unclaim",
        "pass",
        "todo",
        "send",
        "reply",
        "mail-thread",
        "mark",
        "inbox",
        "rooms",
        "report",
        "hold",
        "drop",
        "attach",
        "move",
        "prune",
        "detach",
        "label-add",
        "member-add",
        "add",
        "remove",
        "score",
        "trail",
        "wake-done",
        "replace-body",
    }
)

ALIASES: dict[str, str] = {}

# mill connect / JOIN (not skill.md chat idioms). project is the connect check (#237).
SIT = frozenset({"join", "session", "project"})
# Test-only RPC (#160). Not in skill.md, no mill subcommand; only
# tools/probe_deleted_rows.py sends it. Own t-<8 hex> fixture rows only.
PROBE = frozenset({"probe-delete"})
# mill-wall also serves these skill.md-adjacent commands
WALL = COMMANDS | SIT | PROBE | frozenset(
    {
        "label-remove",
        "member-remove",
        "rename",
        "retire",
        "label",
        "member",
        "roster",
        "reclaim",
        "delete",
        "restore",
        "purge",
        "reset",
        "invite",
        "invite-seat",
        "trust",
        "glance",
    }
)

_STR = (
    "need",
    "detail",
    "status",
    "desk",
    "dst",
    "src",
    "body",
    "tree",
    "parent_type",
    "type_a",
    "type_b",
    "note",

    "eta",
    "msg",
    "resource",
    "type",
    "label",
    "type_a",
    "type_b",
    "name",
    "kpi",
    "value",
    "target",
    "group",
    "old",
    "new",
    "slug",
    "role",
    "root",
    "confirm",
    "desk",
    "hint",
    "roster",
    "ref",
    "ref_a",
    "ref_b",
    "parent_ref",
    "better",
    "unit",
    "at",
    "since",
    "lease",
    "sort",
)
_INT = ("id", "id_a", "id_b", "rm_id", "after", "limit", "parent_id", "page")


def canonical_command(raw: str) -> str:
    v = slug(str(raw or ""))
    return ALIASES.get(v, v)


def command_path(command: str) -> str:
    return f"{PATH}/{canonical_command(command)}"


def parse_path(path: str) -> str | None:
    """Command from URL, or None if this is not a mill-command path with a command segment."""
    p = (path or "").split("?", 1)[0]
    if p.startswith("/api/v1/"):
        p = "/api/" + p[len("/api/v1/") :]
    for pre in (PATH + "/", _ALIAS_PATH + "/"):
        if p.startswith(pre):
            rest = p[len(pre) :].strip("/")
            return canonical_command(rest) if rest else None
    return None


def is_mill_command_path(path: str) -> bool:
    p = (path or "").split("?", 1)[0]
    if p.startswith("/api/v1/"):
        p = "/api/" + p[len("/api/v1/") :]
    if parse_path(p) is not None:
        return True
    return p in (PATH, _ALIAS_PATH) or p.startswith(PATH + "/") or p.startswith(_ALIAS_PATH + "/")



def resolve_send_body(raw: str) -> str:
    """Inline body, '-' = stdin, '@path' = UTF-8 file. Limit 1..MAIL_BODY_MAX.

    PowerShell: quote '@file' (bare @ is splat). Pipe into '-' for stdin.
    Never return the literal '@path' or '-' - expand or raise CoordError.
    """
    import sys
    from pathlib import Path

    from agent_coord.helpers.errors import CoordError
    from agent_coord.protocol.mail import MAIL_BODY_MAX

    s = "" if raw is None else str(raw)
    if s == "-":
        if sys.stdin.isatty():
            raise CoordError(
                "send: body '-' requires stdin (pipe or redirect; not a TTY). "
                "PowerShell: Get-Content letter.txt | mill send ... -"
            )
        data = sys.stdin.read()
        if isinstance(data, bytes):
            data = data.decode("utf-8")
        s = data
    elif s.startswith("@") and len(s) > 1:
        path = Path(s[1:]).expanduser()
        try:
            s = path.read_text(encoding="utf-8")
        except OSError as e:
            raise CoordError(
                f"send: body file not found: {path} "
                "(quote '@path' in PowerShell so @ is not splat)"
            ) from e
    s = s.lstrip("\ufeff").strip()
    if not s:
        raise CoordError(f"body must be 1..{MAIL_BODY_MAX} chars")
    if len(s) > MAIL_BODY_MAX:
        from agent_coord.client.mail_budget import oversize_error_message

        raise CoordError(oversize_error_message(len(s), MAIL_BODY_MAX, what="body"))
    return s


def read_replace_body(path: str) -> str:
    """UTF-8 text for replace-body. A leading BOM is stripped. Interior spaces and a trailing newline stay."""
    from pathlib import Path

    from agent_coord.helpers.errors import CoordError
    from agent_coord.protocol.mail import MAIL_BODY_MAX

    p = Path(str(path or "")).expanduser()
    try:
        s = p.read_text(encoding="utf-8")
    except OSError as e:
        raise CoordError(f"body-file: not found: {p}") from e
    except UnicodeDecodeError as e:
        raise CoordError(f"body-file: not UTF-8: {p}") from e
    if s.startswith("\ufeff"):
        s = s[1:]
    if s == "":
        from agent_coord.client.body_read import refusal_line

        raise CoordError(refusal_line("body:no_text", "", 0))
    if len(s) > MAIL_BODY_MAX:
        from agent_coord.client.mail_budget import oversize_error_message

        raise CoordError(oversize_error_message(len(s), MAIL_BODY_MAX, what="body"))
    return s


def resolve_body_file(path: str, what: str = "body") -> str:
    """UTF-8 text from --body-file / --detail-file PATH. Same limits as resolve_send_body."""
    from pathlib import Path

    from agent_coord.helpers.errors import CoordError
    from agent_coord.protocol.mail import MAIL_BODY_MAX

    p = Path(str(path or "")).expanduser()
    try:
        s = p.read_text(encoding="utf-8")
    except OSError as e:
        raise CoordError(f"{what}-file: not found: {p}") from e
    except UnicodeDecodeError as e:
        raise CoordError(f"{what}-file: not UTF-8: {p}") from e
    s = s.lstrip("\ufeff").strip()
    if not s:
        raise CoordError(f"{what} must be 1..{MAIL_BODY_MAX} chars")
    if len(s) > MAIL_BODY_MAX:
        from agent_coord.client.mail_budget import oversize_error_message

        raise CoordError(oversize_error_message(len(s), MAIL_BODY_MAX, what=what))
    return s


# Commands whose project is checked before the call (#243-#245).
_PROJECT_GUARD = {"open", "todo", "label-add", "label-remove", "park", "unpark"}


def _guard_args(command: str, cmd: str, args: Any) -> None:
    """Refuse an empty or over-length project, plainly."""
    from agent_coord.helpers.errors import CoordError

    name = cmd or command
    if command in _PROJECT_GUARD and hasattr(args, "project"):
        raw = getattr(args, "project")
        if raw is not None:
            p = str(raw).strip()
            if not p and command != "todo":
                raise CoordError(f"{name}: roster required")
            if len(p) > 64:
                raise CoordError(f"{name}: no such roster {p[:64]}. list them: mill member")


# Card 1125: mill todo ROSTER NEED --eta / --started / --progress / --done-when sets the card's own fields.
_TODO_LIST_FLAGS = ("mine", "find", "page", "group_by", "status", "done", "all", "full")


def _todo_card_fields(args: Any, body: dict[str, Any]) -> None:
    from agent_coord.helpers.errors import CoordError

    eta = str(getattr(args, "eta", "") or "").strip()
    started = bool(getattr(args, "started", False))
    progress = str(getattr(args, "progress", "") or "").strip()
    raw_dw = getattr(args, "done_when", None)
    if not eta and not started and not progress and raw_dw is None:
        body.pop("eta", None)
        body.pop("progress", None)
        return
    if not str(getattr(args, "project", "") or "").strip() or not str(getattr(args, "need", "") or "").strip():
        raise CoordError("todo: --eta, --started, --progress and --done-when need ROSTER NEED; nothing changed")
    if any(getattr(args, k, None) not in (None, "", False, 0) for k in _TODO_LIST_FLAGS):
        raise CoordError(
            "todo: --eta, --started, --progress and --done-when change one card; drop the list flags. Nothing changed"
        )
    if raw_dw is not None:
        if eta or started or progress:
            raise CoordError("todo: --done-when goes alone; send it by itself. Nothing changed")
        dw = str(raw_dw).strip()
        if len(dw) > 1000:
            raise CoordError("done-when would be %s chars (max 1000); refused, nothing changed" % len(dw))
        body["done_when"] = dw
        return
    if eta:
        body["eta"] = eta
    if started:
        body["started"] = True
    if progress:
        body["progress"] = progress


def _replace_body_fields(args: Any, body: dict[str, Any]) -> None:
    """mill replace-body mail|todo ID (TEXT | --body-file), or --history.

    The office compares the text as stored, so this does not strip spaces.
    The roster is not sent: the id is the item.
    """
    from agent_coord.helpers.errors import CoordError
    from agent_coord.protocol.mail import MAIL_BODY_MAX

    kind = str(getattr(args, "kind", "") or "")
    from agent_coord.client.body_read import refusal_line

    if kind not in ("mail", "todo"):
        raise CoordError(refusal_line("body:type", kind, 0))
    body["type"] = kind
    if int(body.get("id") or 0) < 1:
        raise CoordError(refusal_line("body:no_such_item", kind, int(body.get("id") or 0)))
    text = getattr(args, "text", None)
    body_file = str(getattr(args, "body_file", "") or "").strip()
    has_text = text is not None
    if bool(getattr(args, "history", False)):
        if has_text or body_file:
            raise CoordError("replace-body: --history reads the old text; it takes no new text")
        order = str(getattr(args, "order", "") or "newest")
        if order not in ("newest", "oldest"):
            raise CoordError("body:order: order is newest or oldest")
        body["history"] = True
        body["order"] = order
        body.pop("body", None)
        body.pop("project", None)
        return
    if has_text and body_file:
        raise CoordError("replace-body: pass the text or --body-file, not both")
    if not has_text and not body_file:
        raise CoordError("replace-body: pass the text or --body-file")
    if body_file:
        raw = read_replace_body(body_file)
    else:
        raw = str(text)
        if raw.startswith("\ufeff"):
            raw = raw[1:]
        if raw == "":
            raise CoordError(refusal_line("body:no_text", kind, int(body.get("id") or 0)))
        if len(raw) > MAIL_BODY_MAX:
            from agent_coord.client.mail_budget import oversize_error_message

            raise CoordError(oversize_error_message(len(raw), MAIL_BODY_MAX, what="body"))
    body["body"] = raw
    body.pop("project", None)


def body_from_args(args: Any) -> dict[str, Any]:
    cmd = str(getattr(args, "cmd", "") or "")
    obj = str(getattr(args, "object", "") or "")
    if cmd == "create":
        if obj != "todo":
            raise ValueError("mill create todo ROSTER NEED | create roster NAME | create label NAME")
        command = "open"
    else:
        command = canonical_command(cmd)
    from agent_coord.client.tokens import resolve_desk_owner
    from agent_coord.helpers.errors import CoordError
    from agent_coord.helpers.ident import desk as desk_stem

    _guard_args(command, cmd, args)
    # Actor = sitting connect for this parent pid (never argv, never host active).
    owner = resolve_desk_owner("")
    dst = str(getattr(args, "dst", "") or "")
    src = str(getattr(args, "src", "") or "")
    # inbox dst is mailbox data only; actor/Bearer = connect session (no dst spoof)
    body: dict[str, Any] = {
        "verb": command,
        "project": str(getattr(args, "project", "") or "") or "the-mill",
        "owner": owner,
    }
    # Client-only. seat.command pops this before the office sees the body.
    asked = str(getattr(args, "sender_desk", "") or "").strip()
    if asked:
        body["sender_desk"] = asked
    need = str(getattr(args, "need", "") or getattr(args, "need_id", "") or "")
    if need:
        body["need"] = need
    for key in _STR:
        if key == "need":
            continue
        if not hasattr(args, key):
            continue
        val = getattr(args, key)
        if val is None or val == "":
            continue
        # Repeatable activity --label is a list. Invite keeps the string path.
        if key == "label" and isinstance(val, (list, tuple)):
            continue
        body[key] = str(val)
    # Card 1140: a woken run that exported MILL_LEASE (its wake.lease) carries it on
    # every command, so the office renews that lease while the run works.
    if not body.get("lease"):
        import os

        held = str(os.environ.get("MILL_LEASE") or "").strip()
        if held:
            body["lease"] = held
    for key in _INT:
        if not hasattr(args, key):
            continue
        val = getattr(args, key)
        if val is None or val == "":
            continue
        body[key] = int(val)
    if command == "mark":
        raw_ids = getattr(args, "ids", None) or []
        if isinstance(raw_ids, (list, tuple)):
            body["ids"] = [str(x) for x in raw_ids]
        elif raw_ids not in ("", None):
            body["ids"] = [part for part in str(raw_ids).replace(",", " ").split() if part]
    if hasattr(args, "all"):
        body["all"] = bool(args.all)
    if hasattr(args, "asc"):
        body["asc"] = bool(args.asc)
    if hasattr(args, "digest"):
        body["digest"] = bool(args.digest)
    if hasattr(args, "star"):
        body["star"] = bool(args.star)
    if command == "pass":
        # #615: the step is named; a repeat never moves a card on by itself.
        body["step"] = "done" if getattr(args, "done", False) else ("back" if getattr(args, "back", False) else "ship")
        # Card 866: evidence rides the pass. The server stores it. Blank is omitted.
        # --back still sends it; the server stores none.
        ev = str(getattr(args, "evidence", "") or "").strip()
        if ev:
            body["evidence"] = ev
    if command == "open":
        raw_dw = getattr(args, "done_when", None)
        if raw_dw is not None:
            dw = str(raw_dw).strip()
            if len(dw) > 1000:
                raise CoordError("done-when would be %s chars (max 1000); refused, nothing stored" % len(dw))
            if dw:
                body["done_when"] = dw
    if command == "todo":
        _todo_card_fields(args, body)
    if command == "glance":
        body.pop("project", None)
    if bool(getattr(args, "yes", False)):
        body["yes"] = True
    if command == "claim" and bool(getattr(args, "take_over", False)):
        body["take_over"] = True
    # send/reply: the sender project comes from the seat, never a silent the-mill (#241).
    if command in ("send", "reply"):
        body.pop("project", None)
        # Card 1093: --receipt asks for a read receipt; human_required stays dropped (#254).
        if bool(getattr(args, "receipt", False)):
            body["receipt"] = True
    # mill send: From is the connect desk only.
    if command == "send":
        if body.get("owner"):
            body["src"] = str(body["owner"])
        if src and body.get("owner"):
            if desk_stem(src) != desk_stem(str(body["owner"])):
                raise CoordError(
                    "send: src must be the mill connect desk "
                    f"(got {src!r}; connect is {body.get('owner')!r})"
                )
    # #818 PR B: mill connected reads every roster when none is named.
    if command == "session":
        if not str(getattr(args, "project", "") or "").strip():
            body.pop("project", None)
        if bool(getattr(args, "history", False)):
            body["history"] = True
        if int(getattr(args, "page", 0) or 0):
            body["page"] = int(args.page)
        run = str(getattr(args, "run", "") or "").strip()
        if run:
            body["run"] = run
        # Card 647: released clients always send limit=10. Move a typed --limit
        # onto connected_limit so those bodies stay uncapped, including history.
        raw_limit = body.pop("limit", None)
        if raw_limit is not None:
            if int(raw_limit) < 1:
                raise CoordError("connected: --limit must be at least 1")
            if body.get("history"):
                raise CoordError("connected: --limit is for the live list, not --history")
            body["connected_limit"] = int(raw_limit)
    # Card 1450: mill report desk. The office keeps no project for it; --who is the desks list.
    if command == "report":
        body.pop("project", None)
        body["kind"] = str(getattr(args, "what", "") or "")
        body.pop("desk", None)
        for key, wire in (("window", "window"), ("who", "desks")):
            val = str(getattr(args, key, "") or "").strip()
            if val:
                body[wire] = val
        if bool(getattr(args, "cards", False)):
            body["cards"] = True
        limit = getattr(args, "card_limit", None)
        if limit is not None:
            if not getattr(args, "cards", False):
                raise CoordError("report: --card-limit goes with --cards")
            body["card_limit"] = int(limit)
    if command in ("hold", "drop"):
        from agent_coord.helpers.bounds import resource_name

        if str(body.get("resource") or "").strip() or command == "drop":
            body["resource"] = resource_name(str(body.get("resource") or ""))
        else:
            body.pop("resource", None)
    if command == "hold" and (bool(getattr(args, "peek", False)) or "resource" not in body):
        body["peek"] = True
    elif command == "hold" and "kh" not in body:
        # Card 1267: the plain release key stays in this process; the server gets its sha256.
        from agent_coord.helpers.hold_key import new_key

        release_key, body["kh"] = new_key()
        setattr(args, "_release_key", release_key)
    if command in ("hold", "drop") and not body.get("peek"):
        presented = getattr(args, "key", None)
        if presented is not None:
            if not str(presented).strip():
                raise CoordError(f"{command}: --key is empty; pass the release_key mill hold printed")
            body["key"] = str(presented).strip()
    detail_file = str(getattr(args, "detail_file", "") or "").strip()
    if detail_file:
        body["detail"] = resolve_body_file(detail_file, "detail")
    if command in ("send", "reply"):
        body_file = str(getattr(args, "body_file", "") or "").strip()
        if not body_file:
            raise CoordError(f"{command}: --body-file required")
        body["body"] = resolve_body_file(body_file)
    if command == "mail-thread":
        mid = getattr(args, "mail_id", None)
        if mid is None:
            mid = getattr(args, "id", None)
        if mid is not None and mid != "":
            s = str(mid).strip()
            if s.isdigit():
                body["mail_id"] = int(s)
            else:
                # Host room handle = tree name. p_tree is VARCHAR(64) (#208).
                if len(s) > 64:
                    raise CoordError(f"mail-thread: no mail room named {s[:64]}")
                body["tree"] = s
        scope = str(getattr(args, "scope", "") or "").strip()
        if scope:
            body["scope"] = scope
    # reply <mail_id> --body-file PATH [--to-desk D]
    if command == "reply":
        mid = getattr(args, "mail_id", None)
        if mid is None:
            mid = getattr(args, "id", None)
        if mid is not None and mid != "":
            body["mail_id"] = int(mid)
    # add|remove TYPE:ID [WHO] (#265). argparse already checked TARGET.
    if command in ("add", "remove"):
        tgt = getattr(args, "target", None)
        if isinstance(tgt, tuple):
            body["type"] = tgt[0]
            if isinstance(tgt[1], str):
                body["ref"] = tgt[1]  # a todo by ROSTER/NEED; the wall resolves it (#274)
                body.pop("id", None)
            else:
                body["id"] = int(tgt[1])
        body.pop("target", None)
        who = str(getattr(args, "who", "") or "").strip()
        if who:
            body["who"] = who
    # Card 1224: --copy-desk (send only, repeatable) and --turn (send/reply) ride as plain fields;
    # the wall checks the desks and the duration.
    if command == "send":
        raw_copy = getattr(args, "copy_desk", None)
        if raw_copy is not None:
            copies = [str(x).strip() for x in raw_copy]
            if not all(copies):
                raise CoordError("send: --copy-desk needs a desk name")
            body["copy_desks"] = copies
    if command in ("send", "reply"):
        turn = str(getattr(args, "turn", "") or "").strip()
        if turn:
            body["turn"] = turn
    # --to-desk (send/reply), repeatable
    if command in ("send", "reply"):
        raw_desks = getattr(args, "to_desk", None)
        if raw_desks is not None:
            to_desk = [str(x).strip() for x in raw_desks]
            if not all(to_desk):
                raise CoordError(f"{command}: --to-desk needs a desk name")
            kinds = getattr(args, "to_kinds", None) or {}
            if command == "send" and isinstance(kinds, dict) and kinds:
                # send desk|roster NAME: the word rides along so the wall checks it (#274).
                body["mail_tos"] = [
                    {"deskId": d, "kind": kinds[d]} if d in kinds else d for d in to_desk
                ]
            else:
                body["mail_tos"] = to_desk
    if cmd in ("retire", "rename", "reclaim", "delete", "restore", "purge") and str(getattr(args, "kind", "") or "") in ("roster", "label", "desk", "tree"):
        # #537: the wall acts on the type named; a label may share its desk's name.
        body["name_type"] = str(args.kind)
    if cmd == "rename" and str(getattr(args, "kind", "") or "") == "todo":
        # #926: rename a card need; project is ROSTER, need is OLD, new is NEW.
        body["name_type"] = "todo"
        body.pop("slug", None)
        why = str(getattr(args, "why", "") or "").strip()
        if why:
            body["why"] = why
    if cmd in ("retire", "rename") and str(getattr(args, "kind", "") or "") == "desk" and getattr(args, "desk_admin", False):
        # Card 880: another desk's name goes to the wall's Admin path (yes + the name twice);
        # your own desk keeps the self path, which needs no Admin.
        # Card 974: with no sitting connect (owner empty), do not force the Admin
        # path - that refused self-retire as "mill Admin required" in the cold measure.
        target = str(body.get("slug" if cmd == "retire" else "old") or "").strip()
        if target and owner and target != desk_stem(owner):
            body["yes"] = True
            body["confirm"] = target if cmd == "retire" else str(body.get("new") or "").strip()
    if cmd in ("retire", "reclaim") and str(getattr(args, "kind", "") or "") == "todo":
        # #19: retire / reclaim a card; project is the ROSTER, need the NEED (or a comma list).
        body["name_type"] = "todo"
        body.pop("slug", None)
        body.pop("confirm", None)
    if command == "todo" and bool(getattr(args, "done", False)):
        body["done"] = True
    if command == "todo" and bool(getattr(args, "fixtures", False)):
        body["fixtures"] = True
    if command == "todo" and bool(getattr(args, "mine", False)):
        # #667: the wall sends only this desk's cards; focus.order_mine still ranks them.
        body["mine"] = True
    if bool(getattr(args, "dead", False)):
        body["dead"] = True
    if command == "score" and bool(getattr(args, "retire_score", False)):
        body["retire"] = True
    if command == "label-add" and hasattr(args, "ord") and getattr(args, "ord") is not None:
        from agent_coord.helpers.label_ord import parse_label_ord

        body["ord"] = parse_label_ord(getattr(args, "ord"))
    raw_labels = getattr(args, "label", None)
    if isinstance(raw_labels, (list, tuple)):
        labels: list[str] = []
        for item in raw_labels:
            text = str(item or "").strip()
            if text and text not in labels:
                labels.append(text)
        body.pop("label", None)
        if labels:
            body["labels"] = labels
    if bool(getattr(args, "label_any", False)):
        body["label_any"] = True
    if command == "trail":
        node = str(getattr(args, "node", "") or "").strip()
        labels = list(body.get("labels") or [])
        if not labels:
            legacy = str(body.get("label") or "").strip()
            labels = [legacy] if legacy else []
        if labels and node:
            raise CoordError("trail: say a node or --label, not both")
        if not labels and not node:
            raise CoordError("trail: give a mail id, a todo id, or --label NAME")
        if node:
            body["node"] = node
        if labels:
            body["labels"] = labels
            if len(labels) == 1:
                body["label"] = labels[0]
            else:
                body.pop("label", None)
    if command == "watcher" and bool(getattr(args, "remove", False)):
        body["remove"] = True
    if command == "trust":
        level = str(getattr(args, "level", "") or "").strip()
        if level:
            body["level"] = level
    if command == "replace-body":
        _replace_body_fields(args, body)
    if command == "invite":
        seat = str(getattr(args, "seat", "") or "").strip()
        if seat:
            body["verb"] = "invite-seat"
            body["desk"] = seat
            # Seat roster is --roster only. Server defaults to that desk's one
            # non-Office roster; do not send the minter connect default (#252).
            proj = str(getattr(args, "seat_roster", "") or "").strip()
            if proj:
                body["project"] = proj
            else:
                body.pop("project", None)
            return body
        if bool(getattr(args, "mint", False)):
            body["mint"] = True
        if bool(getattr(args, "rotate", False)):
            body["rotate"] = True
        for key in ("door", "enable", "revoke", "ttl", "ttl_for", "lan_only"):
            if not hasattr(args, key):
                continue
            val = getattr(args, key)
            if val is None or val == "":
                continue
            body[key] = val
    return body
