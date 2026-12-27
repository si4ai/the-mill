"""tw task lifecycle event ingestion and state transitions."""

from __future__ import annotations

from typing import Any

from agent_coord.const import CONST_DESK
from agent_coord.helpers import tw_record

import agent_coord.server.records.doing as _doing
from ..db import call, rows_done


def task_event(cn, desk: str, meta: dict[str, Any], *, outcome: str = "") -> str:
    """Card 970: one serialized task lifecycle, inside the caller's request tx.

    Returns "cap" (a 9th live start after the stale sweep; nothing written), "noop" (a replayed or
    late hop; nothing written), "wrote" (a transition) or "metric".
    """
    import json

    from agent_coord.helpers.errors import CoordError
    from agent_coord.server import transition as tr
    from agent_coord.server.records import score
    from agent_coord.server.records.name import bare

    desk = bare(desk, CONST_DESK)
    kind = meta["kind"]
    key = f"task:{desk}:{meta['watch_id']}"
    # The seat row lock in mill_doing_task serializes this desk's births.
    row = _doing.call(cn, "mill_doing_task", [desk, key, meta.get("card"), 0])[0]
    if kind == "start" and row["id"] is None:
        if _doing.live_tasks(cn, row["desk_id"]) >= _doing.TASK_CAP and (
            _doing.sweep_stale_tasks(cn, row["desk_id"]) == 0
            or _doing.live_tasks(cn, row["desk_id"]) >= _doing.TASK_CAP
        ):
            return "cap"  # card 1090: swept only at the cap; still full refuses
        row = _doing.call(cn, "mill_doing_task", [desk, key, meta.get("card"), 1])[0]
    mapped = {
        "start": (tr.State.active, tr.Reason.tw_start),
        "stall": (tr.State.waiting, tr.Reason.tw_wait),
        "resume": (tr.State.active, tr.Reason.tw_resume),
        "exit": (tr.State.finished, tr.Reason.tw_finished) if meta.get("exit_code") == 0
                else (tr.State.failed, tr.Reason.tw_failed),
        "crash": (tr.State.failed, tr.Reason.tw_failed),
    }
    if kind in mapped:
        if row["id"] is None:
            raise CoordError("tw.event: start required before a transition")
        state = tr.State(row["state"])
        if state.value in _doing._TASK_TERMINAL:
            return "noop"  # a replayed or late hop never reopens a terminal watch
        if kind == "start" and state != tr.State.idle:
            # open_call may have written the one tw_start before tw's own start arrived.
            # That repeat must keep the parent link instead of dropping it (card 1239).
            _doing._attach_start(cn, int(row["id"]), meta)
            return "noop"  # repeated delivery is not a second birth or transition
        to_state, reason = mapped[kind]
        if state == to_state:
            return "noop"  # a replayed stall while waiting, or resume while active
        try:
            tr.check_edge(tr.ActivityType.doing, state, to_state, reason)
        except tr.UnknownTransition as e:
            raise CoordError("tw.event: kind does not follow the task state") from e
        tr.put(cn, activity_type=tr.ActivityType.doing, activity_id=row["id"],
               from_state=state, to_state=to_state, reason=reason,
               desk_id=row["desk_id"], join_key=key, meta=meta)
        cur = cn.cursor(dictionary=True)
        try:
            cur.execute(
                "SELECT at, from_state, to_state, reason, meta FROM transition"
                " WHERE activity_type='doing' AND activity_id=%s AND join_key=%s ORDER BY id FOR UPDATE",
                (row["id"], key),
            )
            events = cur.fetchall()
        finally:
            cur.close()
        measures: dict[str, Any] = {}
        waits: dict[str, int] = {}
        previous, prev_ts = row["created"], None
        for event in events:
            if event["reason"] == "tw_call":
                continue  # card 1223: a descendant's mill call is not a state change; dwell skips it
            emeta = json.loads(event["meta"]) if event["meta"] else {}
            ts = emeta.get("ts_ms") if isinstance(emeta, dict) else None
            ts = ts if isinstance(ts, int) and not isinstance(ts, bool) else None
            state_name = event["from_state"]
            if state_name in ("idle", "active", "waiting"):
                name = f"dwell_{state_name}_ms"
                # Card 1090: tw's own stamps when both hops carry one (a spool
                # replay arrives late); host receive time otherwise.
                if ts is not None and prev_ts is not None:
                    elapsed = max(0, ts - prev_ts)
                else:
                    elapsed = max(0, (event["at"] - previous).total_seconds() * 1000)
                measures[name] = measures.get(name, 0) + elapsed
            previous, prev_ts = event["at"], ts
            if event["reason"] == "tw_wait":
                cause = emeta.get("cause")
                if cause:
                    waits[cause] = waits.get(cause, 0) + 1
        from . import daily_buckets

        start_ev = next((ev for ev in events if ev.get("reason") == "tw_start"), None)
        if kind == "start" and start_ev is not None:
            try:
                daily_buckets.record_run_start(
                    cn, start_ev["at"], card=meta.get("card"), pr=meta.get("pr"),
                )
                lease = meta.get("lease")
                if isinstance(lease, str) and lease:
                    daily_buckets.record_wake_start(cn, int(row["desk_id"]), start_ev["at"], lease)
            except Exception:
                pass
        if waits:
            measures["wait_by_cause"] = json.dumps(waits, sort_keys=True)
        if to_state in (tr.State.finished, tr.State.failed):
            measures["end_reason"] = reason.value
            end_ev = events[-1] if events else None
            if start_ev is not None and end_ev is not None:
                smeta = _doing._meta_obj(start_ev.get("meta"))
                emeta = _doing._meta_obj(end_ev.get("meta"))
                cmd = smeta.get("cmd")
                if not (isinstance(cmd, str) and cmd):
                    rec = emeta.get("rec")
                    rcmd = rec.get("command") if isinstance(rec, dict) else None
                    cmd = rcmd if isinstance(rcmd, str) and rcmd and rcmd != "other" else None
                sms = smeta.get("ts_ms")
                ems = emeta.get("ts_ms")
                if (
                    cmd
                    and isinstance(sms, int) and not isinstance(sms, bool)
                    and isinstance(ems, int) and not isinstance(ems, bool)
                ):
                    try:
                        daily_buckets.record_command_run(
                            cn, int(row["desk_id"]), start_ev["at"], cmd, max(0, ems - sms),
                        )
                    except Exception:
                        pass
                try:
                    run_us = max(0, int(round((end_ev["at"] - start_ev["at"]).total_seconds() * 1_000_000)))
                    bi = emeta.get("bytes_in")
                    bo = emeta.get("bytes_out")
                    daily_buckets.record_run_end(
                        cn,
                        start_ev["at"],
                        card=smeta.get("card"),
                        pr=smeta.get("pr"),
                        bytes_in=bi if isinstance(bi, int) and not isinstance(bi, bool) and bi >= 0 else 0,
                        bytes_out=bo if isinstance(bo, int) and not isinstance(bo, bool) and bo >= 0 else 0,
                        run_us=run_us,
                    )
                except Exception:
                    pass
            if end_ev is not None:
                try:
                    daily_buckets.record_token_run(cn, int(row["desk_id"]), end_ev["at"], meta)
                except Exception:
                    pass
                try:
                    daily_buckets.record_time_run(cn, int(row["desk_id"]), end_ev["at"], events)
                except Exception:
                    pass
            # Card 1502: time per command word, summed from daily buckets in score_evidence (30 days).
            by_cmd = _doing.command_rollup(cn, int(row["desk_id"]))
            if by_cmd:
                measures["ms_by_command"] = _doing.command_score_value(by_cmd)
        # Card 1098: last_run lives in the score ledger with one score transition
        # per start/exit/crash (S1 none->live, S3b live->live). Stall/resume skip.
        if kind in ("start", "exit", "crash"):
            if kind == "start":
                phase = "start"
                last = "active"
            elif to_state == tr.State.finished:
                phase = "finished"
                last = "finished"
            else:
                phase = "failed"
                last = "failed"
            measures["last_run"] = last
            score_meta: dict[str, Any] = {
                "watch_id": meta.get("watch_id"),
                "phase": phase,
            }
            if "exit_code" in meta:
                score_meta["exit_code"] = meta["exit_code"]
            if meta.get("cause"):
                score_meta["cause"] = meta["cause"]
            if "end_reason" in measures:
                score_meta["end_reason"] = measures["end_reason"]
            for dwell_key in ("dwell_active_ms", "dwell_waiting_ms"):
                if dwell_key in measures:
                    score_meta[dwell_key] = measures[dwell_key]
            score_rows = score.upsert(
                cn, "Office", desk, "doing.task.last_run", str(last)
            )
            score_id = int(score_rows[0]["id"])
            cur = cn.cursor(dictionary=True)
            try:
                cur.execute(
                    "SELECT 1 FROM transition"
                    " WHERE activity_type=%s AND activity_id=%s"
                    " ORDER BY at DESC LIMIT 1",
                    (tr.ActivityType.score.value, score_id),
                )
                prior = cur.fetchone() is not None
            finally:
                cur.close()
            tr.put(
                cn,
                activity_type=tr.ActivityType.score,
                activity_id=score_id,
                from_state=tr.State.live if prior else tr.State.none,
                to_state=tr.State.live,
                reason=tr.Reason.score_point,
                desk_id=row["desk_id"],
                join_key=key,
                meta=score_meta,
            )
    else:
        # Overflow/retry are metrics, never Tsk8 or any other transition.
        measures = {}
        if kind == "overflow" and meta.get("counts", {}).get("dropped") is not None:
            measures["buffer_overflow_n"] = meta["counts"]["dropped"]
        if kind == "retry" and outcome == "give_up":
            measures["retry_give_up_n"] = 1
    if kind in ("exit", "crash") and measures.get("end_reason") is not None:
        # Card 1322: refresh this desk's token totals over the window after each ended run.
        try:
            roll = _doing.token_rollup(cn, int(row["desk_id"]))
            measures["tokens"] = roll["tokens"]
            measures["tokens_runs_n"] = roll["runs"]
            measures["tokens_reported_n"] = roll["reported"]
            measures["tokens_na_n"] = roll["na"]
            measures["tokens_missing_n"] = roll["missing"]
        except Exception:
            pass
    if kind in ("exit", "crash") and measures.get("end_reason") is not None:
        # Card 1109: refresh this desk's time share, waiting and wake round trip scores.
        try:
            _doing.write_time_scores(cn, desk, int(row["desk_id"]))
        except Exception:
            pass
    for name, value in measures.items():
        if name == "last_run":
            continue  # already upserted above with the score transition
        score.upsert(cn, "Office", desk, "doing.task." + name, str(value))
    return "wrote" if kind in mapped else "metric"
