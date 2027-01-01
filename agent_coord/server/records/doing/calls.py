"""watch ID normalization, call opening, and call step recording."""

from __future__ import annotations

from typing import Any

from agent_coord.const import CONST_DESK
from agent_coord.helpers import tw_record

import agent_coord.server.records.doing as _doing
from ..db import call, rows_done


# Card 1223 part B: a mill call a run's descendant made through tw's per-run endpoint. tw stamps the run's
# watch id on the call; the office keeps one tw_call row (same state in and out) on that run's doing row.
# The row's meta is the watch id, the command word and ok, plus err (refused or error) on a failure.
CALL_WATCH_MAX = 64

RUN_CALLS_SHOWN = 200

_LIVE = ("active", "waiting")

def call_watch_id(raw: Any) -> str:
    """The watch id a forwarded call carries, or a refusal (it never reaches the command)."""
    import re

    from agent_coord.helpers.errors import CoordError

    wid = "" if raw is None or isinstance(raw, bool) else str(raw).strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,%d}" % _doing.CALL_WATCH_MAX, wid):
        raise CoordError("tw run: the watch id on this call is not a tw watch id; nothing was changed")
    return wid

def parent_watch_id(raw: Any, wid: str) -> str:
    """The parent a nested start names. A start that omits the field has no parent link."""
    import re

    from agent_coord.helpers.errors import CoordError

    if isinstance(raw, bool) or not isinstance(raw, str):
        raise CoordError("tw.event: parent_watch_id must be a watch id")
    parent = raw.strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,%d}" % _doing.CALL_WATCH_MAX, parent):
        raise CoordError("tw.event: parent_watch_id must be a watch id")
    if parent == wid:
        raise CoordError("tw.event: parent_watch_id must name another run")
    return parent

def open_call(cn, desk: str, wid: str) -> None:
    """Inside the caller's request tx, before the command runs: the call's run must be live.

    A run tw has not reported yet starts here (the hop that names it can land after its first child's
    call); tw's own start then is a repeat. An ended run, or a start past the task cap, refuses.
    """
    from agent_coord.helpers.errors import CoordError
    from agent_coord.server.records.name import bare

    desk = bare(desk, CONST_DESK)
    row = _doing.call(cn, "mill_doing_task", [desk, f"task:{desk}:{wid}", None, 0])[0]
    if row["id"] is None:
        done = _doing.task_event(cn, desk, {"watch_id": wid, "desk": desk, "kind": "start", "cause": "call"})
        if done == "cap":
            raise CoordError(_doing.cap_hint(cn, desk) + "; nothing was changed")
        return
    if str(row["state"]) not in _doing._LIVE:
        raise CoordError(f"tw run {wid} has ended ({row['state']}); nothing was changed")

def note_call(cn, desk: str, wid: str, verb: str, ok: bool, err: str = "") -> str:
    """Inside the caller's request tx, after the command: one tw_call row on the live run.

    Returns "wrote", or "ended" when the run ended while the command ran (nothing written).
    """
    from agent_coord.server import transition as tr
    from agent_coord.server.records.name import bare

    desk = bare(desk, CONST_DESK)
    key = f"task:{desk}:{wid}"
    row = _doing.call(cn, "mill_doing_task", [desk, key, None, 0])[0]
    if row["id"] is None or str(row["state"]) not in _doing._LIVE:
        return "ended"
    meta: dict[str, Any] = {"watch_id": wid, "verb": str(verb)[:32], "ok": bool(ok)}
    if not ok:
        meta["err"] = err if err in ("refused", "error") else "error"
    state = tr.State(row["state"])
    tr.put(cn, activity_type=tr.ActivityType.doing, activity_id=row["id"], from_state=state,
           to_state=state, reason=tr.Reason.tw_call, desk_id=row["desk_id"], join_key=key, meta=meta)
    return "wrote"

def _meta_obj(raw: Any) -> dict[str, Any]:
    import json

    if isinstance(raw, dict):
        return raw
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "replace")
    if not raw:
        return {}
    try:
        loaded = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return loaded if isinstance(loaded, dict) else {}

def _watch_from_join(desk: str, join_key: Any) -> str | None:
    prefix = f"task:{desk}:"
    key = "" if join_key is None else str(join_key)
    if not key.startswith(prefix):
        return None
    wid = key[len(prefix):]
    return wid or None

# Start keys a repeated start may add to the one tw_start (cards 1239, 1289, 1303 and 1321).
_START_KEYS = ("parent_watch_id", "card", "pr", "cmd", "lease", "wake_id", "ts_ms")  # ts_ms: card 1502

def _attach_start(cn, doing_id: int, meta: dict[str, Any]) -> None:
    """A later start is still one tw_start. Keep a parent, card or pr the first row did not have."""
    import json

    extra = {k: meta[k] for k in _doing._START_KEYS if meta.get(k)}
    if not extra:
        return
    cur = cn.cursor(dictionary=True)
    try:
        cur.execute(
            "SELECT id, at, desk_id, meta FROM transition"
            " WHERE activity_type='doing' AND activity_id=%s AND reason='tw_start'"
            " ORDER BY id LIMIT 1 FOR UPDATE",
            (int(doing_id),),
        )
        start = cur.fetchone()
        if not start:
            return
        existing = _doing._meta_obj(start.get("meta"))
        missing = {k: v for k, v in extra.items() if not existing.get(k)}
        if not missing:
            return
        existing.update(missing)
        cur.execute(
            "UPDATE transition SET meta=%s WHERE id=%s",
            (json.dumps(existing), int(start["id"])),
        )
    finally:
        cur.close()
    from . import daily_buckets

    if "card" in missing or "pr" in missing:
        try:
            daily_buckets.record_run_start(
                cn, start["at"], card=missing.get("card"), pr=missing.get("pr"),
            )
        except Exception:
            pass
    if isinstance(missing.get("lease"), str) and missing["lease"]:
        try:
            daily_buckets.record_wake_start(cn, int(start["desk_id"]), start["at"], missing["lease"])
        except Exception:
            pass

def _stored_parent(meta: dict[str, Any], wid: str) -> str | None:
    raw = meta.get("parent_watch_id")
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "replace")
    if not isinstance(raw, str):
        return None
    parent = raw.strip()
    if not parent or parent == wid:
        return None
    return parent
