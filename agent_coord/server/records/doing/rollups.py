"""run field extraction, run trees, and command/card/PR rollups."""

from __future__ import annotations

from typing import Any

from agent_coord.const import CONST_DESK
from agent_coord.helpers import tw_record

import agent_coord.server.records.doing as _doing
from ..db import call, rows_done


def _json_int(raw: Any) -> Any:
    """Card 1596: a JSON_UNQUOTE'd integer column comes back as text; make it an int (else as is)."""
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8", "replace")
    if isinstance(raw, str):
        try:
            return int(raw)
        except ValueError:
            return None
    return raw

def _int_or_none(raw: Any) -> int | None:
    return raw if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 0 else None

def run_fields(hops: list[dict[str, Any]]) -> dict[str, Any]:
    """Card 1502: a run's own fields, read from its transitions (tw_call rows are skipped).

    command is the card 1303 command word (the start's cmd, else the end record's). start_ms and end_ms are
    tw's own clock stamps (ts_ms) on the start and the first terminal hop; duration_ms is their difference,
    None when either is missing (a swept or reconciled run has no end stamp). version and session come from
    the end hop's record when tw sent one. Every field is None when the transitions hold nothing for it.
    """
    out: dict[str, Any] = {
        "command": None, "card": None, "pr": None, "start_ms": None, "end_ms": None, "duration_ms": None,
        "exit_code": None, "ended_by": None, "cause": None, "bytes_in": None, "bytes_out": None,
        "version": None, "session": None,
        # Card 1631: cap facts from the end hop's record; None for a run whose tw sent none.
        "capped": None, "shown_bytes": None, "cap_bytes": None,
    }
    seen_start = False
    for hop in hops:
        if hop["reason"] == "tw_call":
            continue
        meta = _doing._meta_obj(hop.get("meta"))
        if hop["reason"] == "tw_start" and not seen_start:
            seen_start = True
            cmd = meta.get("cmd")
            out["command"] = cmd if isinstance(cmd, str) and cmd else None
            out["card"] = _doing._int_or_none(meta.get("card"))
            out["pr"] = _doing._int_or_none(meta.get("pr"))
            out["start_ms"] = _doing._int_or_none(meta.get("ts_ms"))
        if str(hop["to_state"]) in _doing._TASK_TERMINAL and out["ended_by"] is None:
            out["ended_by"] = str(hop["to_state"])
            code = meta.get("exit_code")
            out["exit_code"] = code if isinstance(code, int) and not isinstance(code, bool) else None
            out["end_ms"] = _doing._int_or_none(meta.get("ts_ms"))
            out["bytes_in"] = _doing._int_or_none(meta.get("bytes_in"))
            out["bytes_out"] = _doing._int_or_none(meta.get("bytes_out"))
            cause = meta.get("cause")
            out["cause"] = cause if isinstance(cause, str) and cause else None
            rec = meta.get("rec")
            if isinstance(rec, dict):
                for key, field in (("version", "version"), ("session", "session")):
                    val = rec.get(key)
                    out[field] = val if isinstance(val, str) and val else None
                if out["command"] is None and isinstance(rec.get("command"), str):
                    out["command"] = rec["command"]
                if isinstance(rec.get("capped"), bool):
                    out["capped"] = rec["capped"]
                    out["shown_bytes"] = _doing._int_or_none(rec.get("shown_bytes"))
                    out["cap_bytes"] = _doing._int_or_none(rec.get("cap_bytes"))
    if out["start_ms"] is not None and out["end_ms"] is not None:
        out["duration_ms"] = max(0, out["end_ms"] - out["start_ms"])
    return out

def history_fields(cn, ids: list[int]) -> dict[int, dict[str, Any]]:
    """Card 1502: each listed doing row's own fields (run_fields), plus watch_id and parent_watch_id and
    ISO start and end, read from its transitions in one query. A row with no transition is absent."""
    if not ids:
        return {}
    marks = ",".join(["%s"] * len(ids))
    rows = _doing.rows_done(cn, f"""
        SELECT activity_id, join_key, reason, to_state, meta FROM transition
         WHERE activity_type = 'doing' AND activity_id IN ({marks}) ORDER BY id""", tuple(int(i) for i in ids))
    by_id: dict[int, list[dict[str, Any]]] = {}
    for row in rows:
        by_id.setdefault(int(row["activity_id"]), []).append(row)
    out: dict[int, dict[str, Any]] = {}
    for one, hops in by_id.items():
        got = _doing.run_fields(hops)
        wid = None
        parent = None
        for hop in hops:
            if wid is None:
                key = str(hop.get("join_key") or "")
                wid = key.split(":", 2)[-1] if key.startswith("task:") else None
            if hop["reason"] == "tw_start" and parent is None:
                parent = _doing._stored_parent(_doing._meta_obj(hop.get("meta")), wid or "")
        got["watch_id"] = wid
        got["parent_watch_id"] = parent
        got["start"] = tw_record.iso_ms(got["start_ms"]) if got["start_ms"] is not None else None
        got["end"] = tw_record.iso_ms(got["end_ms"]) if got["end_ms"] is not None else None
        out[one] = got
    return out

# Card 1502: tw time per command word. The word is the start hop's cmd (card 1303), else the end record's
# command (card 1523: runs from before the start carried it still score); the time is tw's own clock,
# the first terminal hop's ts_ms minus the start's. A run with no stamp on either side counts in neither column.
SCORE_VALUE_MAX = 64  # mill_score_upsert p_value is VARCHAR(64)

def command_rollup(cn, desk_id: int | None = None, card: int | None = None, days: int = 30,
                   limit: int = 20) -> list[dict[str, Any]]:
    """Per command word over the last DAYS days, longest total first: [{command, runs, ms}].

    desk_id keeps one desk; card keeps the runs started with that card. Read-only.
    """
    from . import daily_buckets

    if desk_id is not None and card is None and 1 <= int(days) <= daily_buckets.MAX_BUCKET_DAYS:
        return daily_buckets.read_command_rollup(cn, int(desk_id), days=int(days), limit=int(limit))

    from agent_coord.server.records.doing_errors import CMD_SQL

    where = ["s.activity_type = 'doing'", "s.to_state = 'active'", "s.reason = 'tw_start'",
             CMD_SQL + " IS NOT NULL",
             "JSON_TYPE(JSON_EXTRACT(s.meta, '$.ts_ms')) IN ('INTEGER', 'UNSIGNED INTEGER')",
             "JSON_TYPE(JSON_EXTRACT(e.meta, '$.ts_ms')) IN ('INTEGER', 'UNSIGNED INTEGER')",
             "s.at >= UTC_TIMESTAMP(6) - INTERVAL %s DAY"]
    args: list[Any] = [int(days)]
    if desk_id is not None:
        where.append("s.desk_id = %s")
        args.append(int(desk_id))
    if card is not None:
        where.append("JSON_EXTRACT(s.meta, '$.card') = %s")
        args.append(int(card))
    args.append(int(limit))
    cur = cn.cursor(dictionary=True)
    try:
        cur.execute(
            "SELECT " + CMD_SQL + " AS command, COUNT(*) AS runs,"
            " SUM(GREATEST(0, CAST(JSON_EXTRACT(e.meta, '$.ts_ms') AS SIGNED)"
            "  - CAST(JSON_EXTRACT(s.meta, '$.ts_ms') AS SIGNED))) AS ms"
            " FROM transition s JOIN transition e ON e.activity_type = 'doing' AND e.activity_id = s.activity_id"
            "  AND e.reason IN ('tw_finished', 'tw_failed')"
            " WHERE " + " AND ".join(where) +
            " GROUP BY command ORDER BY ms DESC, command LIMIT %s",
            tuple(args),
        )
        rows = cur.fetchall()
    finally:
        cur.close()
    return [{"command": str(r["command"]), "runs": int(r["runs"]), "ms": int(r["ms"] or 0)} for r in rows]

def command_score_value(rows: list[dict[str, Any]]) -> str:
    """The score leaf doing.task.ms_by_command: compact JSON {command: ms}, the longest first, as many as fit."""
    import json

    kept: dict[str, int] = {}
    for row in rows:
        trial = dict(kept)
        trial[row["command"]] = row["ms"]
        if len(json.dumps(trial, separators=(",", ":"))) > _doing.SCORE_VALUE_MAX:
            break
        kept = trial
    return json.dumps(kept, separators=(",", ":"))

def _run_from_hops(desk: str, wid: str, created: Any, hops: list[dict[str, Any]]) -> dict[str, Any]:
    """One run. A tw_call is a call on this run, never a change of state or state time."""
    state, end, ended_by, exit_code = "started", None, None, None
    calls: list[dict[str, Any]] = []
    ok_n = 0
    parent = None
    seen_start = False
    for hop in hops:
        meta = _doing._meta_obj(hop.get("meta"))
        if hop["reason"] == "tw_call":
            good = meta.get("ok") is True
            ok_n += 1 if good else 0
            row: dict[str, Any] = {"at": _doing._utc_iso(hop["at"]), "verb": str(meta.get("verb") or ""), "ok": good}
            if not good:
                row["err"] = str(meta.get("err") or "error")
            calls.append(row)
            continue
        if hop["reason"] == "tw_start" and not seen_start:
            parent = _doing._stored_parent(meta, wid)
            seen_start = True
        state = str(hop["to_state"])
        if state in _doing._TASK_TERMINAL and end is None:
            end, ended_by = _doing._utc_iso(hop["at"]), state
            code = meta.get("exit_code")
            exit_code = code if isinstance(code, int) and not isinstance(code, bool) else None
    got = _doing.run_fields(hops)
    # Card 1502: tw's own stamps win over the host's (the host clock reads wrong on a non-UTC book).
    if got["start_ms"] is not None:
        start_at = tw_record.iso_ms(got["start_ms"])
    else:
        start_at = _doing._utc_iso(created)
    if got["end_ms"] is not None:
        end = tw_record.iso_ms(got["end_ms"])
    return {
        "watch_id": wid,
        "parent_watch_id": parent,
        "desk": desk,
        "command": got["command"],
        "card": got["card"],
        "pr": got["pr"],
        "start": start_at,
        "end": end,
        "duration_ms": got["duration_ms"],
        "ended_by": ended_by,
        "exit_code": exit_code,
        "cause": got["cause"],
        "bytes_in": got["bytes_in"],
        "bytes_out": got["bytes_out"],
        "version": got["version"],
        "session": got["session"],
        "capped": got["capped"],
        "shown_bytes": got["shown_bytes"],
        "cap_bytes": got["cap_bytes"],
        "state": state,
        "calls_n": len(calls),
        "ok_n": ok_n,
        "failed_n": len(calls) - ok_n,
        "calls": calls[-_doing.RUN_CALLS_SHOWN:],
    }

def _descendant_keys(cn, desk: str, root: str) -> list[tuple[Any, int, str]]:
    """Runs nested under root on this desk, by start time then id. A cycle stops."""
    found: list[tuple[Any, int, str]] = []
    seen = {root}
    frontier = [root]
    while frontier:
        marks = ",".join(["%s"] * len(frontier))
        rows = _doing.rows_done(cn, f"""
            SELECT g.id, t.join_key,
                   IFNULL(CONVERT_TZ(g.created, @@session.time_zone, '+00:00'),
                          g.created + INTERVAL TIMESTAMPDIFF(SECOND, NOW(6), UTC_TIMESTAMP(6)) SECOND) AS created_utc
              FROM transition t
              JOIN doing g ON g.id = t.activity_id
              JOIN name d ON d.id = g.desk_id AND d.type = 'desk'
             WHERE d.name = %s AND t.activity_type = 'doing' AND t.reason = 'tw_start'
               AND JSON_UNQUOTE(JSON_EXTRACT(t.meta, '$.parent_watch_id')) IN ({marks})
             ORDER BY g.created, g.id""",
            (desk, *frontier),
        )
        frontier = []
        for row in rows:
            wid = _doing._watch_from_join(desk, row.get("join_key"))
            if not wid or wid in seen:
                continue
            seen.add(wid)
            found.append((row.get("created_utc"), int(row["id"]), wid))
            frontier.append(wid)
    found.sort(key=lambda item: (item[0] is None, item[0] or "", item[1]))
    return found

def run_tree(cn, desk: str, wid: str) -> dict[str, Any]:
    """`mill connected --run WATCH_ID`: that run and the runs nested under it.

    The requested run is first. Descendants follow by start time. Each run carries
    parent_watch_id from its tw_start meta (null when it has none). n is how many
    runs that is. Asking for a nested run does not include the run above it. A
    parent id with no row is kept and is not an error. A tw_call stays a call on
    its run (card 1239).
    """
    from agent_coord.helpers.errors import CoordError
    from agent_coord.server.records.name import bare

    desk = bare(desk, CONST_DESK)
    wid = str(wid or "").strip()
    if wid.isascii() and wid.isdigit():
        # Card 1502: the numeric id `connected --history` lists is the doing row id; read that run by its watch id.
        by_row = _doing.rows_done(cn, """
            SELECT t.join_key FROM transition t JOIN doing g ON g.id = t.activity_id
              JOIN name d ON d.id = g.desk_id AND d.type = 'desk'
             WHERE d.name = %s AND g.id = %s AND t.activity_type = 'doing' AND t.join_key LIKE 'task:%%'
             ORDER BY t.id LIMIT 1""", (desk, int(wid)))
        known = _doing._watch_from_join(desk, by_row[0].get("join_key")) if by_row else None
        if known:
            wid = known
    key = f"task:{desk}:{wid}"
    run = _doing.rows_done(cn, """
        SELECT g.id,
               IFNULL(CONVERT_TZ(g.created, @@session.time_zone, '+00:00'),
                      g.created + INTERVAL TIMESTAMPDIFF(SECOND, NOW(6), UTC_TIMESTAMP(6)) SECOND) AS created_utc
          FROM doing g JOIN name d ON d.id = g.desk_id AND d.type = 'desk'
         WHERE d.name = %s AND g.id = (
           SELECT t.activity_id FROM transition t
            WHERE t.activity_type = 'doing' AND t.join_key = %s ORDER BY t.id LIMIT 1)""",
        (desk, key),
    )
    if not run:
        raise CoordError(
            f"connected --run: no tw run {wid[:64]} for desk {desk}, any session of that desk (a tw id or a "
            f"--history number; a run of another desk needs --who DESK; a run whose hops never reached "
            f"the office is not listed)")
    nodes = [(run[0].get("created_utc"), int(run[0]["id"]), wid)]
    nodes.extend(_doing._descendant_keys(cn, desk, wid))
    keys = [f"task:{desk}:{node[2]}" for node in nodes]
    marks = ",".join(["%s"] * len(keys))
    hop_rows = _doing.rows_done(cn, f"""
        SELECT join_key,
               at,
               to_state, reason, meta FROM transition
         WHERE activity_type = 'doing' AND join_key IN ({marks})
         ORDER BY id""",
        tuple(keys),
    )
    by_key: dict[str, list] = {one: [] for one in keys}
    for hop in hop_rows:
        by_key.setdefault(str(hop["join_key"]), []).append(hop)
    runs = [
        _doing._run_from_hops(desk, node[2], node[0], by_key.get(f"task:{desk}:{node[2]}", []))
        for node in nodes
    ]
    return {"runs": runs, "n": len(runs)}

# Card 1289: bytes and minutes of tw runs per card or per PR. The card and pr ride the tw_start meta,
# bytes_in and bytes_out the tw_finished or tw_failed meta. A run with no terminal row yet counts as a
# run with no bytes and no minutes. Read-only.
RUN_ROLLUP_KEYS = ("card", "pr")

def run_rollup(cn, by: str, days: int = 30, limit: int = 20) -> list[dict[str, Any]]:
    """Per card or per PR over the last DAYS days: runs, bytes_in, bytes_out, run_min; most bytes first."""
    if by not in _doing.RUN_ROLLUP_KEYS:
        raise ValueError(f"run_rollup: by must be one of {_doing.RUN_ROLLUP_KEYS}")
    from . import daily_buckets

    if 1 <= int(days) <= daily_buckets.MAX_BUCKET_DAYS:
        return daily_buckets.read_run_rollup(cn, by, days=int(days), limit=int(limit))
    path = "$." + by
    cur = cn.cursor(dictionary=True)
    try:
        cur.execute(
            "SELECT CAST(JSON_EXTRACT(s.meta, %s) AS UNSIGNED) AS k, COUNT(*) AS runs,"
            " COALESCE(SUM(CAST(JSON_EXTRACT(e.meta, '$.bytes_in') AS UNSIGNED)), 0) AS bytes_in,"
            " COALESCE(SUM(CAST(JSON_EXTRACT(e.meta, '$.bytes_out') AS UNSIGNED)), 0) AS bytes_out,"
            " COALESCE(SUM(TIMESTAMPDIFF(MICROSECOND, s.at, e.at)), 0) AS run_us"
            " FROM transition s"
            " LEFT JOIN transition e ON e.activity_type = 'doing' AND e.activity_id = s.activity_id"
            "  AND e.reason IN ('tw_finished', 'tw_failed')"
            " WHERE s.activity_type = 'doing' AND s.to_state = 'active' AND s.reason = 'tw_start'"
            "  AND JSON_TYPE(JSON_EXTRACT(s.meta, %s)) = 'INTEGER'"
            "  AND s.at >= UTC_TIMESTAMP(6) - INTERVAL %s DAY"
            " GROUP BY k ORDER BY bytes_in + bytes_out DESC, runs DESC, k LIMIT %s",
            (path, path, int(days), int(limit)),
        )
        rows = cur.fetchall()
    finally:
        cur.close()
    return [
        {
            by: int(r["k"]),
            "runs": int(r["runs"]),
            "bytes_in": int(r["bytes_in"]),
            "bytes_out": int(r["bytes_out"]),
            "run_min": round(int(r["run_us"]) / 60e6, 1),
        }
        for r in rows
    ]


# Card 1322: per-desk self-reported tokens over a window. One row per ended run (its first terminal hop).
TOKEN_DAYS = 30


def token_rollup(cn, desk_id: int, days: int = TOKEN_DAYS) -> dict[str, int]:
    """{tokens, runs, reported, na, missing} for one desk's ended tw runs in the last DAYS days.

    tokens sums the reported counts only. A run with tokens_na counts in na; a run with neither
    counts in missing. Missing and N/A runs are never added as zero.
    """
    from . import daily_buckets

    if 1 <= int(days) <= daily_buckets.MAX_BUCKET_DAYS:
        return daily_buckets.read_token_rollup(cn, int(desk_id), days=int(days))
    cur = cn.cursor(dictionary=True)
    try:
        cur.execute(
            "SELECT e.activity_id, MIN(e.id) AS end_id FROM transition e"
            " WHERE e.activity_type = 'doing' AND e.desk_id = %s"
            " AND e.reason IN ('tw_finished', 'tw_failed')"
            " AND e.at >= UTC_TIMESTAMP(6) - INTERVAL %s DAY GROUP BY e.activity_id",
            (int(desk_id), int(days)),
        )
        ends = [int(r["end_id"]) for r in cur.fetchall()]
        out = {"tokens": 0, "runs": len(ends), "reported": 0, "na": 0, "missing": 0}
        if not ends:
            return out
        marks = ",".join(["%s"] * len(ends))
        cur.execute("SELECT meta FROM transition WHERE id IN (" + marks + ")", tuple(ends))
        import json

        for row in cur.fetchall():
            meta = row["meta"]
            meta = json.loads(meta) if isinstance(meta, (str, bytes)) else (meta or {})
            tok = meta.get("tokens") if isinstance(meta, dict) else None
            if isinstance(tok, int) and not isinstance(tok, bool) and tok >= 0:
                out["tokens"] += tok
                out["reported"] += 1
            elif isinstance(meta, dict) and isinstance(meta.get("tokens_na"), str):
                out["na"] += 1
            else:
                out["missing"] += 1
        return out
    finally:
        cur.close()
