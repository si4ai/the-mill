"""Pending event draining and ghost run reconciliation against the server."""

from __future__ import annotations

from agent_coord.client.tw.transport import kind


class Reconcile:
    def _drain_pending(self) -> None:
        for _ in range(256):
            if self._post_once() != "ok":
                return

    def _reconcile_ghosts(self) -> list[str]:
        from agent_coord.client.tw.proc import reconcile_ghosts

        if self._outbox is None:
            return []
        return reconcile_ghosts(self.desk, self._outbox)

    def _replay_undelivered_exits(self) -> None:
        from agent_coord.client.tw.proc import replay_undelivered_exits

        if self._outbox is not None:
            replay_undelivered_exits(self.desk, self._outbox)

    def _settle_delivered_exits(self) -> None:
        from agent_coord.client.tw.proc import settle_delivered_exits

        if self._outbox is not None:
            settle_delivered_exits(self.desk, self._outbox)

    def _undelivered_exit_ids(self) -> list[str]:
        from agent_coord.client.tw.proc import undelivered_exit_ids

        if self._outbox is None:
            return []
        return undelivered_exit_ids(self.desk, self._outbox)

    def _post_reconcile(self, live: list[str]) -> None:
        """one session hop once this process can see a sitting bridge.

        An over-long list is not sent, so none of the ids are dropped.
        A second socket before the sit exists consumes connect-wait's
        only frame, and that wait never returns.
        """
        if len(live) > 256:
            return
        self._reconcile_body = {
            "verb": "tw.reconcile",
            "live": [str(item) for item in live],
        }
        self._flush_reconcile()

    def _hop_can_send(self) -> bool:
        """true once this connect's own bridge is up, or a sit bridge is visible, or connect has not opened the link yet.

        connect sets the before-sit flag, then opens this link, then sits.
        a hop in that gap would borrow a second socket.
        """
        from agent_coord.client import ws
        from agent_coord.client.http import link_before_sit
        from agent_coord.client.seat.status import look

        # Card 1508: this connect's own bridge file says it sits. look() finds a bridge by the pid of
        # the shell that launched connect: stale once that shell exits, ambiguous when connects share a
        # launcher. Either left every hop queued for good while the connect was alive.
        try:
            if ws.own_bridge() is not None:
                return True
        except Exception:
            pass
        try:
            if look().kind == "sitting":
                return True
        except Exception:
            return False
        try:
            return not link_before_sit()
        except Exception:
            return False

    def _flush_reconcile(self) -> None:
        with self._send_lock:
            body = self._reconcile_body
            if body is None or not self._hop_can_send():
                return
            self._reconcile_body = None
        # Card 1636: an end hop queued since the list was made keeps its run open for its own exit.
        live = body.get("live")
        if isinstance(live, list):
            for wid in self._undelivered_exit_ids():
                if wid not in live:
                    live.append(wid)
        try:
            got = self._call(body)
        except Exception:
            self.marks.append("tw.reconcile")
            return
        if not (isinstance(got, dict) and got.get("ok") is True):
            self.marks.append("tw.reconcile")
