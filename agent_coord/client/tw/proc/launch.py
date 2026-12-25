"""Watched command argv preparation, session naming, and desk forwarding."""

from __future__ import annotations

import re
import sys
from typing import Any

import agent_coord.client.tw.proc as _proc


def _session_name() -> str | None:
    """The paired session name this process rides (root for the connect's own shell), else None."""
    try:
        from agent_coord.client.seat import sock

        name = sock.env_session_name() or ""
    except Exception:
        return None
    return name if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name) else None

def _recipe() -> None:
    from agent_coord.client.session_errors import tw_bridge_hint

    print(tw_bridge_hint(), file=sys.stderr)

_WATCH_ENV = "MILL_TW_WATCH"

_WATCH_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")

_PYTHONS = frozenset({"python", "python3", "py"})

def _link_failed(exc: OSError) -> None:
    """Card 1525: the link did not open. With a live session the connect is there, so do not say it is not."""
    from agent_coord.client.seat.sock import env_endpoint

    ep = env_endpoint()
    if ep and not ep.get("ended"):
        why = "its link file is missing" if isinstance(exc, FileNotFoundError) else (
            "its link refused" if isinstance(exc, ConnectionRefusedError) else "its link did not match the connect")
        print("tw: this session's connect is up, but tw could not use it: %s. Restart the connect." % why,
              file=sys.stderr)
        return
    _proc._recipe()

def _launch_argv(argv: list[str]) -> list[str]:
    """Card 1532: a bare python, python3 or py that PATH does not find runs under the interpreter tw runs under."""
    head = argv[0]
    if head.casefold() in _proc._PYTHONS and _proc.shutil.which(head) is None and sys.executable:
        return [sys.executable, *argv[1:]]
    return argv

def _not_found(argv: list[str]) -> str:
    # The program word is what the caller typed; it goes through the mill redactor before it is printed.
    from agent_coord.server.redact import redact_secrets

    return "tw: %s not found on PATH (name its full path, or put its folder on PATH)" % redact_secrets(argv[0])

def _desk_forward(verb: str, args: dict[str, Any], watch_id: str) -> Any:
    """Forward from this tw process. It already shares the connect's shell."""
    from agent_coord.client.ws import mill_ws_call

    body = dict(args)
    body["verb"] = verb
    body["watch_id"] = watch_id
    return mill_ws_call(body, via_run=False)
