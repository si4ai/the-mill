"""Shared read cache for Wall JSON bodies (cached_read, one in-flight read per
key, newest 128 keys), the Wall floor scope kind tokens, and the activity
scope cut (_activity_cut).

Split out of agent_coord/server/middleware.py with no behavior change.
"""
from __future__ import annotations

import hashlib
import html
import re
import json
import os
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from agent_coord.server.redact import err_text
from urllib.parse import parse_qs, urlparse

from agent_coord.const import (
    CONST_DESK,
    CONST_MAIL,
    CONST_TODO,
)
from agent_coord.helpers.errors import CoordError
from agent_coord.server.book import Book
from agent_coord.lib.observe import parse_roots


_OWNER_DICT: dict | None = None


class _OwnerView:
    """Attribute access to one middleware module's namespace dict."""

    __slots__ = ("_ns",)

    def __init__(self, ns: dict) -> None:
        object.__setattr__(self, "_ns", ns)

    def __getattr__(self, name: str):
        try:
            return self._ns[name]
        except KeyError:
            raise AttributeError(name) from None


def _mw():
    """The middleware module these names belong to, looked up per call.

    Every name that lived at the top of the former middleware.py is read through
    it, so a test or caller that patches or replaces
    agent_coord.server.middleware.<name> is seen here exactly as when the code
    lived in middleware.py. The namespace dict is used, so a copy of the package
    __init__ loaded from __file__ under another module name still resolves to
    its own state.
    """
    ns = _OWNER_DICT
    if ns is None:
        import sys

        ns = sys.modules["agent_coord.server.middleware"].__dict__
    return _OwnerView(ns)


# Wall floor scope kinds (not name types): rows tagged with a roster, or rows by
# the desks on a roster. Renaming these scope tokens is a separate Wall change.
SCOPE_PROJECT = "project"
SCOPE_ROLE = "role"



_floor_lock = threading.Lock()
# stored_at, body, expire_at. expire_at None stays until the key changes.
_floor_cache: dict[str, tuple[float, bytes, float | None]] = {}
_floor_flight: dict[str, threading.Event] = {}
# Rail (station, project, role) and the big reads. The wall polls every 15s,
# so 30s covers that next poll and every browser open at the same time.
# Floor panes pass ttl=None and put a table version in the key (#220).
_FLOOR_TTL = 30.0
_FLOOR_CAP = 128


def cached_read(key: str, produce, ttl: float | None = _FLOOR_TTL) -> tuple[bytes, bool]:
    """One shared JSON body for this key.

    ttl is seconds. None keeps the body until the key changes. The default
    is 30s for readers other than the floor panes. Browsers that miss
    together wait on the single in-flight read. A failure is not stored.
    The map keeps the newest 128 keys.
    """
    while True:
        with _mw()._floor_lock:
            now = _mw().time.monotonic()
            hit = _mw()._floor_cache.get(key)
            if hit is not None and (hit[2] is None or now < hit[2]):
                return hit[1], True
            flight = _mw()._floor_flight.get(key)
            if flight is None:
                flight = _mw().threading.Event()
                _mw()._floor_flight[key] = flight
                leader = True
            else:
                leader = False
        if not leader:
            flight.wait()
            continue
        try:
            body = produce()
        except BaseException:
            with _mw()._floor_lock:
                if _mw()._floor_flight.get(key) is flight:
                    _mw()._floor_flight.pop(key, None)
            flight.set()
            raise
        with _mw()._floor_lock:
            now = _mw().time.monotonic()
            expire_at = None if ttl is None else now + float(ttl)
            _mw()._floor_cache[key] = (now, body, expire_at)
            if len(_mw()._floor_cache) > _mw()._FLOOR_CAP:
                expired = [
                    k for k, (_ts, _b, exp) in _mw()._floor_cache.items()
                    if exp is not None and _mw().time.monotonic() >= exp
                ]
                for k in expired:
                    _mw()._floor_cache.pop(k, None)
            while len(_mw()._floor_cache) > _mw()._FLOOR_CAP:
                oldest = min(_mw()._floor_cache, key=lambda k: _mw()._floor_cache[k][0])
                _mw()._floor_cache.pop(oldest, None)
            if _mw()._floor_flight.get(key) is flight:
                _mw()._floor_flight.pop(key, None)
        flight.set()
        return body, False


def _activity_cut(qs: dict, project: str) -> tuple[str, str] | None:
    """scope, id for one project, role, or station. None when the cut is unusable."""

    scope = (qs.get("scope") or [_mw().SCOPE_PROJECT])[0].strip().lower() or _mw().SCOPE_PROJECT
    if scope in ("station", "workstation", "ip"):
        scope = "lan"
    ident = (qs.get("id") or [""])[0].strip()
    if scope == _mw().SCOPE_PROJECT:
        return scope, _mw()._stored(ident or project)
    if scope == _mw().SCOPE_ROLE:
        return scope, _mw()._stored(ident)
    if scope == "lan" and ident:
        return scope, ident
    return None


