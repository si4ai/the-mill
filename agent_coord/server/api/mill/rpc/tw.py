# -*- coding: utf-8 -*-
"""tw reports and the doing history: tw.event, tw.reconcile, and the `connected
--history` page.
"""
from __future__ import annotations

import re
from typing import Any

from agent_coord.const import (
    CONST_DESK,
)
from agent_coord.helpers.errors import CoordError
from agent_coord.server.book import Book

import agent_coord.server.api.mill.rpc as _rpc
from .rosters import _stored

def _doing_history(c: Book, body: dict[str, Any], desk: str, on: tuple[str, int] | None = None) -> dict[str, Any]:
    """`mill connected --history`: past doing entries, newest first, 50 a page.
    on keeps one item's entries (the Wall's card trail, GET /api/v1/doing/history?on=)."""
    from datetime import datetime

    from agent_coord.server.records import doing as rec_doing

    since_raw = str(body.get("since") or "").strip()
    since = None
    if since_raw:
        try:
            since = datetime.fromisoformat(since_raw.replace("T", " "))
        except ValueError:
            raise CoordError(
                f"connected --since: {since_raw[:40]} is not a date; say 2026-10-22 or '2026-10-22 18:00' (office clock)"
            ) from None
    page = _doing_page(body.get("page")) or 1
    # #1233: a --label history read fetches one wide page, then keeps matches only.
    wide = int(body.get("_label_hist_size") or 0)
    size = wide if 0 < wide <= 5000 else DOING_PAGE
    fetch = 1 if wide else page
    rows = rec_doing.history(c._cn, desk, since.isoformat(sep=" ") if since else None, fetch, size,
                             on[0] if on else "", on[1] if on else None)
    total = int(rows[0].get("total") or 0) if rows else 0
    if not rows and page > 1:
        raise CoordError(f"connected --history --page {page}: past the last page")
    of = max(1, -(-total // size))
    block: dict[str, Any] = {"n": page, "of": of, "size": size, "entries": total}
    if page < of:
        block["next"] = f"--page {page + 1}"
    # Card 1502: a tw run's own fields, from its transitions (the row's text column is never written by tw).
    own = rec_doing.history_fields(
        c._cn, [int(r["id"]) for r in rows if str(r.get("src") or "doing") == "doing"])
    entries = []
    for r in rows:
        # Card 1207: a doing entry is a tw run (src doing); it ended at its terminal transition (finished,
        # failed, stale or cleared). A move on an item's trail is a transition row (src transition) with its
        # act; the card's evidence (todo.meta.evidence) rides on its newest ship or done move.
        src = str(r.get("src") or "doing")
        how = r.get("ended_by") if src == "doing" else None
        entry = {
            "id": int(r["id"]),
            "src": src,
            "desk": _stored(r.get("desk") or ""),
            "at": str(r.get("created") or "")[:19],
            "text": str(r.get("text") or ""),
            "on": _rpc._item(r.get("on_type"), r.get("on_id")),
            "roster": _stored(r.get("roster") or ""),
        }
        if src == "transition":
            entry["act"] = str(r.get("act") or "")
        else:
            entry["ended"] = how is not None
            entry["ended_by"] = how
            fields = own.get(int(r["id"]))
            if fields:
                entry["text"] = str(fields["command"] or entry["text"])
                for name in ("watch_id", "command", "card", "pr", "start", "end", "duration_ms", "exit_code",
                             "cause", "bytes_in", "bytes_out", "parent_watch_id", "version", "session",
                             "capped", "shown_bytes", "cap_bytes"):
                    entry[name] = fields[name]
        if r.get("evidence"):
            entry["evidence"] = str(r["evidence"])
        entries.append(entry)
    return {"history": entries, "page": block}


DOING_PAGE = 50

# 50 a page: five million entries. The book's offset, (page - 1) * 50, is an INT.
DOING_PAGE_MAX = 100000


def _doing_page(raw: Any) -> int:
    """The --history page: 0 when not given (None, "", or the CLI's 0), else an
    int or a string of ASCII digits from 1 to DOING_PAGE_MAX. Anything else
    (a bool, a float, "²" or "１" that str.isdigit() takes, a sign, an
    overflow) is refused, so no page ever reaches the book out of range."""
    if raw is None or raw == "" or (type(raw) is int and raw == 0):
        return 0
    n = -1
    if type(raw) is int:
        n = raw
    elif isinstance(raw, str) and raw.isascii() and raw.isdigit() and len(raw) <= 6:
        n = int(raw)
    if not 1 <= n <= DOING_PAGE_MAX:
        raise CoordError(f"connected --page: N is 1 to {DOING_PAGE_MAX}")
    return n


# Card 1207 (the owner, 2026-11-13): a command changes only its own type, and doing is written only by tw.
# The --doing and --waiting-on keys are gone; a body that still carries one is refused before anything runs.
_GONE_DOING_KEYS = ("doing", "waiting_on")


def _refuse_gone_doing_keys(command: str, body: dict[str, Any]) -> None:
    if command in ("join", "invite-seat"):
        return
    for key in _GONE_DOING_KEYS:
        raw = body.get(key)
        if raw is not None and str(raw).strip():
            flag = "--" + key.replace("_", "-")
            raise CoordError(f"{command}: {flag} is gone (card 1207: doing is written only by tw); nothing was changed")


# Card 970: local-only tw.event keys, dropped before building stored/hopped meta.
_TW_EVENT_PRIVACY = ("argv", "title", "pattern", "stdout", "stderr", "log", "sample", "pid")

# Card 1289: the largest count JSON readers keep exact (2**53 - 1).
_TW_COUNT_MAX = 2**53 - 1


def _tw_exit_errors(c: Book, desk: str, watch_id: str) -> dict | None:
    from agent_coord.server.records import doing_errors
    from agent_coord.server.records.name import bare

    if not watch_id:
        return None
    try:
        cur = c._cn.cursor()
        try:
            cur.execute(
                "SELECT activity_id, desk_id FROM transition WHERE activity_type = 'doing' AND join_key = %s"
                " ORDER BY id LIMIT 1",
                (f"task:{bare(desk, CONST_DESK)}:{watch_id}",),
            )
            row = cur.fetchone()
        finally:
            cur.close()
        if not row:
            return None
        return doing_errors.exit_count(c._cn, int(row[1]), int(row[0]))
    except Exception:
        return None


# Card 1321: the lease token shape a tw start may store (wake/lease_gate.py makes 12 hex).
_TW_LEASE_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")


def _tw_wake_link(c: Book, desk: str, raw: Any) -> dict[str, Any] | None:
    """{lease, wake_id when the book rang it} for a start, or None to drop the key.

    A token of another desk's wake is dropped. A token the book has no ring for (its
    ring write is instrumentation and may be missing) keeps the token without a wake id.
    """
    from agent_coord.server import mail_activity as ma
    from agent_coord.server import wake_lease

    if not isinstance(raw, str) or not _TW_LEASE_RE.fullmatch(raw):
        return None
    try:
        ring = wake_lease.ring_row(c._cn, raw)
        if ring is None:
            return {"lease": raw}
        if int(ring["desk_id"]) != int(ma.desk_id_for(c._cn, desk) or 0):
            return None
        return {"lease": raw, "wake_id": int(ring["wake_id"])}
    except Exception:
        return {"lease": raw}


def _h_tw_event(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    """Card 970: accept metadata, persist task edges and use the shared wake path."""
    import re

    from agent_coord.server import wake
    from agent_coord.server.records import doing
    from agent_coord.server.records.db import after_commit, in_request_tx, request_tx
    from agent_coord.server.records.name import bare

    privacy = _TW_EVENT_PRIVACY
    clean = {k: v for k, v in body.items() if k not in privacy}
    raw = clean.get("watch_id")
    wid = "" if raw is None or isinstance(raw, bool) else str(raw).strip()
    if not wid:
        raise CoordError("tw.event: watch_id required")
    if not owner:
        raise CoordError("tw.event: owner required")
    desk = bare(owner, CONST_DESK)
    key = f"task:{desk}:{wid}"
    if not key.isascii() or len(key) > 96:
        raise CoordError("tw.event: task key must be ascii and at most 96 characters")
    kind = clean.get("kind")
    if kind not in ("start", "stall", "resume", "exit", "crash", "match", "overflow", "retry"):
        raise CoordError("tw.event: unknown kind")
    meta: dict[str, Any] = {"watch_id": wid, "desk": desk, "kind": kind}
    if kind == "start" and clean.get("parent_watch_id") not in (None, ""):
        # Card 1239: only a start stores the nesting parent. Other hops ignore the field.
        meta["parent_watch_id"] = doing.parent_watch_id(clean.get("parent_watch_id"), wid)
    card = clean.get("card")
    if isinstance(card, int) and not isinstance(card, bool) and card > 0:
        meta["card"] = card
    # Card 1289: the PR rides the start; the byte counts ride the terminal hop. Integers only.
    # A bad value drops that key and the event is still stored: a refusal would block the head of
    # tw's hop queue. The dropped key names go in meta "dropped" so the loss stays visible.
    dropped = []
    # Card 1303: the command word rides the start only (no argument, path or value); same drop rule.
    cmd = clean.get("cmd_word", clean.get("cmd"))  # card 1523: cmd_word on the wire; cmd for a direct caller
    if cmd is not None and kind == "start":
        from agent_coord.server.records import doing_errors

        if isinstance(cmd, str) and doing_errors.CMD_RE.fullmatch(cmd):
            meta["cmd"] = cmd
        else:
            dropped.append("cmd")
    # Card 1321: a woken run's start carries its wake lease (MILL_LEASE); a run started by hand
    # carries none and stores none. Same drop rule. wake_lease is not the lease key: no renewal.
    lease = clean.get("wake_lease")
    if lease is not None and kind == "start":
        link = _tw_wake_link(c, desk, lease)
        if link:
            meta.update(link)
        else:
            dropped.append("wake_lease")
    for name, kinds, low in (("pr", ("start",), 1), ("bytes_in", ("exit", "crash"), 0),
                             ("bytes_out", ("exit", "crash"), 0)):
        val = clean.get(name)
        if val is None or kind not in kinds:
            continue
        if not isinstance(val, int) or isinstance(val, bool) or not low <= val <= _TW_COUNT_MAX:
            dropped.append(name)
            continue
        meta[name] = val
    # Card 1502: the run's one record rides its end hop. Same drop rule. Command word only (card 1303).
    record = clean.get("record")
    if record is not None and kind in ("exit", "crash"):
        from agent_coord.helpers import tw_record

        got_rec = tw_record.clean(record)
        if got_rec is not None and got_rec["watch_id"] == wid:
            got_rec["desk"] = desk
            meta["rec"] = got_rec
        else:
            dropped.append("record")
    # Card 1322: a self-reported token or usage figure rides the terminal hop, top level
    # (tokens or tokens_na) or inside the run record. Same drop rule. Missing stays missing.
    tokens = clean.get("tokens")
    tokens_na = clean.get("tokens_na")
    if tokens is None and tokens_na is None and isinstance(meta.get("rec"), dict):
        tokens = meta["rec"].get("tokens")
        tokens_na = meta["rec"].get("tokens_na")
    if kind in ("exit", "crash"):
        if tokens is not None:
            if isinstance(tokens, int) and not isinstance(tokens, bool) and 0 <= tokens <= _TW_COUNT_MAX:
                meta["tokens"] = tokens
            else:
                dropped.append("tokens")
        elif tokens_na is not None:
            if isinstance(tokens_na, str) and re.fullmatch(r"[a-z][a-z0-9_]{0,31}", tokens_na):
                meta["tokens_na"] = tokens_na
            else:
                dropped.append("tokens_na")
    if dropped:
        meta["dropped"] = dropped
    cause = clean.get("cause")
    if cause is not None:
        if not isinstance(cause, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,31}", cause):
            raise CoordError("tw.event: cause must be a token")
        meta["cause"] = cause
    code = clean.get("exit_code")
    if code is not None:
        if not isinstance(code, int) or isinstance(code, bool):
            raise CoordError("tw.event: exit_code must be an integer")
        meta["exit_code"] = code
    ts_ms = clean.get("ts_ms")
    if ts_ms is not None:
        # Card 1090: tw's own clock (epoch ms) at the event; dwell uses it, not host receive time.
        if not isinstance(ts_ms, int) or isinstance(ts_ms, bool) or ts_ms < 0:
            raise CoordError("tw.event: ts_ms must be a non-negative integer")
        meta["ts_ms"] = ts_ms
    counts = clean.get("counts")
    if counts is not None:
        if not isinstance(counts, dict) or any(
            not isinstance(k, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,31}", k)
            or k in privacy or not isinstance(v, int) or isinstance(v, bool) or v < 0
            for k, v in counts.items()
        ):
            raise CoordError("tw.event: counts must contain numeric counters only")
        meta["counts"] = counts

    def run():
        done = doing.task_event(c._cn, desk, meta, outcome=str(clean.get("outcome") or ""))
        if done == "cap":
            # Step 4: the only ok:false reply; no row, no transition, no wake.
            return {"ok": False, "code": "cap", "msg": doing.cap_hint(c._cn, desk)}
        if (clean.get("wake") is not False and kind in ("stall", "match", "exit", "crash")
                and done != "noop"):
            ring = {k: v for k, v in meta.items() if k != "rec"}
            after_commit(c._cn, lambda: wake.post_desk(c._cn, desk, ring))
        reply = {"ok": True, **{k: v for k, v in meta.items() if k != "rec"}}
        if kind in ("exit", "crash") and done != "noop":
            # Card 1303: how often this desk hit the same error kind in its last N runs; tw prints it
            # when count is above 1. A read; a failure here never costs the stored event.
            errors = _tw_exit_errors(c, desk, str(meta.get("watch_id") or ""))
            if errors:
                reply["errors"] = errors
        return reply

    return run() if in_request_tx(c._cn) else request_tx(c._cn, run)


def _h_tw_reconcile(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    """Card 1090: connect reports its live watch ids on start; the host closes
    the calling desk's other live task rows as crashed (cause reconcile)."""
    from agent_coord.server.records import doing
    from agent_coord.server.records.db import in_request_tx, request_tx
    from agent_coord.server.records.name import bare

    if not owner:
        raise CoordError("tw.reconcile: owner required")
    raw = body.get("live")
    if not isinstance(raw, list):
        raise CoordError("tw.reconcile: live must be a list of watch ids (an empty list closes all)")
    if len(raw) > doing.RECONCILE_MAX:
        raise CoordError(f"tw.reconcile: at most {doing.RECONCILE_MAX} watch ids")
    ids: list[str] = []
    for w in raw:
        if not isinstance(w, str) or not w.strip() or not w.isascii() or len(w) > 64:
            raise CoordError("tw.reconcile: each watch id must be a non-empty ascii string")
        ids.append(w.strip())
    desk = bare(owner, CONST_DESK)

    def run():
        return {"ok": True, "desk": desk, **doing.reconcile_tasks(c._cn, desk, ids)}

    return run() if in_request_tx(c._cn) else request_tx(c._cn, run)
