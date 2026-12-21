"""Socket close codes, reconnect backoff and stop rules, and the lines a
terminal or busy close prints (card 834), plus the bridge error for in-flight
RPCs when the sitting /ws ends (#66).

Split out of agent_coord/client/ws.py with no behavior change.
"""
from __future__ import annotations

import asyncio
import json
import os
import socket
import sys
import threading
import time
import uuid
from collections.abc import Collection
from pathlib import Path
from typing import Any

from agent_coord.client.fsreplace import replace_file
from agent_coord.helpers.ident import desk as slug_desk


_OWNER_DICT: dict | None = None


class _OwnerView:
    """Attribute access to one ws module's namespace dict."""

    __slots__ = ("_ns",)

    def __init__(self, ns: dict) -> None:
        object.__setattr__(self, "_ns", ns)

    def __getattr__(self, name: str):
        try:
            return self._ns[name]
        except KeyError:
            raise AttributeError(name) from None


def _ws():
    """The ws module these names belong to, looked up per call.

    Every name that lived at the top of the former ws.py is read through it,
    so a test or caller that patches or replaces agent_coord.client.ws.<name>
    is seen here exactly as when the code lived in ws.py. The namespace dict
    is used, so a copy of the package __init__ loaded from __file__ under
    another module name (not in sys.modules) still resolves to its own state.
    """
    ns = _OWNER_DICT
    if ns is None:
        import sys

        ns = sys.modules["agent_coord.client.ws"].__dict__
    return _OwnerView(ns)


# Server close code for a refused mill connect -r (#332); same as push.WS_IN_USE.
WS_IN_USE_CLOSE = 4409


# 4401 seat rejected, 4000 superseded and 4409 seat in use end the sit. Other closes reconnect.
_TERMINAL_CLOSE = frozenset({4401, 4000, WS_IN_USE_CLOSE})


_RECONNECT_CAP_S = 60.0


_RECONNECT_HEALTHY_S = 30.0


# After a drop the office can still hold this desk's old socket until its ping
# timeout; a -r reconnect refused (4409) inside this window retries (#336).
_STALE_SEAT_S = 45.0


def close_code_of(exc: BaseException | None) -> int | None:
    """Close code from a socket error, or None when the error is not a close."""
    if exc is None:
        return None
    rcvd = getattr(exc, "rcvd", None)
    code = getattr(rcvd, "code", None)
    if isinstance(code, int):
        return code
    text = str(exc)
    marker = "received "
    i = text.find(marker)
    if i < 0:
        return None
    digits: list[str] = []
    for ch in text[i + len(marker) :]:
        if ch.isdigit():
            digits.append(ch)
        else:
            break
    if not digits:
        return None
    return int("".join(digits))


def reconnect_delay_s(attempt: int, *, jitter: float | None = None) -> float:
    """Backoff 1s, 2s, 4s, ... capped at 60s, with +/- 20% jitter.

    attempt is 0-based. Pass jitter in [-0.2, 0.2] from tests; None draws one.
    """
    import random

    step = max(0, int(attempt))
    base = min(_ws()._RECONNECT_CAP_S, float(2 ** step))
    if jitter is None:
        span = random.uniform(-0.2, 0.2)
    else:
        span = max(-0.2, min(0.2, float(jitter)))
    return max(0.0, min(_ws()._RECONNECT_CAP_S, base * (1.0 + span)))


def reconnect_stopped(code: int | None, outcome: dict | None) -> bool:
    """True when this close must not start another sit.

    4401, 4000 and 4409 stop. Other closes keep the 60s cap. A sit that already
    stored one of those exits stops too.
    """
    if outcome is not None and code in _ws()._CLOSE_EXIT and "exit" not in outcome:
        outcome["exit"] = _ws()._CLOSE_EXIT[code]
    if code in _ws()._TERMINAL_CLOSE:
        return True
    if outcome is not None and outcome.get("exit") in _ws()._CLOSE_EXIT.values():
        return True
    return False


def ws_host(url: str) -> str:
    from urllib.parse import urlparse

    try:
        return urlparse(url).hostname or ""
    except Exception:
        return ""


def open_retry_notice(host: str, exc: BaseException) -> str:
    """JSON line for a failed first open. Host and error class, not a Python repr (#139)."""
    return _ws().json.dumps(
        {"backchannel": "reconnect", "host": host or "", "error": type(exc).__name__},
        separators=(",", ":"),
    )


def retry_notice_seconds(delay_s: float) -> int:
    """Whole seconds named in the stderr retry line. At least 1, at most 60."""
    return max(1, min(60, int(round(float(delay_s)))))


def foreground_close_result(exc: BaseException, desk: str) -> dict[str, Any] | None:
    """JSON for a socket close in mill connect-wait. None means re-raise.

    ConnectionClosed is not an OSError. Both must become ok:false, not a traceback (#140).
    """
    if _ws().close_code_of(exc) == _ws().WS_IN_USE_CLOSE:
        return {"ok": False, **_ws().close_line(_ws().WS_IN_USE_CLOSE, exc, desk),
                "exit": _ws()._CLOSE_EXIT[_ws().WS_IN_USE_CLOSE]}
    if isinstance(exc, OSError) or "ConnectionClosed" in type(exc).__name__:
        return {"ok": False, "error": "connect closed", "desk": desk}
    return None


# 4401 and 4000 are distinct from exit 0 and from each other (#136, #332). A busy
# seat (4409) exits 0 (card 834): the session holding the seat gets the letters.
_CLOSE_EXIT = {4401: 4, 4000: 5, WS_IN_USE_CLOSE: 0}


_CLOSE_ERROR = {
    4401: "token rejected (4401): mill join again or ask the office to reset this seat",
    4000: "superseded (4000): another connect took this seat",
    WS_IN_USE_CLOSE: "busy",
}


def close_error(code: int, exc: BaseException | None, desk: str) -> str:
    """Line for a terminal close. Busy (4409) says to stop and names --take (card 834)."""
    if code != _ws().WS_IN_USE_CLOSE:
        return _ws()._CLOSE_ERROR[code]
    reason = str(getattr(getattr(exc, "rcvd", None), "reason", "") or "")
    since = reason.split(" since ", 1)[1].strip() if " since " in reason else ""
    when = f" (since {since})" if since else ""
    return (
        f"busy: another session has the seat for {desk}{when} and gets this desk's letters; "
        f"stop. To take a dead or stale seat: mill connect --take {desk}"
    )


def close_line(code: int, exc: BaseException | None, desk: str) -> dict[str, Any]:
    """The one JSON line a terminal close prints. Busy is not an error (card 834)."""
    text = _ws().close_error(code, exc, desk)
    if code == _ws().WS_IN_USE_CLOSE:
        return {"busy": True, "desk": desk, "next": text}
    return {"ok": False, "error": text}


def bridge_close_error(exc: BaseException | None) -> str:
    """Honest error for in-flight bridge RPCs when the sitting /ws ends (#66)."""
    code = _ws().close_code_of(exc)
    if code == 4000:
        return (
            "ws rpc: superseded (4000): another connect took this seat; "
            "mill connect again"
        )
    if code == 4401:
        return (
            "ws rpc: token rejected (4401): mill join again or ask the office "
            "to reset this seat"
        )
    if _ws()._sent_code_of(exc) == 1009:
        return (
            "ws rpc: reply over the socket size limit (1009); ask for less: "
            "mill mail-thread <room> --room --page 1, or one letter with "
            "mill mail-thread <id>"
        )
    return "ws rpc: sitting socket closed"


def _sent_code_of(exc: BaseException | None) -> int | None:
    """Close code this side sent (1009 = a frame over our size limit), or None."""
    code = getattr(getattr(exc, "sent", None), "code", None)
    return code if isinstance(code, int) else None
