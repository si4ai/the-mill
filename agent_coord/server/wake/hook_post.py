"""Optional mill wake-hook URL and the fire-and-forget hook POST.

Split out of agent_coord/server/wake.py with no behavior change.
"""
from __future__ import annotations

import json
import os
import threading
import urllib.request
from typing import Any


_OWNER_DICT: dict | None = None


class _OwnerView:
    """Attribute access to one wake module's namespace dict."""

    __slots__ = ("_ns",)

    def __init__(self, ns: dict) -> None:
        object.__setattr__(self, "_ns", ns)

    def __getattr__(self, name: str):
        try:
            return self._ns[name]
        except KeyError:
            raise AttributeError(name) from None


def _wake():
    """The wake module these names belong to, looked up per call.

    Every name that lived at the top of the former wake.py is read through it,
    so a test or caller that patches or replaces agent_coord.server.wake.<name>
    is seen here exactly as when the code lived in wake.py. The namespace dict
    is used, so a copy of the package __init__ loaded from __file__ under
    another module name (not in sys.modules) still resolves to its own state.
    """
    ns = _OWNER_DICT
    if ns is None:
        import sys

        ns = sys.modules["agent_coord.server.wake"].__dict__
    return _OwnerView(ns)


def wake_url() -> str:
    """Optional mill wake hook URL. Empty = no POST (fail soft)."""
    try:
        from agent_coord.config import settings

        return str(settings().get("wake_url") or "").strip()
    except Exception:
        return (os.environ.get("AGENT_COORD_WAKE_URL") or "").strip()


def _log_hook_fail(desk: str, hint_id: int | None, *, status: int | None = None, exc_type: str = "", why: str = "") -> None:
    """One failure line. Desk and hint id when the caller has them. Never the endpoint URL."""
    parts = ["webhook fail"]
    if desk:
        parts.append(f"desk={desk}")
    if hint_id is not None:
        parts.append(f"id={hint_id}")
    if status is not None:
        parts.append(f"status={int(status)}")
        if why:
            parts.append(f'why="{why}"')
    else:
        parts.append(f"err={exc_type or 'Exception'}")
    line = " ".join(parts)
    try:
        from agent_coord.server.push import _bc_log

        _bc_log(line)
    except Exception:
        return


_WHY_KEYS = ("error", "message", "detail", "reason")
WHY_MAX = 120


def _why(raw: bytes, *, url: str = "", key: str | None = None) -> str:
    """#838: the receiver's short reason for a non-2xx answer, safe for a log line or
    a letter: the error/message/detail/reason field of a JSON body, else the text;
    one line, at most WHY_MAX chars, no URL, no key, no quotes."""
    import re

    try:
        text = (raw or b"").decode("utf-8", "replace")
    except Exception:
        return ""
    try:
        got = json.loads(text)
        while isinstance(got, dict):
            nxt = next((got[k] for k in _wake()._WHY_KEYS if got.get(k) not in (None, "")), None)
            if nxt is None:
                break
            got = nxt
        if isinstance(got, (str, int, float)):
            text = str(got)
    except ValueError:
        pass
    secret = (key or "").strip()
    if secret:
        text = text.replace(secret, "<key>")
    if url:
        text = text.replace(url, "<url>")
        # A receiver may echo only the path (with its query): drop that too.
        from urllib.parse import urlsplit

        path = urlsplit(url).path
        if len(path) > 1:
            text = re.sub(re.escape(path) + r"\S*", "<path>", text)
    text = re.sub(r"https?://\S+", "<url>", text)
    try:
        from agent_coord.server.redact import redact_secrets

        text = redact_secrets(text)
    except Exception:
        pass
    text = " ".join(text.replace('"', "'").split())
    return text[:_wake().WHY_MAX]


def _open(req, timeout: float):
    """One request through the shared opener that refuses redirects (a 3xx is a failure, #654)."""
    from agent_coord.helpers.nofollow import open_no_redirect

    return open_no_redirect(req, timeout=timeout)


def _post_status(
    url: str,
    payload: dict[str, Any],
    *,
    timeout: float,
    key: str | None,
    desk: str,
    hint_id: int | None,
    quiet: bool = False,
) -> tuple[int | None, str]:
    """One HTTP POST. Never raises. (status, "") or (None, error type).
    quiet: the caller logs the outcome itself (a desk wake logs one line, #625)."""
    u = (url or "").strip()
    if not u:
        return None, "NoURL"
    try:
        import urllib.error
        import urllib.request

        raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        secret = (key or "").strip()
        if secret:
            headers["Authorization"] = "Bearer " + secret
            headers["X-Automation-Key"] = secret
        req = urllib.request.Request(
            u,
            data=raw,
            headers=headers,
            method="POST",
        )
        # urllib capitalizes custom header names. Keep the contract spelling.
        mangled = "X-automation-key"
        if secret and mangled in req.headers:
            req.headers["X-Automation-Key"] = req.headers.pop(mangled)
        with _wake()._open(req, timeout) as resp:
            got = resp.read(256)
            status = getattr(resp, "status", None)
            if status is None:
                status = getattr(resp, "code", None)
            status = 200 if status is None else int(status)
            if 200 <= status <= 299:
                return status, ""
            why = _wake()._why(got if isinstance(got, bytes) else b"", url=u, key=secret)
            if not quiet:
                _wake()._log_hook_fail(desk, hint_id, status=status, why=why)
            return status, why
    except urllib.error.HTTPError as e:
        # #838: keep the receiver's reason (it was dropped, so 168 x 400 said nothing).
        try:
            why = _wake()._why(e.read(512) or b"", url=u, key=(key or "").strip())
        except Exception:
            why = ""
        if not quiet:
            _wake()._log_hook_fail(desk, hint_id, status=int(e.code), why=why)
        return int(e.code), why
    except Exception as e:
        if not quiet:
            _wake()._log_hook_fail(desk, hint_id, exc_type=type(e).__name__)
        return None, type(e).__name__


def _fire(
    url: str,
    payload: dict[str, Any],
    *,
    timeout: float,
    key: str | None,
    desk: str,
    hint_id: int | None,
    quiet: bool = False,
) -> tuple[int | None, str]:
    """POST once; a body that carries idem retries a failure once. The last (status, error)."""
    from agent_coord.server.poke_key import FIELD

    status, err = _wake()._post_status(url, payload, timeout=timeout, key=key, desk=desk, hint_id=hint_id, quiet=quiet)
    if status is not None and 200 <= status <= 299:
        return status, err
    if not str((payload or {}).get(FIELD) or "").strip() or not (url or "").strip():
        return status, err
    return _wake()._post_status(url, payload, timeout=timeout, key=key, desk=desk, hint_id=hint_id, quiet=quiet)


def fire_wake_hook(
    url: str,
    payload: dict[str, Any],
    *,
    timeout: float = 2.0,
    key: str | None = None,
    desk: str = "",
    hint_id: int | None = None,
) -> bool:
    """HTTP POST JSON. Never raises. True only when the response is 2xx.

    A key adds Authorization Bearer and X-Automation-Key. An empty key adds neither.
    Timeout, connection error, or non-2xx returns False and logs status or error type.
    A body that already carries idem retries that failure once. A body without it
    does not retry.
    """
    status, _err = _wake()._fire(url, payload, timeout=timeout, key=key, desk=desk, hint_id=hint_id)
    return status is not None and 200 <= status <= 299


# --- desk webhook wake (#618) ------------------------------------------------
