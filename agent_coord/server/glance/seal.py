"""Glance packet redaction and base64 certificate encoding."""

from __future__ import annotations

from typing import Any

import agent_coord.server.glance as _glance


_DROP_KEYS = frozenset(
    {
        "access_token",
        "authorization",
        "bearer",
        "body",
        "cert",
        "client_secret",
        "cookie",
        "directory_client_secret",
        "err",
        "error",
        "id_token",
        "invite",
        "invite_key",
        "invite_path",
        "invite_url",
        "key",
        "key_id",
        "note",
        "passwd",
        "password",
        "private-token",
        "private_token",
        "reason",
        "seat",
        "secret",
        "ca",
        "set-cookie",
        "ssl_dir",
        "token",
        "token_hash",
    }
)


def seal(value: Any) -> Any:
    """Drop secret keys, then redact secret text left in any string."""
    from agent_coord.server.redact import redact_obj

    return redact_obj(_glance._drop(value))


def _drop(value: Any, parent: str = "") -> Any:
    if isinstance(value, dict):
        out: dict[Any, Any] = {}
        for key, item in value.items():
            name = str(key).strip().lower()
            if name in _glance._DROP_KEYS and not (name == "err" and parent == _glance._KEEP_ERR_UNDER):
                continue
            out[key] = _glance._drop(item, name)
        return out
    if isinstance(value, list):
        return [_glance._drop(item, parent) for item in value]
    if isinstance(value, str) and (
        "PRIVATE KEY" in value or value.startswith("-----BEGIN") or _glance._b64_cert(value)
    ):
        return "[redacted]"
    return value


def _b64_cert(text: str) -> bool:
    """True when text is base64 of a PEM certificate. PEM redaction misses that form."""
    raw = (text or "").strip()
    if len(raw) < 40 or any(ch.isspace() for ch in raw):
        return False
    import base64

    try:
        body = base64.b64decode(raw, validate=True).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return False
    return "BEGIN CERTIFICATE" in body and "END CERTIFICATE" in body
