# -*- coding: utf-8 -*-
"""invite/seat/desk URL parsing and mill CA PEM fetching and fingerprinting."""
from __future__ import annotations

import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from agent_coord.config import mill_home, settings
from agent_coord.helpers.errors import CoordError
from agent_coord.helpers.ident import slug
from agent_coord.client.tokens import (
    read_session_token,
    resolve_desk_owner,
    write_active_desk,
    write_session_token,
)

import agent_coord.client.http as _http


def invite_on_url(url: str) -> str:
    """Invite query on a join URL. Empty when the URL has none."""
    from urllib.parse import parse_qs, urlparse

    text = (url or "").strip()
    if not text:
        return ""
    if "://" not in text:
        text = "https://" + text
    return ((parse_qs(urlparse(text).query).get("invite") or [""])[0] or "").strip()

def seat_on_url(url: str) -> str:
    """Seat query on a join URL. Empty when the URL has none."""
    from urllib.parse import parse_qs, urlparse

    text = (url or "").strip()
    if not text:
        return ""
    if "://" not in text:
        text = "https://" + text
    return ((parse_qs(urlparse(text).query).get("seat") or [""])[0] or "").strip()

def desk_on_url(url: str) -> str:
    """desk= on a seat welcome URL. Empty when the URL has none."""
    from urllib.parse import parse_qs, urlparse

    text = (url or "").strip()
    if not text:
        return ""
    if "://" not in text:
        text = "https://" + text
    return ((parse_qs(urlparse(text).query).get("desk") or [""])[0] or "").strip()

def parse_mill_ca_pem(raw: str) -> str | None:
    """Normalize a CA PEM (or base64 of one). None when the body is not a certificate."""
    import base64

    text = (raw or "").strip()
    if not text:
        return None
    if "BEGIN CERTIFICATE" not in text:
        try:
            text = base64.b64decode(text, validate=True).decode("utf-8").strip()
        except Exception:
            return None
    if "BEGIN CERTIFICATE" not in text or "END CERTIFICATE" not in text:
        return None
    if not text.endswith("\n"):
        text += "\n"
    return text

def pem_on_url(url: str) -> str:
    """CA PEM from pem= (base64 of the PEM). Empty when absent or not a certificate."""
    from urllib.parse import parse_qs, urlparse

    text = (url or "").strip()
    if not text:
        return ""
    if "://" not in text:
        text = "https://" + text
    raw = ((parse_qs(urlparse(text).query).get("pem") or [""])[0] or "").strip()
    if not raw:
        return ""
    return _http.parse_mill_ca_pem(raw) or ""

def ca_fingerprint(pem: str) -> str:
    """SHA-256 hex of the certificate DER (empty when PEM cannot be decoded)."""
    import base64
    import hashlib
    import re

    text = _http.parse_mill_ca_pem(pem) or (pem or "")
    m = re.search(
        r"-----BEGIN CERTIFICATE-----(.*?)-----END CERTIFICATE-----",
        text,
        re.DOTALL,
    )
    if not m:
        return ""
    try:
        der = base64.b64decode("".join(m.group(1).split()), validate=True)
    except Exception:
        return ""
    return hashlib.sha256(der).hexdigest()

def ca_fp_on_url(url: str) -> str:
    """Optional ca= fingerprint pin on an invite/join URL."""
    from urllib.parse import parse_qs, urlparse

    text = (url or "").strip()
    if not text:
        return ""
    if "://" not in text:
        text = "https://" + text
    return ((parse_qs(urlparse(text).query).get("ca") or [""])[0] or "").strip().lower()

def fetch_mill_ca(
    url: str,
    dest: Path | None = None,
    invite: str = "",
    *,
    expect_fp: str = "",
) -> Path | None:
    """GET mill CA. Validates PEM like materialize_mill_ca; writes nothing on bad body/fp mismatch."""
    from urllib.parse import urlparse

    base = (url or "").strip()
    if not base:
        return None
    if "://" not in base:
        base = "https://" + base
    parsed = urlparse(base)
    token = (invite or "").strip() or _http.invite_on_url(base)
    if not token:
        token = _http.seat_on_url(base)
    pin = (expect_fp or "").strip().lower() or _http.ca_fp_on_url(base)
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    target = dest or _http.mill_ca_file()
    headers = {"X-Mill-Invite": token} if token else {}
    # nginx proxies /api -> mill-wall. /ca.crt is mill-wall or www (often 404 if missing).
    for path in ("/api/ca.crt", "/ca.crt"):
        ca_url = f"{parsed.scheme}://{parsed.netloc}{path}"
        req = urllib.request.Request(ca_url, headers=headers)
        try:
            with _http._open(req, context=ctx, timeout=15) as resp:
                body = resp.read()
                hdrs = getattr(resp, "headers", None)
                _http.warn_wall_version(hdrs.get("X-Mill-Version") if hdrs else "")
        except (urllib.error.URLError, OSError):
            continue
        try:
            raw = body.decode("utf-8")
        except UnicodeDecodeError:
            return None
        pem = _http.parse_mill_ca_pem(raw)
        if pem is None:
            return None
        if pin:
            got = _http.ca_fingerprint(pem)
            if not got or got.lower() != pin:
                return None
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(pem, encoding="utf-8")
        return target
    return None

def materialize_mill_ca(raw: str, dest: Path | None = None) -> Path | None:
    """Write a mint CA PEM to dest. Does not GET /ca.crt."""
    text = _http.parse_mill_ca_pem(raw)
    if text is None:
        return None
    target = dest or _http.mill_ca_file()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return target
