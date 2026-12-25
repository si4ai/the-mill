"""Invite key minting and activation."""

from __future__ import annotations

import os
import secrets
from typing import Any

import agent_coord.server.admin.door as _door


def _new_key_id() -> str:

    return secrets.token_hex(4)

def mint() -> str:

    """Rotate the legacy office invite hash. Also mints a key-board row. Prints once."""

    token = secrets.token_urlsafe(24)

    path = _door.hash_path()

    path.parent.mkdir(parents=True, exist_ok=True)

    path.write_text(_door._digest(token) + "\n", encoding="utf-8")

    try:

        os.chmod(path, 0o600)

    except OSError:

        pass

    try:

        _door.mint_key(token=token, label="rotated", created_by="door", sync_legacy=False)

    except Exception:

        pass

    return token

def _invite_path_with_ca(plain: str) -> str:
    """Build /?invite=TOKEN[&ca=FP] when the office CA PEM is present."""
    token = (plain or "").strip()
    path = "/?invite=" + token if token else "/?invite=<token>"
    try:
        from agent_coord.client.http import ca_fingerprint, mill_ca_file, parse_mill_ca_pem

        ca = mill_ca_file()
        if ca.is_file():
            pem = parse_mill_ca_pem(ca.read_text(encoding="utf-8"))
            fp = ca_fingerprint(pem or "") if pem else ""
            if fp:
                return path + "&ca=" + fp
    except Exception:
        pass
    return path

def mint_key(

    *,

    label: str = "",

    ttl: str | int | None = None,

    created_by: str = "",

    token: str | None = None,

    sync_legacy: bool = True,

) -> dict[str, Any]:

    """Mint an invite key onto the board. Plaintext token printed once.

    Unset/empty ttl defaults to 24h (keys should always expire).

    Explicit 0/never remains an Admin escape (no expiry).

    """

    if ttl is None or (isinstance(ttl, str) and not str(ttl).strip()):

        ttl = _door.DEFAULT_INVITE_TTL

    ttl_s, expires = _door.parse_ttl(ttl)

    plain = (token or secrets.token_urlsafe(24)).strip()

    key_id = _door._new_key_id()

    digest = _door._digest(plain)

    lab = (label or "").strip()[:64]

    by = (created_by or "").strip()[:64]

    cn = _door._db()

    if cn is None:

        raise RuntimeError("office DB not reachable; run init first")

    try:

        cur = cn.cursor()

        try:

            _door._invite_sp(cur, "cmd_invite_create", (key_id, digest, lab, by, ttl_s))

            cn.commit()

        except Exception:

            cn.rollback()

            raise

        finally:

            cur.close()

    finally:

        cn.close()

    if sync_legacy:

        path = _door.hash_path()

        path.parent.mkdir(parents=True, exist_ok=True)

        if not path.is_file() or not path.read_text(encoding="utf-8").strip():

            path.write_text(digest + "\n", encoding="utf-8")

            try:

                os.chmod(path, 0o600)

            except OSError:

                pass

    return {

        "ok": True,

        "key_id": key_id,

        "token": plain,

        "label": lab,

        "created_by": by,

        "ttl_seconds": ttl_s,

        "expires_at": expires.isoformat(sep=" ") if expires else None,

        "invite_path": _door._invite_path_with_ca(plain),

        "status": "pending",

    }

def enable_key(key_id: str) -> dict[str, Any]:

    """Host: enable a pending mill_invite so mill join can finish."""

    kid = (key_id or "").strip().lower()

    if not kid:

        return {"ok": False, "error": "key_id required"}

    cn = _door._db()

    if cn is None:

        return {"ok": False, "error": "office DB not reachable"}

    try:

        cur = cn.cursor()

        try:

            n = _door._invite_sp(cur, "cmd_invite_enable", (kid,))

            cn.commit()

        except Exception:

            cn.rollback()

            raise

        finally:

            cur.close()

    finally:

        cn.close()

    if n:

        return {"ok": True, "key_id": kid, "status": "active"}

    return {"ok": False, "key_id": kid, "error": "not pending (unknown, already enabled, or revoked)"}
