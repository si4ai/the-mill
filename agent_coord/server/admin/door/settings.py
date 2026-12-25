"""Door mode, provider settings, TTL parsing, and DB helpers."""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import agent_coord.server.admin.door as _door


COOKIE = "factory-door"

COOKIE_KEY = "factory-door-key"

COOKIE_OIDC = "factory-door-oidc"

_MODES = ("path", "ip", "invite", "directory", "iam")

# Adapter name -> protocol. Unknown names treated as generic OIDC.

PROVIDERS = {

    "entra": "oidc",

    "ad": "ldap",

    "ldap": "ldap",

    "google": "oidc",

    "okta": "oidc",

    "ping": "oidc",

    "onelogin": "oidc",

    "auth0": "oidc",

    "oidc": "oidc",

    "saml": "saml",

    "keycloak": "oidc",

    "authentik": "oidc",

    "authelia": "oidc",

    "dex": "oidc",

    "fusionauth": "oidc",

    "ory": "oidc",

}

# the unit, when present, owns the spaces after the digits so those runs do not overlap.
_TTL_RE = re.compile(r"^\s*(\d+)\s*(?:([smhdw])\s*)?$", re.I)

# Host: door invite keys always expire; unset mint TTL -> 24h.

DEFAULT_INVITE_TTL = "24h"

def _invite_sp(cur, proc: str, args: tuple) -> int:
    """#867: an invite write is one SP call on the caller's cursor (commit stays with
    the caller). Returns the SP's row count column (0 when it returns none)."""
    cur.execute("CALL `%s`(%s)" % (proc, ",".join(["%s"] * len(args))), args)
    n = 0
    more = True
    while more:
        if getattr(cur, "with_rows", False):
            got = cur.fetchall()
            if got and not n and isinstance(got[0][0], int):
                n = int(got[0][0])
        nxt = getattr(cur, "nextset", None)
        more = bool(nxt and nxt())
    return n

def provider() -> str:

    """Configured IdP adapter. Empty/unknown -> oidc."""

    raw = str(_door._setting("directory_kind") or "entra").strip().lower()

    if raw in ("azure", "azuread", "aad", "microsoft"):

        raw = "entra"

    if raw in ("active-directory", "activedirectory"):

        raw = "ad"

    if raw in _door.PROVIDERS:

        return raw

    return "oidc"

def protocol() -> str:

    return _door.PROVIDERS.get(_door.provider(), "oidc")

def mode() -> str:

    raw = str(_door._setting("door") or "path").strip().lower()

    if raw in ("invite", "token", "link"):

        return "invite"

    if raw in ("ip", "cidr", "lan"):

        return "ip"

    if raw == "directory":

        return "directory"

    if raw in ("iam", "mill-iam"):

        return "iam"

    return "path"

def _setting(key: str) -> str:

    from agent_coord.config import settings



    return str(settings().get(key) or "")

def hash_path() -> Path:

    from agent_coord.config import config_path



    return config_path().parent / "door.hash"

def _digest(token: str) -> str:

    return hashlib.sha256((token or "").strip().encode("utf-8")).hexdigest()

def _now() -> datetime:

    return datetime.now(timezone.utc).replace(tzinfo=None)

def parse_ttl(raw: str | int | None) -> tuple[int | None, datetime | None]:

    """Return (ttl_seconds, expires_at). Empty/0/never = no expiry (set_key_ttl / Admin escape). Mint path defaults unset to DEFAULT_INVITE_TTL."""

    if raw is None or raw == "":

        return None, None

    if isinstance(raw, (int, float)):

        secs = int(raw)

        if secs <= 0:

            return None, None

        return secs, _door._now() + timedelta(seconds=secs)

    text = str(raw).strip().lower()

    if not text or text in ("0", "none", "never", "-"):

        return None, None

    m = _door._TTL_RE.match(text)

    if not m:

        raise ValueError("ttl must look like 3600, 7d, 24h, 30m, 90s (or 0/never)")

    n = int(m.group(1))

    unit = (m.group(2) or "s").lower()

    mult = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}.get(unit, 1)

    secs = n * mult

    if secs <= 0:

        return None, None

    return secs, _door._now() + timedelta(seconds=secs)

def _db():

    """Short-lived office connection for invite keys. None if office not up."""

    try:

        import mysql.connector



        from agent_coord.config import settings



        s = settings()

        return mysql.connector.connect(

            host=s["host"],

            port=int(s["port"]),

            user=s["user"],

            password=s["password"],

            database=s["database"],

            connection_timeout=5,

            autocommit=False,

        )

    except Exception:

        return None
