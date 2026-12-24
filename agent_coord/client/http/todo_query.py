# -*- coding: utf-8 -*-
"""todo multi-roster reads and client-side --find matching."""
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


def _todo_rosters(args: Any, body: dict) -> list[str] | None:
    """Rosters a plain `mill todo` reads: yours, or every live roster with --all. None = no change."""
    if str(getattr(args, "cmd", "") or "") != "todo":
        return None
    if str(getattr(args, "project", "") or "").strip() or str(getattr(args, "need", "") or "").strip():
        return None
    owner = body.get("owner")
    try:
        if bool(getattr(args, "all", False)):
            got = _http.mill_http_call({"verb": "project", "cmd": "project", "project": "Office", "for": "connect", "owner": owner})
            res = got.get("result") if isinstance(got, dict) else None
            names = list((res or {}).get("projects") or []) if isinstance(res, dict) else []
        else:
            got = _http.mill_http_call({"verb": "member", "cmd": "member", "owner": owner})
            res = got.get("result") if isinstance(got, dict) else None
            names = [str(r.get("slot") or "") for r in (res or []) if isinstance(r, dict) and r.get("slot")]
    except CoordError:
        return None
    seen: list[str] = []
    for n in names:
        if n and n not in seen:
            seen.append(n)
    return seen or None

TODO_ROSTERS_PER_READ = 200  # matches the wall's TODO_ROSTERS_MAX

def _todo_call(args: Any, body: dict) -> Any:
    """Plain `mill todo`: your rosters in one read (--all = every roster).

    The wall answers {"cards": [...]} (0.7.4+). More than TODO_ROSTERS_PER_READ
    rosters are read in chunks of that size. A refused read is returned as is;
    any other answer shape is an error (alpha: no per-roster fallback).
    """
    rosters = _http._todo_rosters(args, body)
    if rosters is None:
        return _http.mill_http_call(body)
    rows: list = []
    last: Any = {"ok": True}
    for at in range(0, len(rosters), _http.TODO_ROSTERS_PER_READ):
        part = list(rosters[at : at + _http.TODO_ROSTERS_PER_READ])
        last = _http.mill_http_call({**body, "project": part[0], "rosters": part})
        if not isinstance(last, dict) or last.get("ok") is not True:
            return last
        res = last.get("result")
        if not isinstance(res, dict) or not isinstance(res.get("cards"), list):
            raise CoordError("todo: the wall did not answer {cards} for a roster read; update the wall to 0.7.4 or later")
        rows.extend(res["cards"])
    out = dict(last) if isinstance(last, dict) else {"ok": True}
    out["ok"] = True
    out["result"] = rows
    if bool(getattr(args, "all", False)):
        out["note"] = "every roster (%d)" % len(rosters)
    else:
        out["note"] = "your rosters only (%s); mill todo --all lists every roster" % ", ".join(rosters)
    return out

def todo_find_text(args: Any) -> str:
    """todo --find TEXT, checked up front: 1..64 chars, not blank (#274)."""
    raw = getattr(args, "find", "")
    if raw is None or str(getattr(args, "cmd", "") or "") != "todo":
        return ""
    text = str(raw)
    if text == "":
        return ""
    text = text.strip()
    if not text or len(text) > 64:
        raise CoordError("todo --find: TEXT is 1..64 characters")
    return text

FIND_SNIPPET = 120

# Lower rank lists first: a need-name hit, then the roster, then the body (#818: cards have no title).
_FIND_RANK = (("need_id", 0, "need"), ("project_id", 1, "roster"), ("detail", 2, "detail"))

def _find_snippet(text: str, needle: str) -> str:
    """A short one-line piece of text around the first hit (or its head)."""
    flat = " ".join(str(text or "").split())
    if not flat:
        return ""
    at = flat.lower().find(needle)
    if at < 0 or len(flat) <= _http.FIND_SNIPPET:
        lo = 0
    else:
        lo = max(0, min(at - _http.FIND_SNIPPET // 3, len(flat) - _http.FIND_SNIPPET))
    piece = flat[lo : lo + _http.FIND_SNIPPET]
    return ("..." if lo else "") + piece + ("..." if lo + _http.FIND_SNIPPET < len(flat) else "")

def _find_card(r: dict, needle: str, match: str) -> dict:
    """The card as --find prints it: the body becomes a short snippet (ux12)."""
    out = {k: v for k, v in r.items() if k not in ("detail", "progress")}
    out["match"] = match
    out["snippet"] = _http._find_snippet(str(r.get("detail") or ""), needle)
    return out

def _todo_find(row: Any, text: str, *, have_done: bool = False, have_all: bool = False) -> Any:
    """Keep the cards whose need, roster or detail holds text (any case).

    Need-name hits list first, then roster, then body-only hits; each
    card carries a short snippet instead of its whole body (ux12).
    An empty match names only widen flags not already on the command (#649).
    """
    if not text or not isinstance(row, dict) or not isinstance(row.get("result"), list):
        return row
    needle = text.lower()
    ranked: list[tuple[int, int, dict]] = []
    for i, r in enumerate(row["result"]):
        if not isinstance(r, dict):
            continue
        for key, rank, match in _http._FIND_RANK:
            if needle in str(r.get(key) or "").lower():
                ranked.append((rank, i, _http._find_card(r, needle, match)))
                break
    ranked.sort(key=lambda t: (t[0], t[1]))
    keep = [c for _, _, c in ranked]
    out = dict(row)
    out["result"] = keep
    note = f"{len(keep)} card(s) match {text!r}"
    if not keep:
        tips = []
        if not have_all:
            tips.append("--all for every roster")
        if not have_done:
            tips.append("--done for finished cards")
        if tips:
            note += "; add " + ", ".join(tips)
    out["note"] = note
    return out

def _said_command(row: Any, said: str) -> Any:
    """watch/unwatch ride add/remove; the reply and refusal name the typed command (ux12)."""
    if said not in ("watch", "unwatch") or not isinstance(row, dict):
        return row
    rpc = "add" if said == "watch" else "remove"
    out = dict(row)
    res = out.get("result")
    if isinstance(res, dict) and res.get("verb") == rpc:
        out["result"] = {**res, "verb": said}
    elif out.get("verb") == rpc:
        out["verb"] = said
    err = out.get("error")
    if isinstance(err, str) and err.startswith(rpc + ":"):
        out["error"] = said + err[len(rpc):]
    return out
