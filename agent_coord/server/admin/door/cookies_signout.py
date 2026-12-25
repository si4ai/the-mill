"""Invite query parsing, session cookies, and sign-out helpers."""

from __future__ import annotations

from urllib.parse import parse_qs, urlencode, urlparse

import agent_coord.server.admin.door as _door


def invite_from_request(path: str, headers) -> str:

    """Query ?invite=, X-Mill-Invite, Bearer, or factory-door cookie."""

    qs = parse_qs(urlparse(path).query)

    raw = ((qs.get("invite") or [""])[0] or "").strip()

    if raw:

        return raw

    hdr = (headers.get("X-Mill-Invite") or "").strip()

    if hdr:

        return hdr

    auth = (headers.get("Authorization") or "").strip()

    if auth.lower().startswith("bearer "):

        return auth[7:].strip()

    for part in (headers.get("Cookie") or "").split(";"):

        key, _, val = part.strip().partition("=")

        if key == _door.COOKIE:

            return val.strip()

    return ""

def strip_invite_query(path: str) -> str:

    parsed = urlparse(path)

    qs = parse_qs(parsed.query, keep_blank_values=True)

    qs.pop("invite", None)

    query = urlencode(qs, doseq=True)

    out = parsed.path or "/"

    if query:

        out += "?" + query

    return out

def set_cookie_header(token: str) -> str:

    return f"{_door.COOKIE}={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000"

def set_key_cookie_header(key_id: str) -> str:

    return f"{_door.COOKIE_KEY}={key_id}; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000"

def logout_url() -> str:

    """Host directory_logout_url when it is an http(s) URL. Empty otherwise."""

    raw = (_door._setting("directory_logout_url") or "").strip()

    if not raw or any(ch.isspace() for ch in raw):

        return ""

    from urllib.parse import urlsplit

    parts = urlsplit(raw)

    if parts.scheme not in ("http", "https") or not parts.netloc:

        return ""

    return raw

def signout_href() -> str:

    """Logout URL for a directory or iam door. Invite, path, and ip have none."""

    if _door.mode() not in ("directory", "iam"):

        return ""

    return _door.logout_url()

def clear_session_headers() -> list[tuple[str, str]]:

    dead = "Path=/; HttpOnly; SameSite=Lax; Max-Age=0"

    return [

        ("Set-Cookie", f"{_door.COOKIE}=; {dead}"),

        ("Set-Cookie", f"{_door.COOKIE_KEY}=; {dead}"),

    ]

_SIGNOUT_OFF = 'class="wall-signout" data-signout="off"'

_SIGNOUT_ON = 'class="wall-signout" data-signout="on"'

def board_signout(html: str) -> str:

    """Show the wall Sign out control only when this office has a logout URL."""

    if not _door.signout_href():

        return html

    return html.replace(_door._SIGNOUT_OFF, _door._SIGNOUT_ON, 1)
