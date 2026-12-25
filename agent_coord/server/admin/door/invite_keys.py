"""Invite key listing, TTL updates, revocation, and join recording."""

from __future__ import annotations

from typing import Any

import agent_coord.server.admin.door as _door


def list_keys(*, include_revoked: bool = True) -> list[dict[str, Any]]:

    """List invite keys with join counts and status (active|expired|revoked)."""

    cn = _door._db()

    if cn is None:

        return []

    now = _door._now()

    try:

        cur = cn.cursor(dictionary=True)

        try:

            cur.execute(

                "SELECT k.key_id, k.label, k.created_by, k.created_at, k.ttl_seconds, "

                "k.expires_at, k.revoked_at, k.enabled_at, "

                "COALESCE(j.joins, 0) AS joins "

                "FROM mill_invite k "

                "LEFT JOIN ("

                "  SELECT key_id, COUNT(*) AS joins FROM mill_invite_join GROUP BY key_id"

                ") j ON j.key_id = k.key_id "

                "ORDER BY k.created_at DESC"

            )

            rows = list(cur.fetchall() or [])

            cur.execute(

                "SELECT key_id, party, party_id, created FROM mill_invite_join ORDER BY created"

            )

            parties = {}

            for jr in cur.fetchall() or []:

                kid = str(jr.get("key_id") or "")

                created = jr.get("created")

                if hasattr(created, "isoformat"):

                    created = created.isoformat(sep=" ")

                parties.setdefault(kid, []).append({

                    "party": jr.get("party") or "",

                    "party_id": jr.get("party_id") or "",

                    "created": created or "",

                })

        finally:

            cur.close()

    except Exception:

        return []

    finally:

        try:

            cn.close()

        except Exception:

            pass

    out: list[dict[str, Any]] = []

    for row in rows:

        r = dict(row)

        revoked = r.get("revoked_at")

        exp = r.get("expires_at")

        if revoked:

            status = "revoked"

        elif exp is not None and exp < now:

            status = "expired"

        elif not r.get("enabled_at"):

            status = "pending"

        else:

            status = "active"

        if not include_revoked and status == "revoked":

            continue

        r["status"] = status

        r["parties"] = parties.get(str(r.get("key_id") or ""), [])

        for k in ("created_at", "expires_at", "revoked_at", "enabled_at"):

            v = r.get(k)

            if hasattr(v, "isoformat"):

                r[k] = v.isoformat(sep=" ")

        out.append(r)

    return out

def set_key_ttl(key_id: str, ttl: str | int | None) -> dict[str, Any]:

    kid = (key_id or "").strip().lower()

    if not kid:

        raise ValueError("key_id required")

    ttl_s, expires = _door.parse_ttl(ttl)

    cn = _door._db()

    if cn is None:

        raise RuntimeError("office DB not reachable")

    try:

        cur = cn.cursor()

        try:

            n = _door._invite_sp(cur, "cmd_invite_ttl", (kid, ttl_s))

            cn.commit()

        except Exception:

            cn.rollback()

            raise

        finally:

            cur.close()

    finally:

        cn.close()

    if not n:

        raise ValueError(f"key {kid} not found or revoked")

    return {

        "ok": True,

        "key_id": kid,

        "ttl_seconds": ttl_s,

        "expires_at": expires.isoformat(sep=" ") if expires else None,

    }

def revoke_key(key_id: str) -> dict[str, Any]:

    """Revoke a key and list the parties that joined via it."""

    kid = (key_id or "").strip().lower()

    if not kid:

        raise ValueError("key_id required")

    cn = _door._db()

    if cn is None:

        raise RuntimeError("office DB not reachable")

    humans: list[str] = []

    agents: list[str] = []

    try:

        cur = cn.cursor()

        try:

            n = _door._invite_sp(cur, "cmd_invite_revoke", (kid,))

            cur.execute(

                "SELECT party, party_id FROM mill_invite_join WHERE key_id=%s",

                (kid,),

            )

            for party, party_id in cur.fetchall() or []:

                if party == "human":

                    humans.append(party_id)

                elif party == "agent":

                    agents.append(party_id)

            cn.commit()

        except Exception:

            cn.rollback()

            raise

        finally:

            cur.close()

    finally:

        cn.close()

    if not n:

        raise ValueError(f"key {kid} not found or already revoked")

    return {

        "ok": True,

        "key_id": kid,

        "status": "revoked",

        "cohort_humans": humans,

        "cohort_agents": agents,

        "note": "TTL expire is enforced on door check; revoke drops the key.",

    }

def record_join(key_id: str, party: str, party_id: str) -> bool:

    """Attribute a human/agent join to an invite key (idempotent)."""

    kid = (key_id or "").strip().lower()

    who = (party_id or "").strip()

    kind = (party or "human").strip().lower()

    if not kid or not who:

        return False

    if kind not in ("human", "agent"):

        kind = "human"

    cn = _door._db()

    if cn is None:

        return False

    try:

        cur = cn.cursor()

        try:

            _door._invite_sp(cur, "cmd_invite_join_record", (kid, kind, who))

            cn.commit()

            return True

        except Exception:

            cn.rollback()

            return False

        finally:

            cur.close()

    finally:

        try:

            cn.close()

        except Exception:

            pass

def ensure_ootb_invite(*, created_by: str = "installer") -> dict[str, Any]:

    """OOTB: mint default invite key if none active; installer is default admin."""

    who = (created_by or "installer").strip() or "installer"

    active = [k for k in _door.list_keys() if k.get("status") == "active"]

    if active:

        row = dict(active[0])

        row["token"] = None

        row["invite_path"] = "/?invite=<existing-active-key>"

        row["minted"] = False

        row["admin"] = who

        return row

    minted = _door.mint_key(label="ootb", created_by=who, ttl="30d", sync_legacy=True)

    minted["minted"] = True

    minted["admin"] = who

    return minted
