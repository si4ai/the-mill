"""Wall file locations and Wall prefs: the package dir, wall_ui and static dirs,
the default board, the Wall asset id, and loading and saving wall_prefs.json.
Also _stored (strip a stored value) and _office (open the office Book).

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


def _stored(value) -> str:
    return str(value or "").strip()




_PKG = Path(__file__).resolve().parent.parent.parent



def _note_wall_api(path: str, t0: float) -> None:
    """Park the office rollup. The request does not wait on the book (#220)."""
    try:
        from agent_coord.server.score_system import enqueue_wall

        enqueue_wall(path, (_mw().time.perf_counter() - t0) * 1000.0)
    except Exception:
        pass
WALL_UI_DIR = _PKG / "web" / "wall_ui"
WALL_UI_COMPONENTS = WALL_UI_DIR / "components"
WALL_UI_LIB = WALL_UI_DIR / "lib"
WALL_UI_DEFAULT = WALL_UI_DIR / "default"
BOARD_HTML = WALL_UI_DEFAULT / "board.html"
# Legacy path kept for any caller still pointing at static/; install syncs both.
STATIC_DIR = _PKG / "web" / "static"

def wall_ui_default_board() -> _mw().Path:
    """OOTB Wall HTML. Prefer wall_ui/default; fall back to static/board.html."""
    if _mw().BOARD_HTML.is_file():
        return _mw().BOARD_HTML
    legacy = _mw().STATIC_DIR / "board.html"
    return legacy


def wall_asset_id(path: _mw().Path | None = None) -> str:
    """Short content hash of the served Wall bundle (refresh-needed cue)."""
    p = path or _mw().wall_ui_default_board()
    try:
        raw = p.read_bytes()
    except OSError:
        return ""
    return _mw().hashlib.sha256(raw).hexdigest()[:16]


def wall_prefs_path() -> _mw().Path:
    """Office-local mill prefs JSON (Cut 6: office_default + per-desk)."""
    from agent_coord.install import office_dir

    return office_dir() / "wall_prefs.json"


def load_wall_prefs(*, desk: str | None = None) -> dict[str, _mw().Any]:
    """Cut 6 wire: resolve office_default + desk (desk wins) for Wall boot.

    Fail closed: missing/corrupt prefs -> pack defaults via resolve_prefs_doc({}).
    """
    from agent_coord.web.wall_logic.knobs import (
        mark_schema_migrated,
        migrate_wall_prefs,
        prefs_file_cut6,
        resolve_prefs_doc,
    )

    path = _mw().wall_prefs_path()
    doc: dict[str, _mw().Any] = {}
    if path.is_file():
        try:
            raw = _mw().json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                doc = raw
        except Exception:
            doc = {}
    out = resolve_prefs_doc(doc, desk=desk or None)
    if prefs_file_cut6(path) or int(out.get("version") or 0) >= 6:
        mark_schema_migrated(True)
        out["schema_migrated"] = True
    # keep a short note for humans glancing /api/wall-prefs
    out["note"] = "Cut 6 wire: office_default+desk (desk wins); knobs do not replace pack"
    return out


def save_wall_prefs_stub(data: dict[str, _mw().Any]) -> dict[str, _mw().Any]:
    """Write Cut 6 mill prefs (office_default / desks[desk]); returns load_wall_prefs."""
    from agent_coord.web.wall_logic.knobs import (
        CUT6_PREFS_VERSION,
        migrate_wall_prefs,
        sanitize_css_vars,
        sanitize_keyboard_overrides,
    )

    path = _mw().wall_prefs_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    cur: dict[str, _mw().Any] = {}
    if path.is_file():
        try:
            loaded = _mw().json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                cur = loaded
        except Exception:
            cur = {}
    cur = migrate_wall_prefs(cur)
    desk = str(data.get("desk") or "").strip()

    def _fold_knobs(src: dict[str, _mw().Any], into: dict[str, _mw().Any]) -> dict[str, _mw().Any]:
        out = dict(into or {})
        # accept either nested prefs={} or flat knobs on payload
        blob = src.get("prefs") if isinstance(src.get("prefs"), dict) else src
        if not isinstance(blob, dict):
            return out
        for k in (
            "pane_order",
            "land_tab",
            "density",
            "css_vars",
            "chrome_flags",
            "mail_default_view",
            "score_default_filter",
            "pack_id",
            "keyboard_profile",
            "keyboard_overrides",
        ):
            if k in blob:
                out[k] = blob[k]
        if "css_vars" in out:
            out["css_vars"] = sanitize_css_vars(out.get("css_vars"))  # type: ignore[arg-type]  # blob value is untyped JSON
        if "keyboard_overrides" in out:
            out["keyboard_overrides"] = sanitize_keyboard_overrides(out.get("keyboard_overrides"))  # type: ignore[arg-type]  # blob value is untyped JSON
        return out

    if desk:
        desks = cur.get("desks") if isinstance(cur.get("desks"), dict) else {}
        row = desks.get(desk) if isinstance(desks.get(desk), dict) else {}
        row = _fold_knobs(data, row)
        if "pack" in data:
            # pack pointer may set pack_id
            pack = data.get("pack")
            if isinstance(pack, str) and pack:
                row["pack_id"] = pack
            elif isinstance(pack, dict) and pack.get("id"):
                row["pack_id"] = str(pack.get("id"))
        desks[desk] = row
        cur["desks"] = desks
    else:
        office = cur.get("office_default") if isinstance(cur.get("office_default"), dict) else {}
        office = _fold_knobs(data, office)
        if "office_default" in data and isinstance(data.get("office_default"), dict):
            office = _fold_knobs({"prefs": data["office_default"]}, office)
        if "pack" in data:
            pack = data.get("pack")
            if isinstance(pack, str) and pack:
                office["pack_id"] = pack
        if "settled_pack" in data and "pack_id" not in office:
            sp = data.get("settled_pack")
            if isinstance(sp, str) and sp:
                office["pack_id"] = sp
        cur["office_default"] = office
    cur["version"] = CUT6_PREFS_VERSION
    cur["cut6"] = True
    cur["prefs"] = None
    path.write_text(_mw().json.dumps(cur, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return _mw().load_wall_prefs(desk=desk or None)


def _office(**kw) -> _mw().Book:
    return _mw().Book(**kw)


