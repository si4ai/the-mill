"""mill CLI output lines: _format_error, _print, _print_err and the
connect JSON error line.

Split out of agent_coord/__main__.py with no behavior change.
"""
from __future__ import annotations

import argparse
import json
import os
import sys


_OWNER_DICT: dict | None = globals().get("_OWNER_DICT")


class _OwnerView:
    """Attribute access to one __main__ module namespace dict."""

    __slots__ = ("_ns",)

    def __init__(self, ns: dict) -> None:
        object.__setattr__(self, "_ns", ns)

    def __getattr__(self, name: str):
        try:
            return self._ns[name]
        except KeyError:
            raise AttributeError(name) from None


def _cli():
    """The agent_coord.__main__ module these names belong to, looked up per call.

    Every name that lived at the top of the former agent_coord/__main__.py is
    read through it, so an import or a patch of agent_coord.__main__.<name> is
    seen here exactly as when the code lived in __main__.py. Under
    "python -m agent_coord" the running module is named __main__; it binds its
    own namespace dict when it loads this part.
    """
    ns = _OWNER_DICT
    if ns is None:
        import sys

        mod = sys.modules.get("agent_coord.__main__") or sys.modules["__main__"]
        ns = mod.__dict__
    return _OwnerView(ns)


def _format_error(exc: BaseException) -> str:
    """Host failures print JSON. A local error with no sync list stays plain text."""
    env = getattr(exc, "envelope", None)
    if isinstance(env, dict) and "ok" in env:
        out = dict(env)
        if not isinstance(out.get("sync"), list):
            out["sync"] = list(getattr(exc, "sync", None) or out.get("sync") or [])
        if "error" not in out or out.get("error") is None:
            out["error"] = str(exc)
        if "result" not in out:
            out["result"] = None
        return _cli().json.dumps(out, default=str)
    sync = getattr(exc, "sync", None)
    if not isinstance(sync, list):
        return str(exc)
    return _cli().json.dumps({"ok": False, "error": str(exc), "sync": sync}, default=str)

_ACTIVE_FORMAT = "json"
_ACTIVE_CMD = ""


def set_print_format(fmt: str, cmd: str = "") -> None:
    """Bind output format for _print during one CLI command invocation."""
    global _ACTIVE_FORMAT, _ACTIVE_CMD
    _ACTIVE_FORMAT = "md" if fmt == "md" else "json"
    _ACTIVE_CMD = str(cmd or "")


def _print(obj) -> int:
    from agent_coord.install import redact_user_paths

    clean = redact_user_paths(obj)
    if _ACTIVE_FORMAT == "md":
        from agent_coord.cli.format_md import render_markdown

        raw = render_markdown(_ACTIVE_CMD, clean)
    else:
        raw = _cli().json.dumps(clean, default=str, indent=2)
    print(raw, flush=True)
    return len(raw.encode("utf-8"))

def _print_err(obj) -> int:
    """Failure: one JSON object on stdout, one ASCII line on stderr (card 1238)."""
    from agent_coord.client.fail_out import emit_failure

    if isinstance(obj, dict):
        return emit_failure(text=str(obj.get("error") or ""), envelope=obj)
    return emit_failure(text=str(obj))


def _connect_json_error(error: str, desk: str) -> int:
    """Stdout JSON, same shape as the desk-required refusal inside mill connect."""
    print(_cli().json.dumps({"ok": False, "error": error, "desk": desk}, default=str), flush=True)
    return 1
