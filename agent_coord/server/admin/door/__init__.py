"""Office door (port). Adapters plug in; Coord never talks to Entra.



path = house, no login.

invite = one or more office invite keys (mint / TTL / revoke cohort).

directory = company IdP (OIDC/LDAP/SAML) - stub only this ship.

iam = same IdP products when there is no office directory.

Mill does not implement salt/reset/SMS. Plug Keycloak/Authentik/etc.

"""

from __future__ import annotations

from .settings import (
    COOKIE,
    COOKIE_KEY,
    COOKIE_OIDC,
    _MODES,
    PROVIDERS,
    _TTL_RE,
    DEFAULT_INVITE_TTL,
    _invite_sp,
    provider,
    protocol,
    mode,
    _setting,
    hash_path,
    _digest,
    _now,
    parse_ttl,
    _db,
)
from .oidc_login import (
    _JWKS,
    _redirect_uri,
    _oidc_cookie,
    clear_oidc_cookie_header,
    login_redirect,
    complete_login,
)
from .token_check import (
    check,
    _board_knows_token,
    match_key,
)
from .invite_mint import (
    _new_key_id,
    mint,
    _invite_path_with_ca,
    mint_key,
    enable_key,
)
from .invite_keys import (
    list_keys,
    set_key_ttl,
    revoke_key,
    record_join,
    ensure_ootb_invite,
)
from .board_door import (
    board_packet,
    set_door,
)
from .cookies_signout import (
    invite_from_request,
    strip_invite_query,
    set_cookie_header,
    set_key_cookie_header,
    logout_url,
    signout_href,
    clear_session_headers,
    _SIGNOUT_OFF,
    _SIGNOUT_ON,
    board_signout,
)

__all__ = [
    "COOKIE",
    "COOKIE_KEY",
    "COOKIE_OIDC",
    "_MODES",
    "PROVIDERS",
    "_TTL_RE",
    "DEFAULT_INVITE_TTL",
    "_invite_sp",
    "provider",
    "protocol",
    "mode",
    "_setting",
    "hash_path",
    "_digest",
    "_now",
    "parse_ttl",
    "_db",
    "_JWKS",
    "_redirect_uri",
    "_oidc_cookie",
    "clear_oidc_cookie_header",
    "login_redirect",
    "complete_login",
    "check",
    "_board_knows_token",
    "match_key",
    "_new_key_id",
    "mint",
    "_invite_path_with_ca",
    "mint_key",
    "enable_key",
    "list_keys",
    "set_key_ttl",
    "revoke_key",
    "record_join",
    "ensure_ootb_invite",
    "board_packet",
    "set_door",
    "invite_from_request",
    "strip_invite_query",
    "set_cookie_header",
    "set_key_cookie_header",
    "logout_url",
    "signout_href",
    "clear_session_headers",
    "_SIGNOUT_OFF",
    "_SIGNOUT_ON",
    "board_signout",
]
