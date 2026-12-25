"""OIDC login redirect, callback verification, and JWKS cache."""

from __future__ import annotations

import base64
import hashlib
import secrets
from typing import Any

import agent_coord.server.admin.door as _door


_JWKS: dict[str, Any] = {}

def _redirect_uri() -> str:

    base = (_door._setting("mill_url") or "").strip().rstrip("/")

    if not base:

        return ""

    return base + "/mill/oidc/callback"

def _oidc_cookie(cookie: str) -> tuple[str, str, str]:

    """State, nonce and PKCE verifier from the login cookie, or three empty strings."""

    for part in (cookie or "").split(";"):

        key, _, val = part.strip().partition("=")

        if key == _door.COOKIE_OIDC:

            bits = val.strip().split(".")

            if len(bits) == 3 and all(bits):

                return bits[0], bits[1], bits[2]

    return "", "", ""

def clear_oidc_cookie_header() -> str:

    return f"{_door.COOKIE_OIDC}=; Path=/mill/oidc/callback; HttpOnly; SameSite=Lax; Max-Age=0"

def login_redirect() -> tuple[str, str]:

    """Browser location and login cookie for a directory or iam office. Empty if the issuer is not armed.

    The cookie binds the callback to this browser for ten minutes: state, nonce and the PKCE verifier.

    """

    issuer = (_door._setting("directory_issuer") or "").strip()

    client_id = (_door._setting("directory_client_id") or "").strip()

    redirect_uri = _door._redirect_uri()

    if _door.mode() not in ("directory", "iam") or not issuer or not client_id or not redirect_uri:

        return "", ""

    from agent_coord.server.admin.oidc import authorize_url, discovery

    state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))

    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")

    try:

        loc = authorize_url(discovery(issuer), client_id, redirect_uri, state, nonce=nonce, code_challenge=challenge)

    except Exception:

        return "", ""

    cookie = f"{_door.COOKIE_OIDC}={state}.{nonce}.{verifier}; Path=/mill/oidc/callback; HttpOnly; SameSite=Lax; Max-Age=600"

    return loc, cookie

def complete_login(code: str, state: str, cookie: str) -> str:

    """Trade ?code= for the id token when ?state= matches the login cookie.

    The PKCE verifier goes to the token endpoint, and the id token must carry the login nonce.

    """

    issuer = (_door._setting("directory_issuer") or "").strip()

    client_id = (_door._setting("directory_client_id") or "").strip()

    secret = (_door._setting("directory_client_secret") or "").strip()

    redirect_uri = _door._redirect_uri()

    if not issuer or not client_id or not secret or not redirect_uri or not (code or "").strip():

        return ""

    want, nonce, verifier = _door._oidc_cookie(cookie)

    if not want or not secrets.compare_digest(want.encode(), (state or "").strip().encode()):

        return ""

    from agent_coord.server.admin.oidc import discovery, exchange_code, fetch_jwks, verify_token

    try:

        tokens = exchange_code(

            discovery(issuer),

            client_id=client_id,

            client_secret=secret,

            code=code.strip(),

            redirect_uri=redirect_uri,

            code_verifier=verifier,

        )

        token = str(tokens.get("id_token") or "").strip()

        jwks = _door._JWKS.get(issuer)

        if jwks is None:

            jwks = fetch_jwks(issuer)

            _door._JWKS[issuer] = jwks

        verify_token(token, issuer=issuer, audience=client_id, jwks=jwks, nonce=nonce)

    except Exception:

        return ""

    return token
