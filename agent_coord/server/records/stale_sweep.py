"""stale sweep for idle claimed cards and idle offline holds.

Finds and clears:
1. Claimed todo cards idle for >= idle_days (default 7 days) with no card update
   and no tw_start activity on that card within the window. Cleared via existing
   cmd_unclaim(volunteer_id, card_id) -> T7 (todo: claimed -> open / unclaim).
2. Held locks idle for >= idle_days (default 7 days) whose holding desk is
   offline (not seat_connected). Cleared via existing mill_hold_release_other ->
   H5 (hold: held -> free / hold_force).

Supports dry_run=True to preview candidates deterministically without mutating
any database row or writing any transition. No schema or index changes.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

STALE_IDLE_DAYS = 7
STALE_MAX_DAYS = 36500
DAYS_ERROR = f"--days must be an integer from 1 to {STALE_MAX_DAYS} (default: {STALE_IDLE_DAYS})"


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


def find_stale_claims(cn, *, idle_days: int = STALE_IDLE_DAYS, now: datetime | None = None) -> list[dict[str, Any]]:
    """Return claimed cards idle >= idle_days (no card update or tw_start in window), oldest first."""
    days = validate_days(idle_days)
    ref_now = now or _utcnow(cn)
    cur = cn.cursor(dictionary=True)
    try:
        cur.execute(
            "SELECT t.id, rn.name AS roster, JSON_UNQUOTE(JSON_EXTRACT(t.meta, '$.slug')) AS need,"
            " t.assigned_id AS volunteer_id, vn.name AS volunteer, t.updated,"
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
        out.append(
            {
                "id": int(r["id"]),
                "roster": str(r.get("roster") or ""),
                "need": str(r.get("need") or ""),
                "volunteer_id": int(r["volunteer_id"]),
                "volunteer": str(r.get("volunteer") or ""),
                "updated": _utc_iso(r.get("updated")),
                "idle_days": _age_days(r.get("updated"), ref_now),
            }
        )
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
            " COALESCE(a.updated, h.updated) AS since"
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
        out.append(
            {
                "id": int(r["id"]),
                "name": str(r.get("name") or ""),
                "holder_id": int(r["holder_id"]),
                "holder": holder,
                "since": _utc_iso(r.get("since")),
                "idle_days": _age_days(r.get("since"), ref_now),
                "connected": False,
            }
        )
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


def sweep_stale_claims_and_holds(
    cn,
    *,
    idle_days: int = STALE_IDLE_DAYS,
    dry_run: bool = False,
    actor: str = "",
) -> dict[str, Any]:
    """sweep stale claimed cards and idle offline holds.

    When dry_run=True, returns the preview lists without mutating any rows.
    When dry_run=False, unclaims each stale card via cmd_unclaim (T7) and
    releases each stale offline hold via mill_hold_release_other (H5), one
    transaction per item so a concurrent state change skips cleanly.
    """
    from agent_coord.server.records.db import call, request_tx
    from agent_coord.server.records.hold import delete_other, seat_connected

    days = validate_days(idle_days)
    now = _utcnow(cn)
    claims = find_stale_claims(cn, idle_days=days, now=now)
    holds = find_stale_holds(cn, idle_days=days, now=now)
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
    for item in claims:
        try:
            volunteer_id, card_id = int(item["volunteer_id"]), int(item["id"])

            def unclaim(volunteer_id=volunteer_id, card_id=card_id):
                return call(cn, "cmd_unclaim", [volunteer_id, card_id])

            request_tx(cn, unclaim)
            result["cleared_claims"] += 1
        except Exception as exc:
            fail("claim", item, str(exc) or type(exc).__name__)

    if holds:
        try:
            by_actor = _pick_sweep_actor(cn, actor)
        except Exception as exc:
            for item in holds:
                fail("hold", item, str(exc) or type(exc).__name__)
        else:
            for item in holds:
                holder = str(item["holder"])
                try:
                    if seat_connected(cn, holder):
                        result["skipped"].append({"kind": "hold", "id": int(item["id"]), "reason": "holder connected"})
                        continue
                    hold_id = int(item["id"])

                    def release(hold_id=hold_id, holder=holder):
                        return delete_other(cn, hold_id, by_actor, expect=holder)

                    rows = request_tx(cn, release)
                    ok = bool(rows and int(rows[0].get("ok", 0)) == 1)
                    if ok:
                        result["cleared_holds"] += 1
                    else:
                        why = str(rows[0].get("reason") or "skipped") if rows else "skipped"
                        if why in ("already free", "holder changed"):
                            result["skipped"].append({"kind": "hold", "id": int(item["id"]), "reason": why})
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
