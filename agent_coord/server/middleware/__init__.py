"""Mill HTTP protocol (middleware). The only process that opens the book.

Sits on TLS/HTTP. Agents and humans speak this API. HTML pages are a visual
client of the same commands. Does not acquire product-line locks. Does not clock
in as a mill session. Coding agents do not serve_forever in a chat.

Security: door (private bind / LAN / VPN + HTTPS) for who can open a socket.
Look (GET standup) is the door. Writes: human badge+device, or mill session
token when mill commands are on HTTP. Never mill token in a browser. 3306 stays
on this host.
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

import sys as _sys
from importlib import import_module as _import_module
from importlib.util import module_from_spec as _module_from_spec, spec_from_file_location as _spec_from_file_location
from pathlib import Path as _Path


def _load_part(part: str):
    """Import one module of this package for this middleware module.

    The package itself imports agent_coord.server.middleware.<part>. A copy of
    this package loaded under another module name (from __file__) gets its own
    copy of each part, whose names resolve to that copy.
    """
    if __name__ == "agent_coord.server.middleware":
        return _import_module("agent_coord.server.middleware." + part)
    name = __name__ + ".__part_" + part
    spec = _spec_from_file_location(name, _Path(__file__).with_name(part + ".py"))
    mod = _module_from_spec(spec)
    _sys.modules[name] = mod
    spec.loader.exec_module(mod)
    mod._OWNER_DICT = globals()
    return mod

_part = _load_part("wall_paths")
_stored = _part._stored
_PKG = _part._PKG
_note_wall_api = _part._note_wall_api
WALL_UI_DIR = _part.WALL_UI_DIR
WALL_UI_COMPONENTS = _part.WALL_UI_COMPONENTS
WALL_UI_LIB = _part.WALL_UI_LIB
WALL_UI_DEFAULT = _part.WALL_UI_DEFAULT
BOARD_HTML = _part.BOARD_HTML
STATIC_DIR = _part.STATIC_DIR
wall_ui_default_board = _part.wall_ui_default_board
wall_asset_id = _part.wall_asset_id
wall_prefs_path = _part.wall_prefs_path
load_wall_prefs = _part.load_wall_prefs
save_wall_prefs_stub = _part.save_wall_prefs_stub
_office = _part._office
del _part

_part = _load_part("read_cache")
SCOPE_PROJECT = _part.SCOPE_PROJECT
SCOPE_ROLE = _part.SCOPE_ROLE
_floor_lock = _part._floor_lock
_floor_cache = _part._floor_cache
_floor_flight = _part._floor_flight
_FLOOR_TTL = _part._FLOOR_TTL
_FLOOR_CAP = _part._FLOOR_CAP
cached_read = _part.cached_read
_activity_cut = _part._activity_cut
del _part

_part = _load_part("wall_static")
_STATIC_TYPES = _part._STATIC_TYPES
_PIN_RE = _part._PIN_RE
STATIC_CACHE_PINNED = _part.STATIC_CACHE_PINNED
STATIC_CACHE_SHORT = _part.STATIC_CACHE_SHORT
BOARD_CACHE = _part.BOARD_CACHE
WALL_CSP = _part.WALL_CSP
SECURITY_HEADERS = _part.SECURITY_HEADERS
_static_cache_control = _part._static_cache_control
_static_roots = _part._static_roots
_read_static = _part._read_static
_static_etag = _part._static_etag
_StaticIndex = _part._StaticIndex
_files_under = _part._files_under
_flat_files = _part._flat_files
_build_static_index = _part._build_static_index
_static_index_lock = _part._static_index_lock
_static_index = _part._static_index
_cached_static_index = _part._cached_static_index
_safe_static = _part._safe_static
BODY_MAX_BYTES = _part.BODY_MAX_BYTES
del _part

_part = _load_part("wall_reads")
_json = _part._json
_marked = _part._marked
_LABEL_NAME = _part._LABEL_NAME
_labels_read = _part._labels_read
_DOING_ITEM = _part._DOING_ITEM
_doing_read = _part._doing_read
_doing_read_raw = _part._doing_read_raw
_desk_report_read = _part._desk_report_read
_ACTIVITY_TYPES = _part._ACTIVITY_TYPES
_ACT_WORD = _part._ACT_WORD
_RUN_PHASES = _part._RUN_PHASES
_score_tab_read = _part._score_tab_read
_score_tab_read_raw = _part._score_tab_read_raw
del _part

_part = _load_part("error_pages")
_ERROR_PAGE = _part._ERROR_PAGE
_html_error = _part._html_error
_wants_error_page = _part._wants_error_page
_is_nest_board_path = _part._is_nest_board_path
_send_not_found = _part._send_not_found
error_id = _part.error_id
_fail_closed = _part._fail_closed
del _part

_part = _load_part("browser_write")
_SAFE_METHODS = _part._SAFE_METHODS
_CRED_HEADERS = _part._CRED_HEADERS
_has_session_cookie = _part._has_session_cookie
_host_port = _part._host_port
origin_matches = _part.origin_matches
_browser_write_signal = _part._browser_write_signal
browser_write_refusal = _part.browser_write_refusal
cookie_write_refusal = _part.cookie_write_refusal
_refuse_cookie_write = _part._refuse_cookie_write
del _part

_part = _load_part("floor_rows")
_score_miss = _part._score_miss
_scope_strip = _part._scope_strip
_utc_iso = _part._utc_iso
_recent = _part._recent
_RECENT_ACTIVITY_EXPR = _part._RECENT_ACTIVITY_EXPR
_RECENT_ACTIVITY_JOINS = _part._RECENT_ACTIVITY_JOINS
_page_rows = _part._page_rows
_todo_title = _part._todo_title
del _part

_part = _load_part("handler_reply")
_ReplyMethods = _part._ReplyMethods
del _part

_part = _load_part("door_check")
_DoorCheckMethods = _part._DoorCheckMethods
del _part

_part = _load_part("get_routes")
_GetRoutesMethods = _part._GetRoutesMethods
del _part

_part = _load_part("get_pov_rows")
_GetPovRowsMethods = _part._GetPovRowsMethods
del _part

_part = _load_part("get_item_reads")
_GetItemReadsMethods = _part._GetItemReadsMethods
del _part

_part = _load_part("get_v1_parts")
_GetV1PartsMethods = _part._GetV1PartsMethods
del _part

_part = _load_part("get_wall_pages")
_GetWallPagesMethods = _part._GetWallPagesMethods
del _part

_part = _load_part("post_routes")
_PostRoutesMethods = _part._PostRoutesMethods
del _part


def make_handler(roots: dict[str, Path], *, api_only: bool = False):
    class Handler(
        _ReplyMethods,
        _DoorCheckMethods,
        _GetRoutesMethods,
        _GetPovRowsMethods,
        _GetItemReadsMethods,
        _GetV1PartsMethods,
        _GetWallPagesMethods,
        _PostRoutesMethods,
        BaseHTTPRequestHandler,
    ):
        def _do_GET_inner(self) -> None:
            got = Handler._get_board_static(self, api_only)
            if got is True:
                return
            path, token = got
            if Handler._get_pov_rows(self, path):
                return
            if Handler._get_item_reads(self, path):
                return
            if Handler._get_v1_parts(self, path):
                return
            Handler._get_wall_pages(self, path, token, api_only)

    return Handler


def make_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    roots: dict[str, Path] | None = None,
    *,
    api_only: bool = False,
) -> ThreadingHTTPServer:
    httpd = ThreadingHTTPServer(
        (host, port),
        make_handler(roots or parse_roots(), api_only=api_only),
    )
    return httpd


def serve(
    host: str = "127.0.0.1",
    port: int = 8765,
    roots: dict[str, Path] | None = None,
    *,
    api_only: bool = False,
    dogfood: bool = False,
) -> None:
    from agent_coord.server.netbind import assert_mill_api_bind

    roots = roots or parse_roots()
    # Product: HTTPS only. mill-wall --api-only is loopback behind nginx TLS.
    assert_mill_api_bind(host, api_only=api_only if api_only else True)
    # Non-api wall process on non-loopback without nginx TLS is not a supported cleartext mode.
    if not api_only:
        h = (host or "").strip()
        if h in ("0.0.0.0", "::", "*") or (
            h and h not in ("127.0.0.1", "localhost", "::1") and not h.startswith("127.")
        ):
            raise SystemExit(
                "HTTPS-only: refusing cleartext wall on non-loopback. "
                "Use `install wall --http nginx --apply` (TLS) or bind 127.0.0.1."
            )
    from .asgi import run_uvicorn

    run_uvicorn(host, port, roots, api_only=api_only, dogfood=dogfood)
