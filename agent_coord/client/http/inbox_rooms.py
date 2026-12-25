# -*- coding: utf-8 -*-
"""local inbox room-pointer cache and room summary formatting."""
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


def _unwrap_cli_raw(row: Any) -> Any:
    """Old mill_ws_call unwrap: lean result; attach sync only when non-empty."""
    if not (isinstance(row, dict) and row.get("ok") is True and "result" in row):
        return row
    result = row.get("result")
    sync = row.get("sync") if isinstance(row.get("sync"), list) else list(row.get("sync") or [])
    if sync and isinstance(result, dict):
        out = dict(result)
        out["sync"] = sync
        return out
    if sync:
        return {"result": result, "sync": sync}
    return result

def inbox_room_pointers(result: Any) -> list[dict[str, Any]]:
    """One catch-up pointer per room (TREE) seen in an inbox page (#79, #153).

    catch_up names the newest letter on this page. mail-thread of that id
    reads the branch. Whole-room catch-up stays mail-thread with --room.
    Read only: no mark-read change, no extra host call.
    """
    if not isinstance(result, list):
        return []
    seen: dict[int, dict[str, Any]] = {}
    for letter in result:
        if not isinstance(letter, dict):
            continue
        tree = str(letter.get("tree") or "").strip()
        try:
            root = int(letter.get("root_id") or 0)
        except (TypeError, ValueError):
            root = 0
        if not tree or root <= 0:
            continue
        try:
            mid = int(letter.get("id") or 0)
        except (TypeError, ValueError):
            mid = 0
        hit = seen.get(root)
        if hit is None:
            seen[root] = {
                "tree": tree,
                "root_id": root,
                "letters": 1,
                "_latest": mid,
            }
        else:
            hit["letters"] += 1
            if mid > int(hit.get("_latest") or 0):
                hit["_latest"] = mid
    out: list[dict[str, Any]] = []
    for key in sorted(seen):
        row = seen[key]
        latest = int(row.pop("_latest") or 0) or int(row["root_id"])
        row["catch_up"] = f"mill mail-thread {latest}"
        out.append(row)
    return out

def _room_desk(desk: str) -> str:
    """Bare desk name safe as a stash filename. Empty means do not touch disk."""
    who = str(desk or "").strip()
    if not who or len(who) > 64:
        return ""
    ok = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._-"
    if any(ch not in ok for ch in who):
        return ""
    return who

def inbox_rooms_file(desk: str) -> Path | None:
    """Per-desk room stash. None when desk is empty so tests do not write ~/.mill (#147)."""
    who = _http._room_desk(desk)
    if not who:
        return None
    return _http.mill_home() / "inbox-rooms" / f"{who}.json"

def load_inbox_rooms(desk: str) -> list[dict[str, Any]]:
    path = _http.inbox_rooms_file(desk)
    if path is None or not path.is_file():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return []
    if not isinstance(raw, list):
        return []
    return [row for row in raw if isinstance(row, dict)]

def save_inbox_rooms(desk: str, rooms: list[dict[str, Any]]) -> None:
    path = _http.inbox_rooms_file(desk)
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rooms, separators=(",", ":")), encoding="utf-8")

def merge_inbox_rooms(
    prior: list[dict[str, Any]], page: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Rooms on this page replace their row. Rooms absent from this page stay (#147)."""
    by_root: dict[int, dict[str, Any]] = {}
    for row in list(prior) + list(page):
        if not isinstance(row, dict):
            continue
        try:
            root = int(row.get("root_id") or 0)
        except (TypeError, ValueError):
            continue
        if root <= 0:
            continue
        try:
            letters = int(row.get("letters") or 0)
        except (TypeError, ValueError):
            letters = 0
        tree = str(row.get("tree") or "")
        catch = str(row.get("catch_up") or "").strip()
        if not catch:
            try:
                point = int(row.get("latest_id") or 0)
            except (TypeError, ValueError):
                point = 0
            catch = f"mill mail-thread {point or root}"
        by_root[root] = {
            "tree": tree,
            "root_id": root,
            "letters": letters,
            "catch_up": catch,
        }
    return [by_root[k] for k in sorted(by_root)]

UNNAMED_ROOM = re.compile(r"^[0-9a-f]{10}$", re.I)  # hidden plan name, 10 hex (tree.py)

def inbox_rooms_summary(rooms: list[dict[str, Any]], page: list[dict[str, Any]]) -> str:
    """Card 1612: one deterministic line for the rooms the inbox stash keeps.

    Counts every stashed room, named rooms, unnamed hex threads, and how many
    of them have a letter on this inbox fetch. Points at the full lists.
    """
    total = len(rooms)
    unnamed = sum(1 for r in rooms if _http.UNNAMED_ROOM.fullmatch(str(r.get("tree") or "")))
    on_page = {r.get("root_id") for r in page if isinstance(r, dict)}
    here = sum(1 for r in rooms if r.get("root_id") in on_page)
    noun = "room" if total == 1 else "rooms"
    return (
        f"{total} {noun} ({total - unnamed} named, {unnamed} unnamed hex threads); "
        f"{here} on this inbox; list: mill rooms, or mill inbox --rooms for the full list"
    )
