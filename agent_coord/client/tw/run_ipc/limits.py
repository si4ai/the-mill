"""Protocol limits, allowlist, error codes, and home ownership checks."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Callable

import agent_coord.client.tw.run_ipc as _run_ipc


LINE_MAX = 32768

# Card 1527: a request is one short line; a reply is a mill command's whole result (`mill score ROSTER` is
# about 120 KB). The reply cap is its own, so a big answer is not mistaken for a bad request.
REPLY_MAX = 8 * 1024 * 1024

INFLIGHT = 64

LISTEN = 64

# sockaddr_un.sun_path holds 108 bytes on Linux and 104 on macOS, with the NUL. Stay under both.
UNIX_PATH_MAX = 100

ALLOW = frozenset(
    {
        "todo",
        "claim",
        "pass",
        "assign",
        "unclaim",
        "replace-body",
        "send",
        "reply",
        "mail-thread",
        "mark",
        "inbox",
        "rooms",
        "hold",
        "drop",
        "score",
        "session",  # card 1605: mill connected; the CLI sends it as the RPC word session
    }
)

ERR_REFUSED = "command refused"

def not_allowed(verb: str) -> str:
    """Card 1605: the refusal for a mill verb a tw run does not forward."""
    name = verb if verb and len(verb) <= 40 and all(c.isalnum() or c == "-" for c in verb) else "this command"
    return "%s is not allowed under tw; tw forwards: %s" % (name, ", ".join(sorted(_run_ipc.ALLOW)))

ERR_CAP = "over cap"

ERR_LONG = "line too long"

ERR_REPLY_LONG = "reply too long"

ERR_PEER = "not a descendant"

ERR_ENDED = "run ended"

ERR_SERVER = "server pid mismatch"

ERR_BAD = "bad line"

_DROP = frozenset({"desk", "owner", "token", "verb", "cmd", "watch_id", "sender_desk"})

_StartFn = Callable[[int], int | None]

def _home() -> Path:
    from agent_coord.config import mill_home

    return mill_home()

def _own(path: Path, *, directory: bool) -> None:
    mode = 0o700 if directory else 0o600
    try:
        os.chmod(path, mode)
    except OSError:
        pass
    if os.name != "nt":
        return
    try:
        from agent_coord.client.tokens import _acl_identity

        who = _acl_identity(windows=True)
    except Exception:
        who = ""
    if not who:
        return
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        subprocess.run(
            ["icacls", str(path), "/inheritance:r", "/grant:r", who + ":F"],
            check=False,
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=flags,
        )
    except (OSError, subprocess.SubprocessError):
        return
