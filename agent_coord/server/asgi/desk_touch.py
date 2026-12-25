"""WebSocket auth close codes, seat liveness touches, presence, and sync acks."""

from __future__ import annotations

import agent_coord.server.asgi as _asgi


def hold_envelope_ok(command: str, result: Any) -> bool:
    """Top-level ok matches a refused hold or a refused drop (#207, #227)."""
    if command in ("hold", "drop") and isinstance(result, dict) and result.get("ok") is False:
        return False
    return True

def ws_auth_close(exc: BaseException) -> tuple[int, str]:
    """A down book during /ws auth is try-again. Other failures stay 1011 (#144)."""
    from agent_coord.server.records.db import book_down

    if book_down(exc):
        return 1013, "book unavailable"
    return 1011, ""

def _note_connect(c: Any, want: str) -> None:
    """Record the /ws connect (DOING fanout). Only a connect that sits is recorded (#332)."""
    from agent_coord.server.records import join as rec_join

    try:
        rec_join.note_connect(c._cn, want)
    except Exception as e:
        err = type(e).__name__  # the class only; no exception text reaches the log
        _asgi._log.warning("ws connect activity err=%s", err)

def touch_sitting_desks(desks: list[str]) -> None:
    """Bump seat.updated for each desk that still holds /ws (card 985).

    Hub PING alone does not write the book, so a plain connect with no RPC
    looked stale after HEARTBEAT_STALE_S even while the socket was up.
    """
    from agent_coord.server.book import Book
    from agent_coord.server.records import join as rec_join

    for desk in desks or []:
        who = str(desk or "").strip()
        if not who:
            continue
        try:
            with Book() as c:
                rec_join.touch(c._cn, "", who)
        except Exception as e:
            err = type(e).__name__
            _asgi._log.warning("ws sit touch err desk=%s err=%s", who[:64], err)

def _presence(c: Any, who: str, items: list) -> None:
    """Card 1242: a borrow by a webhook desk gets the presence hint (once per lease).
    Hint only: an error adds nothing and never fails the reply."""
    try:
        from agent_coord.server.wake import presence_hint

        hint = presence_hint(c._cn, who)
    except Exception as e:
        err = type(e).__name__  # the class only; no exception text reaches the log
        _asgi._log.warning("ws presence hint err=%s", err)
        return
    if hint:
        items.append(hint)

def _ack_rows(desk: str, ids: list) -> None:
    """#831: delete the queue rows a sent frame carried. An error leaves them queued."""
    try:
        from agent_coord.helpers.ident import desk_name
        from agent_coord.server.book import Book
        from agent_coord.server.push import ack_sync

        with Book() as c:
            ack_sync(c._cn, desk_name(desk), ids)
    except Exception as e:
        err = type(e).__name__  # the class only; no desk path or exception text reaches the log
        _asgi._log.warning("ws ack fail err=%s", err)
