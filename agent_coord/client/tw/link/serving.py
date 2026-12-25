"""Module-level open_session, serve, and wait_open entrypoints."""

from __future__ import annotations

from pathlib import Path
from agent_coord.helpers.ident import desk as slug_desk

import agent_coord.client.tw.link as _link


def _session_link(who: str) -> tuple[Path, int] | None:
    """Card 1525: the pointer and connect pid the inherited session (MILL_SOCK, MILL_SESSION) names for this desk.

    None without a live session for this desk, or when the connect did not name its link (an older connect).
    """
    try:
        from agent_coord.client.seat.sock import env_endpoint

        ep = env_endpoint()
    except Exception:
        return None
    if not ep or ep.get("ended") or not ep.get("link") or slug_desk(str(ep.get("desk") or "")) != who:
        return None
    return Path(str(ep["link"])), int(ep.get("pid") or 0)


def open_session(desk: str) -> Session:
    """Connect to the sitting link named by the session, else by the desk pointer file in this mill home.

    The server pid is checked before any mill bytes are written.
    """
    who = _link._desk(desk)
    named = _link._session_link(who)
    if named is not None:
        pointer, expect = named
    else:
        pointer = _link.pointer_path(who)
        expect = 0
    text = pointer.read_text(encoding="utf-8").strip()
    kind_name, _, _address = text.partition(" ")
    if expect <= 0:
        expect = _link._expected_connect_pid(who, pointer)
    if kind_name == "pipe":
        from agent_coord.client.tw.win_pipe import Pipe

        conn = Pipe(who).connect()
    elif kind_name == "unix":
        from agent_coord.client.tw.unix_sock import Unix

        conn = Unix(who, pointer.parent).connect()
    else:
        raise OSError("bad pointer")
    try:
        server = _link._server_pid(kind_name, conn)
        if expect <= 0:
            # No desk pointer recorded a connect pid yet. Record the one we reached.
            if server <= 0:
                raise OSError("server pid mismatch")
            _link._write_pid_beside(pointer, server)
            expect = server
        if server <= 0 or server != expect:
            raise OSError("server pid mismatch")
    except Exception:
        _link._close_conn(conn)
        raise
    return _link.Session.from_conn(conn)


_SERVING: dict[str, Link] = {}


def serve(desk: str) -> Link:
    link = _link.Link(desk)
    link.start()
    _link._SERVING[link.desk] = link
    return link


def wait_open(desk: str, timeout_s: float) -> bool:
    """Wait for this process's link for the desk to serve. True when there is none (card 1515)."""
    link = _link._SERVING.get(_link._desk(desk))
    if link is None:
        return True
    return link.wait_open(timeout_s)
