"""Request gate check and invite-key matching."""

from __future__ import annotations

import secrets
from typing import Any

import agent_coord.server.admin.door as _door


def check(token: str) -> bool:

    """True if this office may look. path is open. invite needs an active key.

    Expired / revoked keys fail (enforced). directory without an issuer is not armed (still path).

    directory or iam with an issuer opens for a human bearer whose hash is on file.

    """

    m = _door.mode()

    if m == "iam":

        from agent_coord.server.admin.human import allows

        return allows(token)

    if m == "directory":

        issuer = (_door._setting("directory_issuer") or "").strip()

        if not issuer:

            return True

        from agent_coord.server.admin.human import allows

        return allows(token)

    if m != "invite":

        return True

    plain = (token or "").strip()

    if not plain:

        return False

    row = _door.match_key(plain)

    if row is not None:

        return True

    # Board knows this token but it is revoked/expired -> fail closed (do not honor legacy hash).

    # Board unreadable (book down or query raised) -> fail closed too (#652).

    if _door._board_knows_token(plain) is not False:

        return False

    # Legacy single door.hash only when the token is not on the key board.

    path = _door.hash_path()

    if not path.is_file():

        return False

    got = path.read_text(encoding="utf-8").strip()

    if len(got) != 64:

        return False

    return secrets.compare_digest(got, _door._digest(plain))

def _board_knows_token(token: str) -> bool | None:

    """True if mill_invite has this token, False if it does not, None if the board cannot be read."""

    digest = _door._digest(token)

    cn = _door._db()

    if cn is None:

        return None

    try:

        cur = cn.cursor()

        try:

            cur.execute("SELECT 1 FROM mill_invite WHERE token_hash=%s LIMIT 1", (digest,))

            return cur.fetchone() is not None

        finally:

            cur.close()

    except Exception:

        return None

    finally:

        try:

            cn.close()

        except Exception:

            pass

def match_key(token: str) -> dict[str, Any] | None:

    """Return active (non-revoked, non-expired) key row for plaintext token, else None."""

    plain = (token or "").strip()

    if not plain:

        return None

    digest = _door._digest(plain)

    cn = _door._db()

    if cn is None:

        return None

    try:

        cur = cn.cursor(dictionary=True)

        try:

            cur.execute(

                "SELECT key_id, label, created_by, created_at, ttl_seconds, expires_at, revoked_at, enabled_at "

                "FROM mill_invite WHERE token_hash=%s LIMIT 1",

                (digest,),

            )

            row = cur.fetchone()

            if not row:

                return None

            if row.get("revoked_at"):

                return None

            if not row.get("enabled_at"):

                return None

            exp = row.get("expires_at")

            if exp is not None and exp < _door._now():

                return None

            return dict(row)

        finally:

            cur.close()

    except Exception:

        return None

    finally:

        try:

            cn.close()

        except Exception:

            pass
