"""Push expiry sweep, sync frame assembly, unread replay, and hello/wake lines."""

from __future__ import annotations

import time
from typing import Any

import agent_coord.server.push as _push


# The 30-day queue sweep runs at wall start and then twice a day, not on every take.
PUSH_EXPIRE_EVERY_S = 12 * 60 * 60


def expire_sweep() -> dict[str, Any]:
    """One mill_push_expire pass on its own book connection. Logs op=push.expire."""
    import time

    from agent_coord.server.records import push as rec_push
    from agent_coord.server.records.db import connect

    t0 = time.perf_counter()
    cn = None
    try:
        cn = connect()
        out = rec_push.expire(cn)
        try:
            from agent_coord.server import wake as _wake_mod

            _wake_mod.expire_lapsed_leases(cn)
        except Exception:
            pass
        _push.perf_log("push.expire", (time.perf_counter() - t0) * 1000.0, deleted=out["deleted"], ok=1)
        return {"ok": True, **out}
    except Exception as e:
        _push.perf_log("push.expire", (time.perf_counter() - t0) * 1000.0, ok=0, err=str(e)[:160])
        return {"ok": False, "error": str(e)[:240]}
    finally:
        if cn is not None:
            try:
                cn.close()
            except Exception:
                pass


def take_sync(cn, desk: str, *, hold: bool = False) -> list[dict]:
    """Rows pushed since this desk's last mill sync. Deletes them.

    hold=True (#831) reads them without deleting: the list carries .ids, and the
    caller deletes them with ack_sync once the frame that carries them is sent.
    """
    from agent_coord.server.records import push as rec_push

    try:
        return rec_push.peek(cn, desk) if hold else rec_push.take(cn, desk)
    except Exception as e:
        _push._bc_log(f"push take err desk={desk} err={e}")
        return []


def sync_ids(items) -> list[int]:
    """#831: the queue rows behind a held sync list ([] for a plain list)."""
    return [int(i) for i in getattr(items, "ids", ()) or ()]


def ack_sync(cn, desk: str, ids) -> int:
    """#831: delete the rows a sent frame carried. Logs and returns 0 on error; the
    rows then stay queued and the next sync hands them over again."""
    from agent_coord.server.records import push as rec_push

    try:
        return rec_push.ack(cn, desk, ids)
    except Exception as e:
        _push._bc_log(f"push ack err desk={desk} err={e}")
        return 0


def _drop_copies(cn, desk: str, rows: list) -> list:
    """Rows of the unread page minus the letters this desk only got as a copy. Soft-fails to all rows."""
    ids = []
    for r in rows:
        try:
            ids.append(int((r or {}).get("id") or 0))
        except (TypeError, ValueError, AttributeError):
            continue
    ids = [i for i in ids if i > 0]
    if not ids:
        return rows
    try:
        from agent_coord.server.records import mail as rec_mail

        quiet = rec_mail.copied_ids(cn, desk, ids)
    except Exception:
        return rows
    if not quiet:
        return rows
    return [r for r in rows if not (isinstance(r, dict) and int(r.get("id") or 0) in quiet)]


def unread_mail_frames(cn, desk: str, *, limit: int = 20) -> list[dict]:
    """#949: newest unread mailbox letters as sync/wake frames (opened IS NULL).

    Soft-fails to [] so connect and wake keep working if the inbox read fails.
    A short connect that drained the push queue without opening the letter still
    sees these on the next connect sync, and wake-done / leave can ring again.
    Frames omit time on purpose: push_queue rows carry time, and connect-wait
    (card 1030) uses that to hold past mailbox-only resurfacing while still
    exiting when a missed push_queue row is on the first sync.
    """
    try:
        from agent_coord.server.records import mail as rec_mail

        rows = rec_mail.inbox(cn, desk, all_mail=False, limit=max(1, int(limit or 20)))
    except Exception as e:
        _push._bc_log(f"unread mail err desk={desk} err={type(e).__name__}")
        return []
    if not isinstance(rows, list):
        return []
    # Card 1224: a copy (mail_to.asked 0, no receipt) is never a reason to ring the desk again.
    rows = _push._drop_copies(cn, desk, rows)
    out: list[dict] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            mid = int(row.get("id") or 0)
        except (TypeError, ValueError):
            continue
        if mid <= 0:
            continue
        out.append(
            {
                "kind": "mail",
                "id": mid,
                "outcome": "missed",
                "body": row.get("body"),
                "sender": row.get("desk") or row.get("sender"),
            }
        )
    return out


def _merge_unread_into_sync(cn, desk: str, sync):
    """#949: after take/peek, append unread mailbox mail not already in the sync.

    Frames with no push_queue id stay for the next sit until the desk opens the
    letter (hold/ack does not drop them). Mutates the sync list in place so a
    held peek keeps its row ids.
    """
    try:
        unread = _push.unread_mail_frames(cn, desk)
    except Exception:
        return sync if sync is not None else []
    if not unread:
        return sync if sync is not None else []
    base = sync if isinstance(sync, list) else list(sync or [])
    seen: set[int] = set()
    for item in base:
        if not isinstance(item, dict) or str(item.get("kind") or "") != "mail":
            continue
        try:
            seen.add(int(item.get("id") or 0))
        except (TypeError, ValueError):
            pass
    for frame in unread:
        try:
            mid = int(frame.get("id") or 0)
        except (TypeError, ValueError):
            continue
        if mid and mid not in seen:
            base.append(frame)
            seen.add(mid)
    return base


def connect_sync_frame(cn, desk: str, *, hold: bool = False) -> dict:
    """Connect sync plus this desk's holds. Holds are not queue items.

    An empty push queue stays an empty list. If the hold read fails, holds is [].
    hold=True (#831): the queue rows stay until ack_sync after the frame is sent.
    #949: unread mailbox mail (opened IS NULL) not already in the queue is merged
    into sync so a later connect still sees it after a short connect drained the
    push rows without opening the letter. Those frames omit time; connect-wait
    (card 1030) holds past them on the first sync and exits on push_queue work
    or a live HINT.
    """
    sync = _push._merge_unread_into_sync(cn, desk, _push.take_sync(cn, desk, hold=hold))
    holds: list = []
    try:
        from agent_coord.server.records import hold as rec_hold

        got = rec_hold.own(cn, desk)
        holds = got if isinstance(got, list) else []
    except Exception as e:
        _push._bc_log(f"hold own err desk={desk} err={e}")
        holds = []
    # F144: a sync does not end the desk's wake lease. A routine run connects once
    # per shell call; only mill wake-done or the lease timeout lets the next item POST.
    # The sync did hand over what was held back, so those no longer count.
    try:
        from agent_coord.server.wake import lease_synced

        lease_synced(desk, sync)
    except Exception:
        pass
    return {"kind": "sync", "sync": sync, "holds": holds, "wake": _push.wake_line(cn, desk), "hello": _push.hello_line(cn)}


def sp_stamp() -> str:
    """The SP stamp this pack ships: sp-<first 12 hex of its SQL digest> (#614, #867).
    The book's mill_sp_version() reads the same digest from MILL_SQL_STAMP."""
    try:
        from agent_coord.install.migrate import sql_digest

        return "sp-" + sql_digest()[:12]
    except Exception:
        return ""


def hello_line(cn) -> str:
    """#867: the pack's SP stamp against the office's (mill_hello, warn mode).
    'ok' on a match, else the SP's warn line. A failed check says so; connect goes on."""
    from agent_coord.server.records.db import call

    try:
        rows = call(cn, "mill_hello", [_push.sp_stamp() or None, "warn"])
    except Exception as e:
        _push._bc_log(f"mill_hello err={type(e).__name__}")
        return "check failed"
    row = rows[-1] if rows else {}
    if str(row.get("status") or "") == "ok":
        return "ok"
    return str(row.get("message") or row.get("status") or "").strip() or "check failed"


def wake_line(cn, desk: str) -> str:
    """Glanceable wake state (#618): 'webhook armed (host H)' or 'off'. Never the path or key."""
    try:
        from agent_coord.server.records import join as rec_join

        st = rec_join.wake_state(cn, desk)
    except Exception as e:
        _push._bc_log(f"wake state err desk={desk} err={type(e).__name__}")
        return "unknown"
    if st.get("armed"):
        on = ", wake on addressed" if st.get("wake_on") == "addressed" else ""
        line = f"webhook armed (host {st.get('host') or '?'}{on})"
        try:
            from agent_coord.server.wake import fail_note

            note = fail_note(desk)
        except Exception:
            note = ""
        return f"{line}; {note}" if note else line
    return "off"
