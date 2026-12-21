# -*- coding: utf-8 -*-
"""`mill pair` (card 1448): single-use passes for subagent shells, and their sessions."""
from __future__ import annotations

import json
import os
import shlex
import sys
from typing import Any

from agent_coord.client.seat import sock


# Card 1595: redeem names a missing or unreachable connect socket apart from a bad code.
def _searched_dir() -> str:
    """The folder pair --redeem searches for connect sockets, named even when it does not exist."""
    import tempfile
    from pathlib import Path

    base = (os.environ.get("XDG_RUNTIME_DIR") or "").strip()
    if base and Path(base).is_dir():
        return str(Path(base) / "mill")
    if os.name == "nt":
        return str(Path(tempfile.gettempdir()) / "mill")
    return str(Path(tempfile.gettempdir()) / ("mill-%d" % os.getuid()))


def no_socket_error() -> str:
    return (
        "pair: no local connect socket found for this desk in %s; "
        "the code was not checked" % _searched_dir()
    )
ERR_UNREACHABLE = (
    "pair: cannot connect to the local connect socket; the code was not checked"
)
NEXT_NO_SOCKET = (
    "redeem in a shell with the same XDG_RUNTIME_DIR (and mill home) as the connect, "
    "then ask for a new pass with mill pair NAME if this one expired"
)


def _print(obj: dict[str, Any]) -> None:
    print(json.dumps(obj, default=str), flush=True)


def _fail(error: str, nxt: str = "") -> int:
    row: dict[str, Any] = {"ok": False, "error": error}
    if nxt:
        row["next"] = nxt
    print(json.dumps(row), flush=True)
    print("refused", file=sys.stderr, flush=True)
    return 1


def _own_endpoint() -> dict[str, Any] | None:
    """The session this shell holds: inherited MILL_SOCK/MILL_SESSION, else a direct-child bridge."""
    ep = sock.env_endpoint()
    if ep is not None and not ep.get("ended"):
        return ep
    from agent_coord.client.ws import bridge_for_parent

    ep = bridge_for_parent()
    if ep and ep.get("sock"):
        return ep
    return None


def run_pair(args: Any) -> int:
    if not sock.supported():
        return _fail("pair: needs a Unix socket (Linux or macOS); not on this OS yet")
    code = str(getattr(args, "pair_redeem", "") or "").strip()
    if code:
        return _redeem(code)
    ep = _own_endpoint()
    if ep is None:
        return _fail(
            "pair: no session in this shell",
            "run it in the shell started by mill connect DESK -- CMD (or its children)",
        )
    if getattr(args, "pair_list", False):
        op: dict[str, Any] = {"op": "pair_list"}
    elif str(getattr(args, "pair_end", "") or "").strip():
        op = {"op": "pair_end", "name": str(args.pair_end).strip()}
    else:
        tw = str(getattr(args, "tw", "") or "").strip() or os.environ.get("MILL_TW_WATCH", "").strip()
        op = {"op": "pair", "label": str(getattr(args, "label", "") or ""), "tw": tw}
    op["secret"] = ep["secret"]
    try:
        reply = sock.call(ep, op, timeout=10.0)
    except (OSError, ValueError):
        return _fail(sock.CONNECT_ENDED)
    if not reply.get("ok"):
        return _fail(str(reply.get("error") or "pair: refused"))
    if op["op"] == "pair":
        reply["next"] = 'in the subagent shell, once: eval "$(mill pair --redeem %s)"' % reply.get("code", "")
    if op["op"] == "pair_end" and not reply.get("found"):
        return _fail("pair: no session named %s" % op["name"], "mill pair --list")
    _print(reply)
    return 0


def _stdout_is_terminal() -> bool:
    """True when stdout would show the session secret on a screen, or we cannot tell."""
    try:
        return bool(sys.stdout.isatty())
    except Exception:
        return True


def _write_exports(sock_path: str, secret: str) -> None:
    """Deliver eval lines on the stdout file descriptor (a pipe), not through print()."""
    lines = "export %s=%s\nexport %s=%s\n" % (
        sock.ENV_SOCK,
        shlex.quote(sock_path),
        sock.ENV_SESSION,
        shlex.quote(secret),
    )
    os.write(sys.stdout.fileno(), lines.encode())


def _redeem(code: str) -> int:
    # Refuse a terminal first so the pass is not spent and the secret is not shown.
    if _stdout_is_terminal():
        return _fail(
            "pair: redeem writes export lines for eval; stdout is a terminal",
            'eval "$(mill pair --redeem CODE)"',
        )
    desk = code.rsplit("-", 1)[0] if "-" in code else ""
    if not desk:
        return _fail(sock.ERR_CODE)
    paths = sock.find_sockets(desk)
    if not paths:
        # Card 1595: no connect socket here is not a bad code (e.g. another XDG_RUNTIME_DIR).
        return _fail(no_socket_error(), NEXT_NO_SOCKET)
    answered = 0
    for path in paths:
        try:
            reply = sock.call({"sock": str(path)}, {"op": "pair_redeem", "code": code}, timeout=10.0)
        except (OSError, ValueError):
            continue
        answered += 1
        if reply.get("ok"):
            # The session secret goes to this shell's environment through eval on a
            # pipe, never to a terminal or a command line.
            _write_exports(str(path), str(reply["secret"]))
            print(
                "# mill: this shell is session %s of desk %s%s"
                % (reply.get("name"), reply.get("desk"), (" (%s)" % reply["label"]) if reply.get("label") else ""),
                file=sys.stderr,
                flush=True,
            )
            return 0
    if not answered:
        # Card 1595: sockets were found but none answered; the code was never checked.
        return _fail(ERR_UNREACHABLE, NEXT_NO_SOCKET)
    return _fail(sock.ERR_CODE)
