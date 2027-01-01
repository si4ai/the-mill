# -*- coding: utf-8 -*-
"""Compact markdown rendering and --format md|json resolution for the mill CLI.

Card 1664 phase 1: adds global --format md|json (--md / --json) while keeping
json as the default output format until internal callers pass --json.
"""
from __future__ import annotations

from typing import Any

# Script and daemon commands that stay json by default in phase 2.
SCRIPT_JSON_COMMANDS: frozenset[str] = frozenset(
    {
        "connect",
        "connect-wait",
        "pair",
        "route",
        "status",
        "score-add",
        "score-tick",
        "wall",
    }
)


def explicit_json_requested(args: Any) -> bool:
    """True when the caller explicitly requested json output."""
    if args is None:
        return False
    fmt = getattr(args, "output_format", None)
    return bool(
        getattr(args, "flag_json", False)
        or getattr(args, "as_json", False)
        or fmt == "json"
    )


def explicit_md_requested(args: Any) -> bool:
    """True when the caller explicitly requested markdown output."""
    if args is None:
        return False
    fmt = getattr(args, "output_format", None)
    return bool(getattr(args, "flag_md", False) or fmt == "md")


def resolve_output_format(args: Any) -> str:
    """Resolve effective output format ('md' or 'json') from parsed CLI args.

    Raises ValueError when conflicting format flags are passed together.
    Phase 1 default is 'json' for backward compatibility.
    """
    want_md = explicit_md_requested(args)
    want_json = explicit_json_requested(args)
    if want_md and want_json:
        raise ValueError(
            "conflicting output format flags: pick one of --format md (--md) or --format json (--json)"
        )
    if want_md:
        return "md"
    return "json"


def _one_line(text: Any, limit: int = 140) -> str:
    s = " ".join(str(text or "").split())
    if len(s) > limit:
        return s[: limit - 3] + "..."
    return s


def _short_ts(val: Any) -> str:
    s = str(val or "").strip()
    if not s:
        return ""
    if len(s) >= 16 and s[4:5] == "-" and s[7:8] == "-":
        return s[:16].replace("T", " ")
    return s


def _full_ts(val: Any) -> str:
    """A hold stamp with its seconds and zone kept (the repo stamp convention)."""
    s = str(val or "").strip()
    return s.replace("T", " ", 1) if len(s) >= 19 and s[4:5] == "-" and s[7:8] == "-" else s


def _fmt_labels(labels: Any) -> str:
    if not isinstance(labels, list) or not labels:
        return ""
    parts: list[str] = []
    for item in labels:
        if isinstance(item, dict):
            name = str(item.get("name") or item.get("label") or "")
            if name:
                parts.append(name)
        elif item:
            parts.append(str(item))
    return ", ".join(parts)


def _fmt_scalar(val: Any) -> str:
    if isinstance(val, bool):
        return "true" if val else "false"
    if val is None:
        return "none"
    if isinstance(val, (int, float)):
        return str(val)
    if isinstance(val, list):
        if not val:
            return "[]"
        if all(not isinstance(x, (dict, list)) for x in val):
            return ", ".join(str(x) for x in val)
        return f"{len(val)} items"
    if isinstance(val, dict):
        if not val:
            return "{}"
        parts = [f"{k}={_fmt_scalar(v)}" for k, v in list(val.items())[:6]]
        if len(val) > 6:
            parts.append(f"+{len(val) - 6} more")
        return ", ".join(parts)
    return _one_line(val, 160)


def _render_error(obj: dict[str, Any]) -> str:
    err = obj.get("refusal") or obj.get("error") or obj.get("reason") or "command failed"
    code = obj.get("code") or ""
    head = f"**error ({code})**: {err}" if code else f"**error**: {err}"
    lines = [head]
    nxt = obj.get("next")
    if nxt:
        lines.append(f"- next: {nxt}")
    return "\n".join(lines)


def _inbox_row(item: dict[str, Any]) -> str:
    mid = item.get("id", "?")
    raw_sender = item.get("from") or item.get("author") or item.get("sender") or item.get("from_desk")
    sender = raw_sender.get("deskId") if isinstance(raw_sender, dict) else (raw_sender or "?")
    created = _short_ts(item.get("created") or item.get("created_at"))
    body = _one_line(item.get("body") or "", 120)
    tags: list[str] = []
    if item.get("room"):
        tags.append(f"room:{item['room']}")
    if item.get("parent_id"):
        tags.append(f"re:#{item['parent_id']}")
    if item.get("receipt"):
        tags.append("receipt")
    if item.get("body_trunc"):
        tags.append("trunc")
    lbl = _fmt_labels(item.get("labels"))
    if lbl:
        tags.append(f"labels:{lbl}")
    tag_s = f" [{', '.join(tags)}]" if tags else ""
    ts_s = f" ({created})" if created else ""
    return f"- **#{mid}** {sender}{ts_s}{tag_s}: {body}"


def _render_inbox(result: Any, env: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    if isinstance(result, list):
        lines.append(f"# inbox ({len(result)})")
        if not result:
            lines.append("_empty_")
        else:
            for item in result:
                if isinstance(item, dict):
                    lines.append(_inbox_row(item))
                else:
                    lines.append(f"- {_fmt_scalar(item)}")
    elif isinstance(result, dict) and isinstance(result.get("groups"), list):
        groups = result["groups"]
        total = sum(len(g.get("items") or []) for g in groups if isinstance(g, dict))
        lines.append(f"# inbox ({total})")
        if not groups:
            lines.append("_empty_")
        for g in groups:
            if not isinstance(g, dict):
                continue
            lines.append(f"## {g.get('key') or g.get('label') or '(none)'}")
            items = g.get("items") or []
            if items:
                for item in items:
                    lines.append(_inbox_row(item) if isinstance(item, dict) else f"- {_fmt_scalar(item)}")
            else:
                lines.append("_empty_")
    elif isinstance(result, dict):
        total = sum(len(v) for v in result.values() if isinstance(v, list))
        lines.append(f"# inbox ({total})")
        if not result:
            lines.append("_empty_")
        for grp, items in result.items():
            lines.append(f"## {grp}")
            if isinstance(items, list) and items:
                for item in items:
                    lines.append(_inbox_row(item) if isinstance(item, dict) else f"- {_fmt_scalar(item)}")
            else:
                lines.append("_empty_")
    else:
        lines.append(f"# inbox: {_fmt_scalar(result)}")
    rooms = env.get("rooms")
    if isinstance(rooms, str) and rooms.strip():
        lines.append(f"rooms: {rooms.strip()}")
    elif isinstance(rooms, dict) and rooms:
        lines.append(f"rooms: {_fmt_scalar(rooms)}")
    elif isinstance(rooms, list) and rooms:
        names = [str(r.get("room") or r.get("name") or r.get("root_id") or r) if isinstance(r, dict) else str(r) for r in rooms[:10]]
        more = f" (+{len(rooms) - 10} more)" if len(rooms) > 10 else ""
        lines.append(f"rooms ({len(rooms)}): {', '.join(names)}{more}")
    return lines


def _render_mail_thread(result: Any, env: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    if isinstance(result, dict):
        room = result.get("room") or ""
        root_id = result.get("root_id") or result.get("id") or ""
        if room:
            hdr = f"# room: {room}" + (f" (#{root_id})" if root_id else "")
        elif root_id:
            hdr = f"# thread #{root_id}"
        else:
            hdr = "# mail-thread"
        lines.append(hdr)
        chain = result.get("chain")
        if isinstance(chain, list):
            if not chain:
                lines.append("_empty_")
            for msg in chain:
                if not isinstance(msg, dict):
                    lines.append(f"- {_fmt_scalar(msg)}")
                    continue
                mid = msg.get("id", "?")
                raw_sender = msg.get("from") or msg.get("author") or msg.get("sender") or msg.get("from_desk")
                sender = raw_sender.get("deskId") if isinstance(raw_sender, dict) else (raw_sender or "?")
                created = _short_ts(msg.get("created") or msg.get("created_at"))
                meta: list[str] = []
                if created:
                    meta.append(created)
                if msg.get("parent_id"):
                    meta.append(f"re:#{msg['parent_id']}")
                if msg.get("body_trunc"):
                    meta.append("trunc")
                meta_s = f" ({', '.join(meta)})" if meta else ""
                lines.append(f"### #{mid} {sender}{meta_s}")
                body = str(msg.get("body") or "").rstrip()
                if body:
                    lines.append(body)
        elif "body" in result:
            sender = result.get("from") or result.get("sender") or "?"
            created = _short_ts(result.get("created") or result.get("created_at"))
            lines.append(f"from: {sender}" + (f" ({created})" if created else ""))
            lines.append(str(result.get("body") or "").rstrip())
        else:
            lines.extend(_render_dict_bullets(result))
        marked = result.get("marked") or env.get("marked")
        if isinstance(marked, list) and marked:
            lines.append("marked: " + ", ".join(f"#{x}" for x in marked))
    elif isinstance(result, list):
        lines.append(f"# mail-thread ({len(result)})")
        for msg in result:
            lines.append(_inbox_row(msg) if isinstance(msg, dict) else f"- {_fmt_scalar(msg)}")
    else:
        lines.append(f"# mail-thread: {_fmt_scalar(result)}")
    return lines


def _room_row(item: dict[str, Any]) -> str:
    name = item.get("room") or item.get("name") or "?"
    rid = item.get("root_id") or item.get("id") or ""
    rid_s = f" (#{rid})" if rid else ""
    stats: list[str] = []
    if item.get("size") is not None:
        stats.append(f"size:{item['size']}")
    elif item.get("letters") is not None:
        stats.append(f"letters:{item['letters']}")
    if item.get("breadth") is not None:
        stats.append(f"members:{item['breadth']}")
    elif item.get("members") is not None:
        m = item["members"]
        stats.append(f"members:{len(m) if isinstance(m, list) else m}")
    if item.get("depth") is not None:
        stats.append(f"depth:{item['depth']}")
    last = _short_ts(item.get("last") or item.get("last_at") or item.get("updated"))
    if last:
        stats.append(last)
    stat_s = f" [{', '.join(stats)}]" if stats else ""
    first = _one_line(item.get("first_line") or item.get("summary") or "", 90)
    tail = f" - {first}" if first else ""
    return f"- **{name}**{rid_s}{stat_s}{tail}"


def _render_rooms(result: Any, env: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    items = result.get("rooms") if isinstance(result, dict) and isinstance(result.get("rooms"), list) else result
    if isinstance(items, list):
        lines.append(f"# rooms ({len(items)})")
        if not items:
            lines.append("_none_")
        for item in items:
            lines.append(_room_row(item) if isinstance(item, dict) else f"- {_fmt_scalar(item)}")
    elif isinstance(items, dict):
        total = sum(len(v) for v in items.values() if isinstance(v, list))
        lines.append(f"# rooms ({total})")
        for grp, group_items in items.items():
            lines.append(f"## {grp}")
            if isinstance(group_items, list) and group_items:
                for item in group_items:
                    lines.append(_room_row(item) if isinstance(item, dict) else f"- {_fmt_scalar(item)}")
            else:
                lines.append("_none_")
    else:
        lines.append(f"# rooms: {_fmt_scalar(result)}")
    return lines


def _todo_row(card: dict[str, Any]) -> str:
    cid = card.get("id", "?")
    roster = card.get("roster_id") or card.get("roster") or ""
    need = card.get("need_id") or card.get("need") or ""
    slug = f"{roster}/{need}" if roster and need else (need or roster or f"#{cid}")
    status = card.get("status") or ""
    meta: list[str] = []
    if card.get("volunteer"):
        meta.append(f"vol:{card['volunteer']}")
    if card.get("eta"):
        meta.append(f"eta:{card['eta']}")
    if card.get("progress"):
        meta.append(f"prog:{card['progress']}")
    lbl = _fmt_labels(card.get("labels"))
    if lbl:
        meta.append(f"labels:{lbl}")
    meta_s = f" ({', '.join(meta)})" if meta else ""
    st_s = f" [{status}]" if status else ""
    snip = _one_line(card.get("snippet") or card.get("detail") or "", 90)
    tail = f" - {snip}" if snip else ""
    return f"- **#{cid}** `{slug}`{st_s}{meta_s}{tail}"


def _todo_single(card: dict[str, Any]) -> list[str]:
    cid = card.get("id", "?")
    roster = card.get("roster_id") or card.get("roster") or ""
    need = card.get("need_id") or card.get("need") or ""
    slug = f"{roster}/{need}" if roster and need else (need or roster or str(cid))
    status = card.get("status") or ""
    st_s = f" [{status}]" if status else ""
    lines = [f"# card #{cid}: `{slug}`{st_s}"]
    meta: list[str] = []
    for k in ("volunteer", "asker", "eta", "progress", "tree"):
        v = card.get(k)
        if v:
            meta.append(f"{k}: {v}")
    lbl = _fmt_labels(card.get("labels"))
    if lbl:
        meta.append(f"labels: {lbl}")
    if meta:
        lines.append(" | ".join(meta))
    if card.get("done_when"):
        lines.append(f"done_when: {card['done_when']}")
    detail = str(card.get("detail") or "").rstrip()
    if detail:
        lines.append("")
        lines.append(detail)
    return lines


def _render_todo(result: Any, env: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    if isinstance(result, dict):
        if "need_id" in result or "detail" in result:
            return _todo_single(result)
        if isinstance(result.get("groups"), list):
            groups = result["groups"]
            total = sum(len(g.get("items") or []) for g in groups if isinstance(g, dict))
            lines.append(f"# todo ({total})")
            if not groups:
                lines.append("_empty_")
            for g in groups:
                if not isinstance(g, dict):
                    continue
                lines.append(f"## {g.get('key') or g.get('label') or '(none)'}")
                items = g.get("items") or []
                if items:
                    for card in items:
                        lines.append(_todo_row(card) if isinstance(card, dict) else f"- {_fmt_scalar(card)}")
                else:
                    lines.append("_empty_")
            return lines
        total = sum(len(v) for v in result.values() if isinstance(v, list))
        lines.append(f"# todo ({total})")
        if not result:
            lines.append("_empty_")
        for grp, items in result.items():
            lines.append(f"## {grp}")
            if isinstance(items, list) and items:
                for card in items:
                    lines.append(_todo_row(card) if isinstance(card, dict) else f"- {_fmt_scalar(card)}")
            else:
                lines.append("_empty_")
        return lines
    if isinstance(result, list):
        if len(result) == 1 and isinstance(result[0], dict) and "detail" in result[0] and "page" not in env:
            return _todo_single(result[0])
        lines.append(f"# todo ({len(result)})")
        if not result:
            lines.append("_empty_")
        for card in result:
            lines.append(_todo_row(card) if isinstance(card, dict) else f"- {_fmt_scalar(card)}")
        return lines
    return [f"# todo: {_fmt_scalar(result)}"]


def _render_glance(result: Any, env: dict[str, Any]) -> list[str]:
    lines = ["# glance"]
    if isinstance(result, dict):
        lines.extend(_render_dict_bullets(result))
    elif isinstance(result, list):
        for item in result:
            lines.append(f"- {_fmt_scalar(item)}")
    else:
        lines.append(_fmt_scalar(result))
    return lines


def _hold_row(item: dict[str, Any]) -> str:
    res = item.get("resource") or item.get("name") or "?"
    holder = item.get("holder") or item.get("owner") or "?"
    since = _full_ts(item.get("since") or item.get("acquired_at"))
    since_s = f" (since {since})" if since else ""
    return f"- **{res}** held by `{holder}`{since_s}"


def _render_hold(result: Any, env: dict[str, Any], cmd: str) -> list[str]:
    if isinstance(result, list):
        lines = [f"# holds ({len(result)})"]
        if not result:
            lines.append("_none_")
        for item in result:
            lines.append(_hold_row(item) if isinstance(item, dict) else f"- {_fmt_scalar(item)}")
        return lines
    if isinstance(result, dict):
        if cmd == "drop":
            res = result.get("resource") or result.get("name") or ""
            if result.get("released") is True:
                return [f"dropped **{res}**" if res else "dropped hold"]
            why = result.get("reason") or result.get("refused") or "not released"
            return [f"**refused** drop **{res}**: {why}" if res else f"**refused** drop: {why}"]
        # hold action, peek, or grouped holds
        if "held" in result or "peek" in result or "resource" in result:
            res = result.get("resource") or result.get("name") or ""
            if result.get("peek") is True:
                holder = result.get("holder") or result.get("owner")
                if holder:
                    return [f"hold **{res}**: held by `{holder}`"]
                return [f"hold **{res}**: free"]
            if result.get("held") is True:
                line = f"held **{res}**" if res else "held"
                key = result.get("release_key")
                if key:
                    line += f" (release_key: `{key}`)"
                return [line]
            why = result.get("reason") or result.get("refused") or "held"
            out = [f"**refused** hold **{res}**: {why}" if res else f"**refused** hold: {why}"]
            if result.get("holder"):
                out.append(f"- holder: `{result['holder']}`")
            if result.get("since"):
                out.append(f"- since: {_full_ts(result['since'])}")
            return out
        # grouped holds dict
        total = sum(len(v) for v in result.values() if isinstance(v, list))
        lines = [f"# holds ({total})"]
        for grp, items in result.items():
            lines.append(f"## {grp}")
            if isinstance(items, list) and items:
                for item in items:
                    lines.append(_hold_row(item) if isinstance(item, dict) else f"- {_fmt_scalar(item)}")
            else:
                lines.append("_none_")
        return lines
    return [f"# {cmd}: {_fmt_scalar(result)}"]


def _render_connected(result: Any, env: dict[str, Any]) -> list[str]:
    lines = ["# connected"]
    if isinstance(result, dict):
        desks = result.get("desks") or result.get("connected")
        if isinstance(desks, list):
            names = [str(d.get("desk") or d) if isinstance(d, dict) else str(d) for d in desks]
            lines.append(f"- desks ({len(names)}): {', '.join(names) if names else 'none'}")
        doings = result.get("doings") or result.get("runs")
        if isinstance(doings, list):
            lines.append(f"## doings ({len(doings)})")
            if not doings:
                lines.append("_none_")
            for d in doings:
                if isinstance(d, dict):
                    wid = d.get("id") or d.get("watch_id") or "?"
                    desk = d.get("desk") or "?"
                    state = d.get("status") or d.get("state") or ""
                    cmd_s = _one_line(d.get("cmd") or d.get("command") or "", 80)
                    st = f" [{state}]" if state else ""
                    lines.append(f"- **#{wid}** `{desk}`{st}: {cmd_s}")
                else:
                    lines.append(f"- {_fmt_scalar(d)}")
        extra = {k: v for k, v in result.items() if k not in ("desks", "connected", "doings", "runs")}
        if extra:
            lines.extend(_render_dict_bullets(extra))
    elif isinstance(result, list):
        for item in result:
            lines.append(f"- {_fmt_scalar(item)}")
    else:
        lines.append(_fmt_scalar(result))
    return lines


def _score_row(item: dict[str, Any]) -> str:
    roster = item.get("roster") or item.get("roster_id") or ""
    name = item.get("name") or "?"
    slug = f"{roster}/{name}" if roster else name
    latest = item.get("latest")
    parts: list[str] = []
    if latest is not None:
        parts.append(f"latest={latest}")
    for k in ("target", "gap", "trend", "unit"):
        v = item.get(k)
        if v is not None and v != "":
            parts.append(f"{k}={v}")
    detail = ", ".join(parts) if parts else _fmt_scalar(item)
    return f"- **{slug}**: {detail}"


def _render_score(result: Any, env: dict[str, Any]) -> list[str]:
    if isinstance(result, list):
        lines = [f"# scores ({len(result)})"]
        if not result:
            lines.append("_none_")
        for item in result:
            lines.append(_score_row(item) if isinstance(item, dict) else f"- {_fmt_scalar(item)}")
        return lines
    if isinstance(result, dict):
        if "name" in result or "latest" in result:
            return ["# score", _score_row(result)]
        return ["# score", *_render_dict_bullets(result)]
    return [f"# score: {_fmt_scalar(result)}"]


def _render_mail_action(result: Any, env: dict[str, Any], cmd: str) -> list[str]:
    if isinstance(result, dict):
        if cmd in ("send", "reply"):
            mid = result.get("id") or result.get("mail_id")
            room = result.get("room")
            to = result.get("to") or result.get("desks")
            parts = [f"{cmd} **#{mid}**" if mid is not None else cmd]
            if room:
                parts.append(f"room:{room}")
            if to:
                parts.append(f"to:{_fmt_scalar(to)}")
            if result.get("marked"):
                parts.append(f"marked:{_fmt_scalar(result['marked'])}")
            return [" ".join(parts)]
        if cmd == "mark":
            marked = result.get("marked") or result.get("ids")
            if isinstance(marked, list):
                return ["marked: " + (", ".join(f"#{x}" for x in marked) if marked else "none")]
        return [f"**{cmd}**: {_fmt_scalar(result)}"]
    return [f"**{cmd}**: {_fmt_scalar(result)}"]


def _render_todo_action(result: Any, env: dict[str, Any], cmd: str) -> list[str]:
    if isinstance(result, dict):
        cid = result.get("id")
        roster = result.get("roster_id") or result.get("roster") or ""
        need = result.get("need_id") or result.get("need") or ""
        slug = f"{roster}/{need}" if roster and need else (need or roster or "")
        head = f"**{cmd}**"
        if cid is not None:
            head += f" #{cid}"
        if slug:
            head += f" `{slug}`"
        if result.get("status"):
            head += f" [{result['status']}]"
        meta: list[str] = []
        for k in ("volunteer", "eta", "progress"):
            if result.get(k):
                meta.append(f"{k}={result[k]}")
        lbl = _fmt_labels(result.get("labels"))
        if lbl:
            meta.append(f"labels={lbl}")
        if meta:
            head += f" ({', '.join(meta)})"
        return [head]
    return [f"**{cmd}**: {_fmt_scalar(result)}"]


def _render_member(result: Any, env: dict[str, Any]) -> list[str]:
    if isinstance(result, list):
        lines = [f"# rosters ({len(result)})"]
        if not result:
            lines.append("_none_")
        for item in result:
            if isinstance(item, dict):
                name = item.get("roster") or item.get("roster_id") or item.get("name") or "?"
                cnt = item.get("members") if item.get("members") is not None else item.get("count")
                cnt_s = f" ({cnt} members)" if cnt is not None else ""
                lines.append(f"- **{name}**{cnt_s}")
            else:
                lines.append(f"- {item}")
        return lines
    return [f"# member: {_fmt_scalar(result)}"]


def _render_trail(result: Any, env: dict[str, Any]) -> list[str]:
    if isinstance(result, dict):
        from agent_coord.helpers.trail_text import render

        return [render(result)]
    return [f"# trail: {_fmt_scalar(result)}"]


def _render_dict_bullets(d: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    for k, v in d.items():
        if v is None or v == "" or v == [] or v == {}:
            continue
        lines.append(f"- **{k}**: {_fmt_scalar(v)}")
    if not lines:
        lines.append("_ok_")
    return lines


def _render_generic(cmd: str, result: Any, env: dict[str, Any]) -> list[str]:
    title = cmd or "result"
    if isinstance(result, dict):
        return [f"# {title}", *_render_dict_bullets(result)]
    if isinstance(result, list):
        lines = [f"# {title} ({len(result)})"]
        if not result:
            lines.append("_empty_")
        for item in result:
            lines.append(f"- {_fmt_scalar(item)}")
        return lines
    return [f"**{title}**: {_fmt_scalar(result)}"]


def _append_footer(lines: list[str], env: dict[str, Any]) -> None:
    page = env.get("page")
    if isinstance(page, dict) and page:
        n = page.get("n", 1)
        of = page.get("of", 1)
        total = page.get("cards") if page.get("cards") is not None else (
            page.get("letters") if page.get("letters") is not None else (
                page.get("rooms") if page.get("rooms") is not None else page.get("total")
            )
        )
        nxt = page.get("next")
        parts = [f"page {n}/{of}"]
        if total is not None:
            parts.append(f"total:{total}")
        if nxt:
            parts.append(f"next: --page {nxt}")
        lines.append(f"_({'; '.join(parts)})_")
    rco = env.get("rco_hint")
    if isinstance(rco, dict) and rco:
        lines.append(f"rco_hint: {_fmt_scalar(rco)}")
    elif isinstance(rco, str) and rco.strip():
        lines.append(f"rco_hint: {rco.strip()}")
    if env.get("note"):
        lines.append(f"note: {env['note']}")
    if env.get("older"):
        lines.append(f"older: {env['older']}")
    warnings = env.get("label_warnings")
    if isinstance(warnings, list) and warnings:
        lines.append("warnings: " + "; ".join(str(w) for w in warnings))
    sync = env.get("sync")
    if isinstance(sync, list) and sync:
        lines.append(f"sync ({len(sync)}):")
        for item in sync[:10]:
            lines.append(f"- {_fmt_scalar(item)}")
        if len(sync) > 10:
            lines.append(f"- +{len(sync) - 10} more")


_TODO_ACTIONS = frozenset(
    {
        "claim",
        "unclaim",
        "assign",
        "pass",
        "park",
        "unpark",
        "create",
        "rename",
        "retire",
        "reclaim",
        "delete",
        "restore",
        "purge",
    }
)


def render_markdown(cmd: str, obj: Any, *, args: Any = None) -> str:
    """Render a mill CLI result object or envelope as compact ASCII markdown."""
    cmd_name = (cmd or "").strip().lower()
    env: dict[str, Any] = obj if isinstance(obj, dict) else {}
    has_envelope = isinstance(obj, dict) and "result" in obj
    result = obj["result"] if has_envelope else obj

    if (
        isinstance(obj, dict)
        and (obj.get("ok") is False or obj.get("error") or obj.get("refusal"))
        and cmd_name not in ("hold", "drop")
    ):
        return _render_error(obj)

    if cmd_name == "inbox":
        lines = _render_inbox(result, env)
    elif cmd_name == "mail-thread":
        lines = _render_mail_thread(result, env)
    elif cmd_name == "rooms":
        lines = _render_rooms(result, env)
    elif cmd_name == "todo":
        lines = _render_todo(result, env)
    elif cmd_name == "glance":
        lines = _render_glance(result, env)
    elif cmd_name in ("hold", "drop"):
        lines = _render_hold(result, env, cmd_name)
    elif cmd_name == "connected":
        lines = _render_connected(result, env)
    elif cmd_name == "score":
        lines = _render_score(result, env)
    elif cmd_name in ("send", "reply", "mark", "replace-body"):
        lines = _render_mail_action(result, env, cmd_name)
    elif cmd_name in _TODO_ACTIONS:
        lines = _render_todo_action(result, env, cmd_name)
    elif cmd_name == "member":
        lines = _render_member(result, env)
    elif cmd_name == "trail":
        lines = _render_trail(result, env)
    else:
        lines = _render_generic(cmd_name, result, env)

    if isinstance(obj, dict):
        _append_footer(lines, env)
    return "\n".join(lines)
