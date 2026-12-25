"""Glance tap-code hashing, lockout tracking, and cookie sessions."""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import threading
import time

import agent_coord.server.glance as _glance


TAP_RE = re.compile(r"^[A-Za-z0-9]{10}$")


GLANCE_COOKIE = "mill-glance"


_SESSION_S = 3600.0


_MISS_LIMIT = 5


_MISS_WINDOW_S = 900.0


_tap_lock = threading.Lock()


_sessions: dict[str, float] = {}


_misses: dict[str, list[float]] = {}


def serial(taps: list[str], passphrase: str = "") -> str:
    """Ordered tap lines, then p:<passphrase> when a passphrase is present."""
    lines = [str(t or "").strip() for t in taps]
    if not lines or any(_glance.TAP_RE.fullmatch(line) is None for line in lines) or len(lines) > 16:
        raise ValueError("tap required")
    text = "\n".join(lines)
    word = str(passphrase or "")
    if word:
        text = text + "\np:" + word
    return text


def digest_for(taps: list[str], passphrase: str = "") -> str:
    """Slow check of the ordered taps and passphrase. The salt is the tap serial alone."""
    password = str(passphrase or "").encode("utf-8")
    salt = _glance.serial(taps).encode("utf-8")
    return hashlib.pbkdf2_hmac("sha256", password, salt, 100000).hex()


def stored_digest() -> str:
    from agent_coord.config import settings

    raw = str(settings().get("glance_tap") or "").strip().lower()
    if re.fullmatch(r"[0-9a-f]{64}", raw):
        return raw
    return ""


def _cookie(handler, name: str) -> str:
    headers = getattr(handler, "headers", None)
    raw = str(headers.get("Cookie") or "") if headers is not None else ""
    for part in raw.split(";"):
        if "=" not in part:
            continue
        key, val = part.split("=", 1)
        if key.strip() == name:
            return val.strip()
    return ""


def session_open(token: str) -> bool:
    now = time.monotonic()
    with _glance._tap_lock:
        dead = [key for key, exp in _glance._sessions.items() if exp <= now]
        for key in dead:
            _glance._sessions.pop(key, None)
        exp = _glance._sessions.get(token or "")
        return bool(exp and exp > now)


def _locked_out(ip: str) -> bool:
    now = time.monotonic()
    with _glance._tap_lock:
        recent = [t for t in _glance._misses.get(ip, []) if now - t < _glance._MISS_WINDOW_S]
        _glance._misses[ip] = recent
        return len(recent) >= _glance._MISS_LIMIT


def _note_miss(ip: str) -> None:
    now = time.monotonic()
    with _glance._tap_lock:
        recent = [t for t in _glance._misses.get(ip, []) if now - t < _glance._MISS_WINDOW_S]
        recent.append(now)
        _glance._misses[ip] = recent


def _clear_miss(ip: str) -> None:
    with _glance._tap_lock:
        _glance._misses.pop(ip, None)


def open_session() -> str:
    token = secrets.token_urlsafe(32)
    with _glance._tap_lock:
        _glance._sessions[token] = time.monotonic() + _glance._SESSION_S
    return token


def read_allowed(handler) -> bool:
    """A glance read needs the cookie from a keypad match. An empty digest does not open it."""
    return _glance.session_open(_glance._cookie(handler, _glance.GLANCE_COOKIE))


def accept_tap(taps: list[str], passphrase: str, *, ip: str) -> str | None:
    """Return a session token when the digest matches. None on a miss. No secrets in errors."""
    if _glance._locked_out(ip):
        return None
    want = _glance.stored_digest()
    if not want:
        _glance._note_miss(ip)
        return None
    try:
        got = _glance.digest_for(taps, passphrase)
    except ValueError:
        _glance._note_miss(ip)
        return None
    if not hmac.compare_digest(got, want):
        _glance._note_miss(ip)
        return None
    _glance._clear_miss(ip)
    return _glance.open_session()
