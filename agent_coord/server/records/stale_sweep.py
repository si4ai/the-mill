"""stale sweep for idle claimed cards and idle offline holds.

Finds and clears:
1. Claimed todo cards idle for >= idle_days (default 7 days) with no card update
   and no tw_start activity on that card within the window (regardless of whether
   the volunteer desk is connected). Rechecks card state, scanned timestamps,
   idle window, and recent tw_start under the card lock before calling
   cmd_unclaim(volunteer_id, card_id) -> T7 (todo: claimed -> open / unclaim).
2. Held locks idle for >= idle_days (default 7 days) whose holding desk is
   offline (not seat_connected). Rechecks holder seat, scanned grant
   (timestamp and key hash), and idle window under the seat and hold locks
   before calling mill_hold_release_other -> H5 (hold: held -> free / hold_force).

Supports dry_run=True to preview candidates deterministically without mutating
any database row or writing any transition. No schema or index changes.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

STALE_IDLE_DAYS = 7
STALE_MAX_DAYS = 36500
DAYS_ERROR = f"--days must be an integer from 1 to {STALE_MAX_DAYS} (default: {STALE_IDLE_DAYS})"

_CLAIM_SKIP_REASONS = frozenset(
    {
        "card deleted",
        "not claimed",
        "volunteer changed",
        "card updated",
        "claim changed",
        "card not idle",
        "recent tw_start",
    }
)

_HOLD_SKIP_REASONS = frozenset(
    {
        "already free",
        "holder changed",
        "holder connected",
        "hold grant changed",
        "hold not idle",
    }
)


def validate_days(value: Any) -> int:
    try:
        days = int(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(DAYS_ERROR) from None
    if isinstance(value, bool) or (not isinstance(value, str) and days != value):
        raise ValueError(DAYS_ERROR)
    if not 1 <= days <= STALE_MAX_DAYS:
        raise ValueError(DAYS_ERROR)
    return days


def _utc_iso(raw: Any) -> str | None:
    if raw is None:
        return None
    if isinstance(raw, datetime):
        dt = raw.replace(tzinfo=timezone.utc) if raw.tzinfo is None else raw.astimezone(timezone.utc)
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    return str(raw)


def _ts_key(raw: Any) -> str | None:
    """normalize a DATETIME(6) or ISO timestamp to microsecond precision for race guards."""
    if raw is None:
        return None
    if isinstance(raw, datetime):
        dt = raw.replace(tzinfo=timezone.utc) if raw.tzinfo is None else raw.astimezone(timezone.utc)
        return dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    s = str(raw).strip()
    if not s:
        return None
    norm = s.replace("T", " ").replace("Z", "").split("+")[0].strip()
    try:
        dt = datetime.fromisoformat(norm).replace(tzinfo=timezone.utc)
        return dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    except ValueError:
        return s


def _age_days(raw: Any, now: datetime) -> float:
    if isinstance(raw, datetime):
        dt = raw.replace(tzinfo=None) if raw.tzinfo else raw
    else:
        s = str(raw or "").strip().replace("T", " ").replace("Z", "").split("+")[0].strip()
        try:
            dt = datetime.fromisoformat(s)
        except ValueError:
            return 0.0
        if dt.tzinfo:
            dt = dt.replace(tzinfo=None)
    return round(max(0.0, (now - dt).total_seconds() / 86400.0), 2)


def _utcnow(cn) -> datetime:
    cur = cn.cursor(dictionary=True)
    try:
        cur.execute("SELECT UTC_TIMESTAMP(6) AS now")
        row = cur.fetchone()
        raw = row["now"] if row else None
        if isinstance(raw, datetime):
            return raw.replace(tzinfo=None) if raw.tzinfo else raw
    finally:
        cur.close()
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _seat_row_connected(row: dict[str, Any] | None) -> bool:
    if not row:
        return False
    tc = row.get("time_connect")
    td = row.get("time_disconnect")
    if tc is None:
        return False
    return td is None or tc >= td


def find_stale_claims(cn, *, idle_days: int = STALE_IDLE_DAYS, now: datetime | None = None) -> list[dict[str, Any]]:
    """Return claimed cards idle >= idle_days (no card update or tw_start in window), oldest first.

    Claim staleness is based on card activity (todo.updated and tw_start), not
    whether the volunteer desk is currently connected.
    """
    days = validate_days(idle_days)
    ref_now = now or _utcnow(cn)
    cur = cn.cursor(dictionary=True)
    try:
        cur.execute(
            "SELECT t.id, rn.name AS roster, JSON_UNQUOTE(JSON_EXTRACT(t.meta, '$.slug')) AS need,"
            " t.assigned_id AS volunteer_id, vn.name AS volunteer, t.updated, t.claimed_at,"
            " (SELECT MAX(s.at) FROM transition s"
            "   WHERE s.activity_type = 'doing' AND s.reason = 'tw_start'"
            "     AND s.desk_id = t.assigned_id"
            "     AND s.at >= UTC_TIMESTAMP(6) - INTERVAL %s DAY"
            "     AND CAST(JSON_UNQUOTE(JSON_EXTRACT(s.meta, '$.card')) AS UNSIGNED) = t.id) AS recent_tw_at"
            " FROM todo t"
            " JOIN activity a ON a.type = 'todo' AND a.id = t.id AND a.deleted IS NULL"
            " JOIN name rn ON rn.id = t.roster_id"
            " LEFT JOIN name vn ON vn.id = t.assigned_id"
            " WHERE t.status = 'claimed' AND t.assigned_id IS NOT NULL"
            "   AND t.updated <= UTC_TIMESTAMP(6) - INTERVAL %s DAY"
            " ORDER BY t.updated ASC, t.id ASC",
            (days, days),
        )
        rows = list(cur.fetchall())
    finally:
        cur.close()
    out: list[dict[str, Any]] = []
    for r in rows:
        if r.get("recent_tw_at") is not None:
            continue
        item: dict[str, Any] = {
            "id": int(r["id"]),
            "roster": str(r.get("roster") or ""),
            "need": str(r.get("need") or ""),
            "volunteer_id": int(r["volunteer_id"]),
            "volunteer": str(r.get("volunteer") or ""),
            "updated": _utc_iso(r.get("updated")),
            "idle_days": _age_days(r.get("updated"), ref_now),
        }
        if "claimed_at" in r:
            item["claimed_at"] = _utc_iso(r.get("claimed_at"))
        updated_key = _ts_key(r.get("updated"))
        claimed_key = _ts_key(r.get("claimed_at"))
        if updated_key is not None or claimed_key is not None:
            item["_guard"] = {
                "updated": updated_key,
                "claimed_at": claimed_key,
            }
        out.append(item)
    return out


def find_stale_holds(cn, *, idle_days: int = STALE_IDLE_DAYS, now: datetime | None = None) -> list[dict[str, Any]]:
    """Return held locks idle >= idle_days whose holding desk is offline, oldest first."""
    from agent_coord.server.records.hold import seat_connected

    days = validate_days(idle_days)
    ref_now = now or _utcnow(cn)
    cur = cn.cursor(dictionary=True)
    try:
        cur.execute(
            "SELECT h.id, rn.name AS name, h.desk_id AS holder_id, dn.name AS holder,"
            " COALESCE(a.updated, h.updated) AS since, MILL_HOLD_KH(h.id) AS key_hash"
            " FROM hold h"
            " JOIN activity a ON a.type = 'hold' AND a.id = h.id AND a.deleted IS NULL"
            " JOIN name rn ON rn.id = h.resource_id"
            " JOIN name dn ON dn.id = h.desk_id AND dn.type = 'desk'"
            " WHERE h.desk_id IS NOT NULL"
            "   AND COALESCE(a.updated, h.updated) <= UTC_TIMESTAMP(6) - INTERVAL %s DAY"
            " ORDER BY COALESCE(a.updated, h.updated) ASC, h.id ASC",
            (days,),
        )
        rows = list(cur.fetchall())
    finally:
        cur.close()
    out: list[dict[str, Any]] = []
    for r in rows:
        holder = str(r.get("holder") or "")
        if not holder or seat_connected(cn, holder):
            continue
        item: dict[str, Any] = {
            "id": int(r["id"]),
            "name": str(r.get("name") or ""),
            "holder_id": int(r["holder_id"]),
            "holder": holder,
            "since": _utc_iso(r.get("since")),
            "idle_days": _age_days(r.get("since"), ref_now),
            "connected": False,
        }
        since_key = _ts_key(r.get("since"))
        key_hash = r.get("key_hash")
        if since_key is not None or key_hash is not None:
            item["_guard"] = {
                "since": since_key,
                "key_hash": str(key_hash) if key_hash is not None else None,
            }
        out.append(item)
    return out


def _pick_sweep_actor(cn, actor: str = "") -> str:
    """Resolve an Admin/System actor desk name for mill_hold_release_other."""
    given = str(actor or "").strip()
    if given:
        return given
    cur = cn.cursor(dictionary=True)
    try:
        cur.execute(
            "SELECT n.name FROM member m"
            " JOIN name r ON r.id = m.name_id AND r.type = 'roster' AND r.name = 'Admin'"
            " JOIN name n ON n.id = m.desk_id AND n.type = 'desk' AND n.deleted IS NULL"
            " JOIN seat s ON s.desk_id = n.id"
            " ORDER BY n.id ASC LIMIT 1"
        )
        row = cur.fetchone()
        if row and row.get("name"):
            return str(row["name"])
    finally:
        cur.close()
    return "System"


def _unclaim_stale_card_tx(
    cn,
    *,
    card_id: int,
    volunteer_id: int,
    idle_days: int,
    expect_updated: str | None,
    expect_claimed_at: str | None,
) -> dict[str, Any]:
    """conditionally unclaim a scanned stale card inside an open request_tx.

    Locks seat then todo FOR UPDATE (matching cmd_unclaim lock order), rechecks
    volunteer, scanned updated/claimed_at timestamps, idle threshold, and recent
    tw_start before invoking cmd_unclaim (T7). Closes SPIN S94-S95.
    """
    from agent_coord.server.records.db import call

    cur = cn.cursor(dictionary=True)
    try:
        cur.execute("SELECT id FROM seat WHERE desk_id = %s FOR UPDATE", (volunteer_id,))
        cur.fetchone()
        cur.execute(
            "SELECT t.status, t.assigned_id, t.updated, t.claimed_at,"
            " (t.updated <= UTC_TIMESTAMP(6) - INTERVAL %s DAY) AS is_idle"
            " FROM todo t"
            " JOIN activity a ON a.type = 'todo' AND a.id = t.id AND a.deleted IS NULL"
            " WHERE t.id = %s"
            " FOR UPDATE",
            (idle_days, card_id),
        )
        row = cur.fetchone()
        if not row:
            return {"ok": 0, "reason": "card deleted"}
        if str(row.get("status") or "") != "claimed" or row.get("assigned_id") is None:
            return {"ok": 0, "reason": "not claimed"}
        if int(row["assigned_id"]) != volunteer_id:
            return {"ok": 0, "reason": "volunteer changed"}
        if expect_updated is not None and _ts_key(row.get("updated")) != expect_updated:
            return {"ok": 0, "reason": "card updated"}
        if expect_claimed_at is not None and _ts_key(row.get("claimed_at")) != expect_claimed_at:
            return {"ok": 0, "reason": "claim changed"}
        if not bool(row.get("is_idle")):
            return {"ok": 0, "reason": "card not idle"}
        cur.execute(
            "SELECT 1 AS hit FROM transition s"
            " WHERE s.activity_type = 'doing' AND s.reason = 'tw_start'"
            "   AND s.desk_id = %s"
            "   AND s.at >= UTC_TIMESTAMP(6) - INTERVAL %s DAY"
            "   AND CAST(JSON_UNQUOTE(JSON_EXTRACT(s.meta, '$.card')) AS UNSIGNED) = %s"
            " LIMIT 1",
            (volunteer_id, idle_days, card_id),
        )
        if cur.fetchone() is not None:
            return {"ok": 0, "reason": "recent tw_start"}
    finally:
        cur.close()

    call(cn, "cmd_unclaim", [volunteer_id, card_id])
    return {"ok": 1, "reason": ""}


def _release_stale_hold_tx(
    cn,
    *,
    hold_id: int,
    holder_id: int,
    holder: str,
    by_actor: str,
    idle_days: int,
    expect_since: str | None,
    expect_kh: str | None,
) -> list[dict[str, Any]]:
    """conditionally release a scanned stale hold inside an open request_tx.

    Locks holder and actor seats in desk_id order, then locks the hold row FOR UPDATE,
    rechecking holder offline state, holder id, scanned grant (since + key hash),
    and idle threshold before invoking mill_hold_release_other (H5). Closes SPIN S90-S92.
    """
    from agent_coord.server.records.hold import delete_other

    cur = cn.cursor(dictionary=True)
    try:
        cur.execute(
            "SELECT j.desk_id, j.time_connect, j.time_disconnect"
            " FROM seat j"
            " JOIN name n ON n.id = j.desk_id AND n.type = 'desk' AND n.deleted IS NULL"
            " WHERE j.desk_id = %s OR n.name = %s"
            " ORDER BY j.desk_id ASC"
            " FOR UPDATE",
            (holder_id, by_actor),
        )
        seat_rows = list(cur.fetchall())
        holder_seat = next((s for s in seat_rows if int(s["desk_id"]) == holder_id), None)
        if _seat_row_connected(holder_seat):
            return [{"ok": 0, "reason": "holder connected"}]

        cur.execute(
            "SELECT h.desk_id, COALESCE(a.updated, h.updated) AS since,"
            " (COALESCE(a.updated, h.updated) <= UTC_TIMESTAMP(6) - INTERVAL %s DAY) AS is_idle,"
            " MILL_HOLD_KH(h.id) AS key_hash"
            " FROM hold h"
            " JOIN activity a ON a.type = 'hold' AND a.id = h.id AND a.deleted IS NULL"
            " WHERE h.id = %s"
            " FOR UPDATE",
            (idle_days, hold_id),
        )
        row = cur.fetchone()
        if not row or row.get("desk_id") is None:
            return [{"ok": 0, "reason": "already free"}]
        if int(row["desk_id"]) != holder_id:
            return [{"ok": 0, "reason": "holder changed"}]
        if expect_since is not None and _ts_key(row.get("since")) != expect_since:
            return [{"ok": 0, "reason": "hold grant changed"}]
        if expect_kh is not None and row.get("key_hash") != expect_kh:
            return [{"ok": 0, "reason": "hold grant changed"}]
        if not bool(row.get("is_idle")):
            return [{"ok": 0, "reason": "hold not idle"}]
    finally:
        cur.close()

    return delete_other(cn, hold_id, by_actor, expect=holder)


def sweep_stale_claims_and_holds(
    cn,
    *,
    idle_days: int = STALE_IDLE_DAYS,
    dry_run: bool = False,
    actor: str = "",
) -> dict[str, Any]:
    """sweep stale claimed cards and idle offline holds.

    When dry_run=True, returns the preview lists without mutating any rows.
    When dry_run=False, rechecks each scanned item under its row locks inside
    a per-item transaction before unclaiming (T7) or releasing (H5).
    """
    from agent_coord.server.records.db import request_tx

    days = validate_days(idle_days)
    now = _utcnow(cn)
    raw_claims = find_stale_claims(cn, idle_days=days, now=now)
    raw_holds = find_stale_holds(cn, idle_days=days, now=now)

    claim_guards: list[dict[str, Any]] = []
    claims: list[dict[str, Any]] = []
    for item in raw_claims:
        copy = dict(item)
        guard = copy.pop("_guard", None) or {}
        if "updated" not in guard and copy.get("updated") is not None:
            guard = dict(guard, updated=_ts_key(copy.get("updated")))
        if "claimed_at" not in guard and copy.get("claimed_at") is not None:
            guard = dict(guard, claimed_at=_ts_key(copy.get("claimed_at")))
        claims.append(copy)
        claim_guards.append(guard)

    hold_guards: list[dict[str, Any]] = []
    holds: list[dict[str, Any]] = []
    for item in raw_holds:
        copy = dict(item)
        guard = copy.pop("_guard", None) or {}
        if "since" not in guard and copy.get("since") is not None:
            guard = dict(guard, since=_ts_key(copy.get("since")))
        holds.append(copy)
        hold_guards.append(guard)

    result: dict[str, Any] = {
        "ok": True,
        "dry_run": bool(dry_run),
        "idle_days": days,
        "claims": claims,
        "holds": holds,
        "cleared_claims": 0,
        "cleared_holds": 0,
        "skipped": [],
    }
    if dry_run:
        return result

    failed: list[str] = []

    def fail(kind: str, item: dict[str, Any], reason: str) -> None:
        item_id = int(item["id"])
        result["skipped"].append({"kind": kind, "id": item_id, "reason": reason[:160]})
        failed.append(f"{kind} {item_id}: {reason[:160]}")

    cn.commit()  # end read snapshot before per-item write transactions
    for item, guard in zip(claims, claim_guards):
        try:
            volunteer_id, card_id = int(item["volunteer_id"]), int(item["id"])
            expect_updated = guard.get("updated")
            expect_claimed_at = guard.get("claimed_at")

            def unclaim(
                volunteer_id=volunteer_id,
                card_id=card_id,
                expect_updated=expect_updated,
                expect_claimed_at=expect_claimed_at,
            ):
                return _unclaim_stale_card_tx(
                    cn,
                    card_id=card_id,
                    volunteer_id=volunteer_id,
                    idle_days=days,
                    expect_updated=expect_updated,
                    expect_claimed_at=expect_claimed_at,
                )

            outcome = request_tx(cn, unclaim)
            if outcome and int(outcome.get("ok", 0)) == 1:
                result["cleared_claims"] += 1
            else:
                why = str((outcome or {}).get("reason") or "skipped")
                if why in _CLAIM_SKIP_REASONS:
                    result["skipped"].append({"kind": "claim", "id": card_id, "reason": why})
                else:
                    fail("claim", item, f"claim was not unclaimed: {why}")
        except Exception as exc:
            fail("claim", item, str(exc) or type(exc).__name__)

    if holds:
        try:
            by_actor = _pick_sweep_actor(cn, actor)
        except Exception as exc:
            for item in holds:
                fail("hold", item, str(exc) or type(exc).__name__)
        else:
            for item, guard in zip(holds, hold_guards):
                holder = str(item["holder"])
                try:
                    hold_id = int(item["id"])
                    holder_id = int(item["holder_id"])
                    expect_since = guard.get("since")
                    expect_kh = guard.get("key_hash")

                    def release(
                        hold_id=hold_id,
                        holder_id=holder_id,
                        holder=holder,
                        expect_since=expect_since,
                        expect_kh=expect_kh,
                    ):
                        return _release_stale_hold_tx(
                            cn,
                            hold_id=hold_id,
                            holder_id=holder_id,
                            holder=holder,
                            by_actor=by_actor,
                            idle_days=days,
                            expect_since=expect_since,
                            expect_kh=expect_kh,
                        )

                    rows = request_tx(cn, release)
                    ok = bool(rows and int(rows[0].get("ok", 0)) == 1)
                    if ok:
                        result["cleared_holds"] += 1
                    else:
                        why = str(rows[0].get("reason") or "skipped") if rows else "skipped"
                        if why in _HOLD_SKIP_REASONS:
                            result["skipped"].append({"kind": "hold", "id": hold_id, "reason": why})
                        else:
                            fail("hold", item, f"hold was not released: {why}")
                except Exception as exc:
                    fail("hold", item, str(exc) or type(exc).__name__)

    if failed:
        result["ok"] = False
        result["failed"] = len(failed)
        result["error"] = f"sweep-stale: {len(failed)} item(s) failed: " + "; ".join(failed)
        result["next"] = (
            "Run mill sweep-stale --dry-run to preview remaining items, then retry; "
            "clear individual items with mill unclaim ROSTER NEED or mill drop NAME."
        )
    return result
