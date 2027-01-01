"""Optional mill wake-hook URL + fire-and-forget POST, and desk webhook wake (#618).

A desk picks webhook delivery at mill join: the URL and the desk's own key live
on its join row. The key is read only at POST time (mill_join_wake_target) and is
never returned by a read, a log line or an error. The URL is https only, on a
host in this wall's wake_hosts allowlist, never an IP literal, and every address
it resolves to must be public. Redirects are never followed.

A POST is a doorbell, and it takes a wake lease for that desk (F144): one
woken run at a time. A connect sync does not end the lease (a routine run
connects once per shell call); the run ends it with `mill wake-done [--note TEXT]`,
or it lapses after lease_s() seconds (wake_lease_s, default 900) when the run
crashed or its client predates done. While it is held, new items post nothing.
Every hint and letter stays in the desk's push queue as missed either way, so
a woken desk's mill connect sync hands over all of them and its redirector
chain walks each one there (the same walk as a /ws hint). Items held back by
the lease ring exactly once more when it ends (#669, the trailing POST) with
pending_count and the run's note, unless the run already read them all, so a
burst is never left asleep and never starts overlapping runs. The queue-until-
done design follows the grokbot-wake-relay repo.
"""
from __future__ import annotations

import json
import os
import threading
import urllib.request
from typing import Any

import sys as _sys
from importlib import import_module as _import_module
from importlib.util import module_from_spec as _module_from_spec, spec_from_file_location as _spec_from_file_location
from pathlib import Path as _Path


def _load_part(part: str):
    """Import one module of this package for this wake module.

    The package itself imports agent_coord.server.wake.<part>. A copy of this
    file loaded under another module name (a test loading a second office from
    __file__) gets its own copy of each part, whose names resolve to that copy,
    so each loaded office keeps its own lease and failure state.
    """
    if __name__ == "agent_coord.server.wake":
        return _import_module("agent_coord.server.wake." + part)
    name = __name__ + ".__part_" + part
    spec = _spec_from_file_location(name, _Path(__file__).with_name(part + ".py"))
    mod = _module_from_spec(spec)
    _sys.modules[name] = mod
    spec.loader.exec_module(mod)
    mod._OWNER_DICT = globals()
    return mod


_part = _load_part("hook_post")
wake_url = _part.wake_url
_log_hook_fail = _part._log_hook_fail
_WHY_KEYS = _part._WHY_KEYS
WHY_MAX = _part.WHY_MAX
_why = _part._why
_open = _part._open
_post_status = _part._post_status
_fire = _part._fire
fire_wake_hook = _part.fire_wake_hook
del _part

_part = _load_part("webhook_target")
WAKE_HOSTS_DEFAULT = _part.WAKE_HOSTS_DEFAULT
NOTE_MAX = _part.NOTE_MAX
WAKE_TIMEOUT_S = _part.WAKE_TIMEOUT_S
KEY_MAX = _part.KEY_MAX
URL_MAX = _part.URL_MAX
WakeRefused = _part.WakeRefused
wake_hosts = _part.wake_hosts
_allow_text = _part._allow_text
allow_step = _part.allow_step
_ip_literal = _part._ip_literal
_climbs = _part._climbs
looks_like_key = _part.looks_like_key
check_url = _part.check_url
normalize_key = _part.normalize_key
_addrs = _part._addrs
public_host = _part.public_host
del _part

_part = _load_part("post_body")
FRAME_KEYS = _part.FRAME_KEYS
wake_body = _part.wake_body
ADDRESSED = _part.ADDRESSED
TW_ALERTS = _part.TW_ALERTS
ROOM = _part.ROOM
WAKE_ON_ALL = _part.WAKE_ON_ALL
WAKE_ON = _part.WAKE_ON
desk_roster = _part.desk_roster
_fix_for = _part._fix_for
test_fire = _part.test_fire
del _part

_part = _load_part("lease_gate")
WAKE_WINDOW_S = _part.WAKE_WINDOW_S
lease_s = _part.lease_s
WAKE_DEBOUNCE_S = _part.WAKE_DEBOUNCE_S
debounce_s = _part.debounce_s
_GATE = _part._GATE
_GATE_LOCK = _part._GATE_LOCK
_DEBOUNCE = _part._DEBOUNCE
_DEBOUNCE_ITEM = _part._DEBOUNCE_ITEM
_SKIP_EMPTY = _part._SKIP_EMPTY
_TRAIL = _part._TRAIL
_NOTE = _part._NOTE
_EPOCH = _part._EPOCH
_LEASE_MAIL = _part._LEASE_MAIL
_DONE_MAIL = _part._DONE_MAIL
_RERINGS = _part._RERINGS
RERING_DELAYS = _part.RERING_DELAYS
ITEM_RERING_DELAYS = _part.ITEM_RERING_DELAYS
item_rering_delays = _part.item_rering_delays
_rering_key = _part._rering_key
_UNTIL = _part._UNTIL
_LAPSED = _part._LAPSED
_ENDED = _part._ENDED
_PRESENCE = _part._PRESENCE
PRESENCE_DETAIL = _part.PRESENCE_DETAIL
_live_locked = _part._live_locked
presence_hint = _part.presence_hint
wake_healthy = _part.wake_healthy
cap_s = _part.cap_s
_new_lease = _part._new_lease
_gate_take = _part._gate_take
_gate_open = _part._gate_open
gate_clear = _part.gate_clear
lease_synced = _part.lease_synced
_schedule = _part._schedule
_book = _part._book
_item_key = _part._item_key
_hold_locked = _part._hold_locked
_hold_or_take = _part._hold_or_take
expire_lapsed_leases = _part.expire_lapsed_leases
_debounce_hold = _part._debounce_hold
_adopt_from_book = _part._adopt_from_book
_record_ring = _part._record_ring
lease_renew = _part.lease_renew
_coalesced = _part._coalesced
mail_picked_up = _part.mail_picked_up
_waiting_work = _part._waiting_work
del _part

_part = _load_part("lease_done")
_send_trailing = _part._send_trailing
trail = _part.trail
_clean_note = _part._clean_note
_arm_debounce = _part._arm_debounce
_flush_debounce = _part._flush_debounce
lease_done = _part.lease_done
auto_done = _part.auto_done
del _part

_part = _load_part("fail_retry")
_wake_log = _part._wake_log
_FAILS = _part._FAILS
_FAILS_LOCK = _part._FAILS_LOCK
FAIL_ALERT_N = _part.FAIL_ALERT_N
_fail_run = _part._fail_run
_answer = _part._answer
_fail_clear = _part._fail_clear
fail_note = _part.fail_note
_bc_log_safe = _part._bc_log_safe
RETRY_BASE_S = _part.RETRY_BASE_S
RETRY_CAP_S = _part.RETRY_CAP_S
RETRY_BUDGET_S = _part.RETRY_BUDGET_S
RETRY_MAX = _part.RETRY_MAX
_roll = _part._roll
retry_delay = _part.retry_delay
_retryable = _part._retryable
_OK_GEN = _part._OK_GEN
_OK_LOCK = _part._OK_LOCK
_wake_ok = _part._wake_ok
_ok_gen = _part._ok_gen
_queue_drained = _part._queue_drained
_arm_retry = _part._arm_retry
_rering_wait = _part._rering_wait
_fail_why = _part._fail_why
_wake_row_for_fail = _part._wake_row_for_fail
_record_wake_fail = _part._record_wake_fail
_record_wake_retry = _part._record_wake_retry
del _part

_part = _load_part("noise_filter")
NOISE_CATEGORIES = _part.NOISE_CATEGORIES
PRESETS = _part.PRESETS
DEFAULT_PRESET = _part.DEFAULT_PRESET
DEFAULT_DEDUP_WINDOW_S = _part.DEFAULT_DEDUP_WINDOW_S
NoiseFilterConfig = _part.NoiseFilterConfig
NoiseDecision = _part.NoiseDecision
load_noise_filter_config = _part.load_noise_filter_config
classify_noise = _part.classify_noise
evaluate_wake_noise = _part.evaluate_wake_noise
suppressed_snapshot = _part.suppressed_snapshot
clear_dedup = _part.clear_dedup
reset_noise_filter = _part.reset_noise_filter
del _part

_part = _load_part("batch_window")
ENV_COALESCE_S = _part.ENV_COALESCE_S
ENV_COALESCE_LEGACY_S = _part.ENV_COALESCE_LEGACY_S
DEFAULT_COALESCE_S = _part.DEFAULT_COALESCE_S
_BATCH = _part._BATCH
_BATCH_SEQ = _part._BATCH_SEQ
coalesce_s = _part.coalesce_s
is_urgent_wake = _part.is_urgent_wake
_schedule_batch = _part._schedule_batch
cancel_batch = _part.cancel_batch
cancel_all_batches = _part.cancel_all_batches
_batch_hold = _part._batch_hold
_flush_batch = _part._flush_batch
del _part



def _post_desk_live(
    cn,
    desk: str,
    frame: dict[str, Any],
    *,
    hint_id: int | None = None,
    reason: str = ADDRESSED,
    room: str | None = None,
    trailing: str = "",
    ring: str = "",
    pending_count: int = 0,
    wake_id: int = 0,
) -> str:
    """Wake an armed desk that is not sitting.

    sent | coalesced | skipped | error | off | none (picked up) | deferred (backoff).

    ring (#832): why a wake with no new item went out (leave: the last socket left
    with rows it never got live; unsent: a live frame found no socket). The log
    line ends reason=RING.

    trailing (#669, F144): trailing (after mill wake-done) or lease-expired: the one
    POST for items the lease held back; every item is already in the queue, so
    pending is the queue size, pending_count the distinct items held back, and
    the log line ends reason=TRAILING.

    skipped (#628): a room-only item for a desk armed with --wake-on addressed.

    coalesced: a wake already went out and its lease is held (no done, not timed
    out); the item waits in the push queue like every other one.
    Every outcome but off logs one line (#625): sent with the status, coalesced
    or skipped with the reason, fail with the status or error type.
    """
    import time

    from agent_coord.server.records import join as rec_join

    target = rec_join.wake_target(cn, desk)
    if not target:
        return "off"
    url, key = target
    mid = int(frame.get("id") or 0) if frame.get("kind") == "mail" else 0
    if mid and mail_picked_up(cn, desk, mid):
        _wake_log(desk, frame, hint_id, "none reason=picked-up")
        return "none"
    # Card 1098 item 5c: skip empty wakes before they spend an LLM turn.
    # counts_as_waiting / has_unopened_receipt live in mail_push (card 1093).
    # Card 1141: only tw stall and match (mid-run alerts, no queue row) are
    # exempt. A tw exit or crash is the desk's own run ending; it rings only
    # when something waits, like every other wake.
    tw_alert = bool(frame.get("watch_id") and frame.get("kind") in TW_ALERTS)
    if not tw_alert:
        try:
            if not _waiting_work(cn, desk):
                _wake_log(desk, frame, hint_id, "skipped reason=empty")
                return "skipped"
        except Exception:
            pass
    if reason == ROOM and rec_join.wake_state(cn, desk).get("wake_on") == ADDRESSED:
        # #628: this desk wakes for addressed items only. Receipt dests arrive
        # as reason=addressed via mail_push.wake_reason_for_dest (card 1093),
        # so they never hit this room-only skip.
        _wake_log(desk, frame, hint_id, "skipped reason=room-only")
        return "skipped"
    decision = evaluate_wake_noise(
        desk,
        frame,
        reason=reason,
        hint_id=hint_id,
        trailing=trailing,
        ring=ring,
        check_dedup=False,
    )
    if not decision.allow:
        _wake_log(desk, frame, hint_id, f"skipped reason=noise:{decision.reason}")
        try:
            from agent_coord.server.push import perf_log

            perf_log(
                "wake.suppressed",
                0.0,
                desk=desk,
                reason=decision.reason,
                preset=decision.preset,
                source=decision.source,
            )
        except Exception:
            pass
        return "skipped"
    _adopt_from_book(cn, desk)
    if _coalesced(desk, frame, hint_id, reason, room):
        # A wake already went out and its lease is live: skip the checks and the DNS
        # lookup. Checked and recorded in one lock hold (F144a, card 887).
        _wake_log(desk, frame, hint_id, "coalesced reason=lease")
        return "coalesced"
    if not trailing and _debounce_hold(desk, frame, hint_id, reason, room):
        # Card 1445: a lease just ended; hold items during the short post-lease
        # debounce window so bursts ring once with pending_count.
        _wake_log(desk, frame, hint_id, "coalesced reason=debounce")
        return "coalesced"
    if not is_urgent_wake(frame, reason=reason, trailing=trailing, ring=ring):
        if _batch_hold(desk, frame, hint_id, reason, room):
            # card 1658: hold non-urgent mail in a short batch wake window.
            _wake_log(desk, frame, hint_id, "coalesced reason=batch")
            return "coalesced"
    else:
        batch_n = cancel_batch(desk)
        if batch_n > 0 and pending_count < batch_n + 1:
            pending_count = batch_n + 1
    # Card 1615: every item has a re-ring key; a non-mail item is damped once it
    # was rung before (a leave / trailing ring carries no other repeat marker).
    rkey = _rering_key(desk, frame, hint_id, mid)
    repeat = bool(trailing or ring or frame.get("outcome") == "missed")
    if rkey is None:
        repeat = False
    elif not mid:
        with _GATE_LOCK:
            repeat = repeat or rkey in _RERINGS
    if repeat:
        wait = _rering_wait(desk, mid, frame, hint_id=hint_id, reason=reason, room=room,
                            trailing=trailing, ring=ring, pending_count=pending_count,
                            rkey=rkey)
        if wait:
            return wait
    dedup_decision = evaluate_wake_noise(
        desk,
        frame,
        reason=reason,
        hint_id=hint_id,
        trailing=trailing,
        ring=ring,
        check_dedup=True,
        sync_with_rerings=True,
    )
    if not dedup_decision.allow:
        _wake_log(desk, frame, hint_id, f"skipped reason=noise:{dedup_decision.reason}")
        try:
            from agent_coord.server.push import perf_log

            perf_log(
                "wake.suppressed",
                0.0,
                desk=desk,
                reason=dedup_decision.reason,
                preset=dedup_decision.preset,
                source=dedup_decision.source,
            )
        except Exception:
            pass
        return "skipped"
    try:
        url, host = check_url(url)
    except WakeRefused:
        _wake_log(desk, frame, hint_id, "skipped reason=not-allowed")
        return "error"
    if not public_host(host):
        _wake_log(desk, frame, hint_id, "skipped reason=not-public")
        return "error"
    # The window starts only for a POST that is actually attempted: a refused or
    # unresolvable target takes no gate, so it never blocks the next valid wake.
    # Taken here (not peeked) so two threads racing past the peek send one POST;
    # the loser is recorded under the winner's lease in the same hold (card 887).
    lease = _hold_or_take(
        desk, frame, hint_id, reason, room, take=True, cn=cn, empty_check=not tw_alert,
    )
    if lease is _SKIP_EMPTY:
        _wake_log(desk, frame, hint_id, "skipped reason=empty")
        return "skipped"
    if not lease:
        _wake_log(desk, frame, hint_id, "coalesced reason=lease")
        return "coalesced"
    _record_ring(cn, desk, lease, wake_id)
    with _GATE_LOCK:
        if mid:
            _LEASE_MAIL.setdefault(desk, set()).add(mid)
            old = _RERINGS.get(rkey)
            n = old["n"] + 1 if old else 0
            delays = RERING_DELAYS
            _RERINGS[rkey] = {
                "n": n, "next": time.monotonic() + delays[min(n, len(delays) - 1)],
            }
        elif rkey is not None:
            old = _RERINGS.get(rkey)
            n = old["n"] + 1 if old else 0
            delays = item_rering_delays()
            _RERINGS[rkey] = {
                "n": n, "next": time.monotonic() + delays[min(n, len(delays) - 1)],
            }
    from agent_coord.server.records import push as rec_push

    # #832: every item is queued before this call, so pending is the queue size.
    pending = rec_push.pending(cn, desk)
    # #627: a coalesced burst is addressed when any waiting item is addressed.
    if reason != ADDRESSED and rec_push.pending_addressed(cn, desk):
        reason = ADDRESSED
    with _GATE_LOCK:
        note = _NOTE.get(desk)
    body = wake_body(desk, frame, pending=pending, roster=desk_roster(cn, desk), reason=reason, room=room,
                     pending_count=pending_count, last_note=note, lease=lease)
    # One POST on this call. A retryable failure is the same wake again, later,
    # off this request (card 827). _fire's immediate second try stays on the
    # hook path only.
    status, err = _post_status(
        url, body, timeout=WAKE_TIMEOUT_S, key=key, desk=desk, hint_id=hint_id, quiet=True,
    )
    tag = f" reason={trailing}" if trailing else (f" reason={ring}" if ring else "")
    if status is not None and 200 <= status <= 299:
        _wake_ok(desk)
        if note is not None:
            with _GATE_LOCK:
                if _NOTE.get(desk) == note:
                    _NOTE.pop(desk, None)  # the note rode this wake
        _fail_clear(desk)
        _wake_log(desk, frame, hint_id, f"sent status={status}{tag}")
        try:
            from agent_coord.server import wasted_wake

            opened = False
            if str(frame.get("kind") or "") == "mail" and hint_id is not None:
                try:
                    from agent_coord.server.records import opened as rec_opened

                    opened = int(hint_id) in rec_opened.read_ids(cn, [int(hint_id)], desk)
                except Exception:
                    opened = False
            tag_name = wasted_wake.classify_trigger(
                frame=frame, reason=reason, opened=opened, ring=ring, trailing=trailing
            )
            kind_s = "tw" if frame.get("watch_id") else str(frame.get("kind") or "hint").strip().lower()
            if kind_s not in ("mail", "hint", "receipt", "tw"):
                kind_s = "hint"
            wasted_wake.mark_lease(
                desk,
                trigger=tag_name,
                wake_id=int(wake_id or 0),
                pending0=int(pending or 0),
                addressed=1 if reason == ADDRESSED else 0,
                kind=kind_s,
            )
        except Exception:
            pass
        try:
            if str(frame.get("kind") or "") == "mail" and hint_id is not None:
                from agent_coord.server import mail_activity as ma

                did = ma.desk_id_for(cn, desk) or 0
                ma.emit_delivered(cn, mail_id=int(hint_id), desk_id=int(did))
                ma.emit_woken(cn, mail_id=int(hint_id), desk_id=int(did))
        except Exception:
            pass
        return "sent"
    why = f"status={status}" if status is not None else f"err={err or 'Exception'}"
    if status is not None and err:
        why += f' why="{err}"'
    _wake_log(desk, frame, hint_id, f"fail {why}{tag}")
    _fail_run(cn, desk, status, err, host)
    from agent_coord.server.poke_key import FIELD

    # Card 1005: arm retry when push is empty but mailbox unread remains
    # (short connect drained push without opening the letter).
    has_unread = False
    try:
        from agent_coord.server.push import unread_mail_frames

        has_unread = bool(unread_mail_frames(cn, desk, limit=1))
    except Exception:
        has_unread = False
    retry = bool(
        (pending > 0 or has_unread)
        and _retryable(status)
        and str((body or {}).get(FIELD) or "").strip()
    )
    _record_wake_fail(cn, desk, wake_id, status, err, retry=1 if retry else 0)
    if retry:
        _arm_retry(
            url, body, key=key, desk=desk, hint_id=hint_id, frame=frame,
            status=status, err=err, note=note, tag=tag,
            cn=cn, wake_id=wake_id,
        )
    return "error"


def post_desk(
    cn,
    desk: str,
    frame: dict[str, Any],
    *,
    hint_id: int | None = None,
    reason: str = ADDRESSED,
    room: str | None = None,
    trailing: str = "",
    ring: str = "",
    pending_count: int = 0,
    wake_id: int = 0,
) -> str:
    """Wake an armed desk that is not sitting; see _post_desk_live for outcomes.

    Shadow only: after the live outcome is decided, queue a mill_wake shadow
    row beside it. The shadow call never raises and never changes the outcome.
    """
    outcome = _post_desk_live(
        cn,
        desk,
        frame,
        hint_id=hint_id,
        reason=reason,
        room=room,
        trailing=trailing,
        ring=ring,
        pending_count=pending_count,
        wake_id=wake_id,
    )
    try:
        from agent_coord.server.hc_shadow import shadow_wake_outcome

        shadow_wake_outcome(desk, frame, outcome, reason=reason, hint_id=hint_id)
    except Exception:
        pass
    return outcome
