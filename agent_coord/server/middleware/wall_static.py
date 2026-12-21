"""Wall static files: content types, cache headers and security headers, the
static file index, _safe_static lookup and _read_static, plus the request
body cap BODY_MAX_BYTES shared with the ASGI wall.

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


def _mw_set(name: str, value) -> None:
    """Assign one former middleware.py module-level name on the owning module."""
    ns = _OWNER_DICT
    if ns is None:
        import sys

        ns = sys.modules["agent_coord.server.middleware"].__dict__
    ns[name] = value


_STATIC_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
}


_PIN_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")
STATIC_CACHE_PINNED = "public, max-age=31536000, immutable"
STATIC_CACHE_SHORT = "public, max-age=60"
# The board page sits behind the door: browser cache only, keyed on the session cookie.
BOARD_CACHE = "private, max-age=60"

# Sent on every response. script-src and style-src are 'self' only: the board
# onload lives in a file, and paint styles live in classes (card 815).
# Everything else is same-origin only.
WALL_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; "
    "img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; "
    "form-action 'self'; frame-ancestors 'none'"
)
SECURITY_HEADERS = (
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
    ("Referrer-Policy", "same-origin"),
    ("Content-Security-Policy", WALL_CSP),
)


def _static_cache_control(path_with_query: str, _ctype: str) -> str:
    """A ?v= pinned asset never changes at that URL, so cache it for a year.

    The page and unpinned files stay short (one minute, then an ETag recheck),
    so a new pin or an edited unpinned file is picked up (#712).
    """
    query = _mw().urlparse(path_with_query or "").query
    pins = _mw().parse_qs(query, keep_blank_values=True).get("v") or []
    if len(pins) == 1 and _mw()._PIN_RE.fullmatch(pins[0]):
        return _mw().STATIC_CACHE_PINNED
    return _mw().STATIC_CACHE_SHORT


def _static_roots() -> tuple[str, ...]:
    """Real directory prefixes a static file may be read from (see _safe_static)."""
    dirs = (_mw().WALL_UI_DIR, _mw().STATIC_DIR, _mw()._PKG.parent / "docs" / "protocol")
    return tuple(_mw().os.path.join(_mw().os.path.realpath(d), "") for d in dirs)


def _read_static(found: _mw().Path) -> bytes | None:
    """Read a file _safe_static found, only when it really sits under a static root."""
    real = _mw().os.path.realpath(found)
    if not real.startswith(_mw()._static_roots()):
        return None
    with open(real, "rb") as fh:
        return fh.read()


def _static_etag(body: bytes) -> str:
    return '"%s"' % _mw().hashlib.sha256(body).hexdigest()[:16]




class _StaticIndex:
    """Files the static route may serve. Keys are url paths. Values are real files."""

    __slots__ = ("lib", "nested", "flat", "usecases")

    def __init__(self) -> None:
        self.lib: dict[str, _mw().Path] = {}
        self.nested: dict[str, _mw().Path] = {}
        self.flat: dict[str, _mw().Path] = {}
        self.usecases: _mw().Path | None = None


def _files_under(folder: _mw().Path) -> dict[str, _mw().Path]:
    """Relative posix path to each file under a constant root."""
    root = folder.resolve()
    found: dict[str, _mw().Path] = {}
    if not root.is_dir():
        return found
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        if not rel or any(part in ("", ".", "..") for part in rel.split("/")):
            continue
        resolved = path.resolve()
        try:
            resolved.relative_to(root)
        except ValueError:
            continue
        found.setdefault(rel, resolved)
    return found


def _flat_files(folder: _mw().Path) -> dict[str, _mw().Path]:
    """File name to each file that sits directly in a constant root."""
    root = folder.resolve()
    found: dict[str, _mw().Path] = {}
    if not root.is_dir():
        return found
    for path in root.iterdir():
        if not path.is_file():
            continue
        resolved = path.resolve()
        try:
            resolved.relative_to(root)
        except ValueError:
            continue
        found.setdefault(path.name, resolved)
    return found


def _build_static_index() -> _mw()._StaticIndex:
    index = _mw()._StaticIndex()
    index.lib = _mw()._files_under(_mw().WALL_UI_LIB)
    for folder in (_mw().WALL_UI_DEFAULT, _mw().WALL_UI_COMPONENTS, _mw().WALL_UI_LIB, _mw().STATIC_DIR):
        for rel, path in _mw()._files_under(folder).items():
            index.nested.setdefault(rel, path)
    for folder in (_mw().STATIC_DIR, _mw().WALL_UI_DEFAULT, _mw().WALL_UI_COMPONENTS, _mw().WALL_UI_LIB):
        for name, path in _mw()._flat_files(folder).items():
            index.flat.setdefault(name, path)
    protocol = (_mw()._PKG.parent / "docs" / "protocol").resolve()
    usecases = (protocol / "usecases.md").resolve()
    try:
        usecases.relative_to(protocol)
    except ValueError:
        index.usecases = None
    else:
        index.usecases = usecases if usecases.is_file() else None
    return index


_static_index_lock = threading.Lock()
_static_index: _StaticIndex | None = None


def _cached_static_index() -> _mw()._StaticIndex:
    cached = _mw()._static_index
    if cached is not None:
        return cached
    with _mw()._static_index_lock:
        cached = _mw()._static_index
        if cached is None:
            cached = _mw()._build_static_index()
            _mw_set("_static_index", cached)
        return cached


def _safe_static(name: str) -> _mw().Path | None:
    """Serve static/, wall_ui/default/, wall_ui/components/, or wall_ui/lib/.

    Basename lookup (legacy) plus nested paths under wall_ui/default/ for pack
    domain modules (cut 5: mail/mail.js, score/score.js, floor/floor.js).
    The name is only a key. The file list was read from those roots.
    """
    rel = str(name or "").replace("\\", "/").lstrip("/")
    if not rel or any(part in ("", ".", "..") for part in rel.split("/")):
        return None
    index = _mw()._cached_static_index()
    # board.html href="lib/data.js" -> wall_ui/lib/data.js (not .../lib/lib/data.js)
    if "/" in rel:
        if rel.startswith("lib/"):
            hit = index.lib.get(rel[len("lib/") :])
            if hit is not None:
                return hit
        return index.nested.get(rel)
    hit = index.flat.get(rel)
    if hit is not None:
        return hit
    if rel.lower() == "usecases.md":
        return index.usecases
    return None


# The most body bytes one HTTP request may carry (#747). The largest real
# request is a todo or a letter: one text field of at most 4096 characters
# (MAIL_BODY_MAX, todo BODY_MAX) plus short fields. The client sends JSON
# with ASCII escapes, so a character outside the BMP costs 12 bytes and a
# 4096-character field at most about 48 KiB. 256 KiB keeps several such fields
# and a long mark id list under the cap, and stops a client that would stream
# megabytes into memory before the door or the seat is checked. The stdlib
# handler and the ASGI wall share it (#783).
BODY_MAX_BYTES = 256 * 1024

