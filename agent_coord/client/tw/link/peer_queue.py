"""Outbound server event queue, retry sender loop, and wake helper."""

from __future__ import annotations

from typing import Any
from agent_coord.client.tw import protocol

import agent_coord.client.tw.link as _link


class PeerQueue:
    def _push(self, peer: _Peer, obj: dict[str, Any]) -> None:
        data = protocol.dumps(obj)
        with peer.write_lock:
            peer.conn.write(data)

    def _flush(self, peer: _Peer) -> None:
        with peer.write_lock:
            batch = peer.outbound
            peer.outbound = []
            for obj in batch:
                peer.conn.write(protocol.dumps(obj))

    def _enqueue(self, peer: _Peer, obj: dict[str, Any]) -> bool:
        """Queue a connect-to-wrapper frame.

        On a Windows pipe the handler thread writes. cancel() wakes its read.
        A unix socket can write from this thread.
        """
        if not peer.live:
            return False
        with peer.write_lock:
            peer.outbound.append(obj)
        cancel = getattr(peer.conn, "cancel", None)
        if cancel is None:
            try:
                self._flush(peer)
            except OSError:
                return False
            return True
        try:
            cancel()
        except OSError:
            return False
        return True

    def _post_once(self) -> str:
        if self._outbox is None:
            return "empty"
        if not self._hop_can_send():
            return "wait"
        from agent_coord.client.tw.outbox import send_pending

        with self._send_lock:
            result = send_pending(self._outbox, self._call, self._note)
        if result == "down":
            if not self._down_marked:
                self.marks.append("tw.event")
                self._down_marked = True
                # Card 1575: a stalled outbox says so once, with the reason and the backlog.
                try:
                    queued = self._outbox.count()
                except Exception:
                    queued = -1
                self._note(
                    "tw hops not reaching the office (%d queued in %s): %s; they stay queued and are retried"
                    % (queued, self._outbox.path.name, getattr(self._outbox, "last_error", "") or "no reason")
                )
        elif result == "ok":
            if self._down_marked:
                self._note("tw hops reaching the office again")
            self._down_marked = False
        return result

    def _sender_loop(self) -> None:
        delay = _link.SEND_RETRY_FIRST_S
        while not self._stop.is_set():
            try:
                result = self._post_once()
            except Exception:
                result = "down"
            if self._stop.is_set():
                return
            if result == "ok":
                delay = _link.SEND_RETRY_FIRST_S
                continue
            # events first, then the reconcile list, so a lost crash is not late.
            self._flush_reconcile()
            if result in ("empty", "wait"):
                delay = _link.SEND_RETRY_FIRST_S
                self._kick.wait(0.5)
                self._kick.clear()
                continue
            # Card 1575: a row that did not go (office down, busy, bridge closing) is retried with backoff.
            if self._stop.wait(delay):
                return
            delay = min(delay * 2, _link.SEND_RETRY_MAX_S)

    def drain(self, limit: int = 32) -> str:
        """Send queued hops until one stays or the file is empty."""
        last = "empty"
        for _ in range(max(1, limit)):
            last = self._post_once()
            if last != "ok":
                return last
        return last

    def _wake(self) -> None:
        try:
            conn = self._transport.connect()
        except OSError:
            return
        close = getattr(conn, "close", None)
        if close is not None:
            try:
                close()
            except OSError:
                pass
