"""Link initialization, socket startup, adoption loop, stop, and close."""

from __future__ import annotations

import os
import threading
import time
from typing import Any
from agent_coord.client.tw import protocol
from agent_coord.client.tw.transport import kind

import agent_coord.client.tw.link as _link


_STOP_REASONS = ("desk", "server", "overflow", "sit-end")


class LinkLifecycle:
    def __init__(self, desk: str) -> None:
        self.desk = _link._desk(desk)
        self.marks: list[str] = []
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._error: BaseException | None = None
        self._closed = False
        self._transport = _link._open_transport(self.desk)
        self._thread: threading.Thread | None = None
        self._peers: list[_Peer] = []
        self._by_watch: dict[str, _Peer] = {}
        self._peers_lock = threading.Lock()
        self._route_lock = threading.Lock()
        self._snap_lock = threading.Lock()
        self._send_lock = threading.Lock()
        self._snapshots: dict[str, dict[str, Any]] = {}
        self._outbox = None
        self._sender: threading.Thread | None = None
        self._kick = threading.Event()
        self._down_marked = False
        self._reconcile_body: dict[str, Any] | None = None
        self._opened = False
        self._adopt: threading.Thread | None = None

    def start(self) -> None:
        """Serve this desk's link, unless another connect's link already serves it (card 1154).

        connect opens the link before the seat check, so a second connect for a
        sitting desk (busy, or --take) gets here too. It must not take the sitting
        connect's socket and pointer, or delete them when it exits. It waits instead
        and serves once that link is gone.
        """
        if self._transport.live():
            self._adopt = threading.Thread(
                target=self._adopt_loop, name="mill-tw-adopt-" + self.desk, daemon=True
            )
            self._adopt.start()
            return
        try:
            self._open()
        except OSError:
            self.close()
            raise

    def wait_open(self, timeout_s: float) -> bool:
        """True once this link serves its desk, False if it gave up or the wait ran out (card 1515).

        A link that adopted a leaving connect's desk opens only after that connect's
        link is gone, so the seat can be ours (ready printed) a moment before tw can reach us.
        """
        if self._adopt is None:
            return not self._closed
        deadline = time.monotonic() + max(0.0, float(timeout_s))
        while True:
            if self._opened and self._ready.is_set():
                return True
            if self._closed or "tw.adopt" in self.marks:
                return False
            if not self._adopt.is_alive() and not self._ready.is_set():
                return False
            left = deadline - time.monotonic()
            if left <= 0:
                return False
            self._stop.wait(min(0.02, left))

    def _adopt_loop(self) -> None:
        while not self._stop.wait(0.2):
            if self._transport.live():
                continue
            try:
                self._open()
            except OSError:
                self.marks.append("tw.adopt")
            return

    def _open(self) -> None:
        from agent_coord.client.tw.outbox import Outbox, outbox_path

        self._outbox = Outbox(outbox_path(self.desk))
        path = _link.pointer_path(self.desk)
        path.parent.mkdir(parents=True, exist_ok=True)
        self._opened = True
        # Write the pid before the pointer so a client never sees a link without it.
        _link._write_pid_beside(path, os.getpid())
        path.write_text(kind() + " " + self._transport.address + "\n", encoding="utf-8")
        if os.name != "nt":
            os.chmod(path, 0o600)
        self._thread = threading.Thread(
            target=self._run, name="mill-tw-" + self.desk, daemon=True
        )
        self._thread.start()
        if not self._ready.wait(2.0):
            raise OSError("tw link did not open")
        if self._error is not None:
            raise OSError(str(self._error))
        # Card 1636: end hops kept while the last link was cut go out before reconcile.
        self._replay_undelivered_exits()
        self._drain_pending()
        self._settle_delivered_exits()
        self._live_watch_ids = self._reconcile_ghosts()
        for wid in self._undelivered_exit_ids():
            if wid not in self._live_watch_ids:
                self._live_watch_ids.append(wid)
        self._post_reconcile(self._live_watch_ids)
        self._sender = threading.Thread(
            target=self._sender_loop, name="mill-tw-send-" + self.desk, daemon=True
        )
        self._sender.start()
        self._kick.set()

    def _run(self) -> None:
        try:
            self._transport.serve(self._stop, self._on_conn, self._ready)
        except Exception as exc:
            self._error = exc
            self._ready.set()

    def stop(self, watch_id: str, reason: str) -> bool:
        if reason not in _link._STOP_REASONS:
            return False
        wid = str(watch_id or "").strip()
        if not wid:
            return False
        with self._peers_lock:
            peer = self._by_watch.get(wid)
        if peer is None or not peer.live:
            return False
        return self._enqueue(peer, protocol.stop_frame(wid, reason))

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if _link._SERVING.get(self.desk) is self:
            del _link._SERVING[self.desk]
        self._stop.set()
        adopt = self._adopt
        if adopt is not None and adopt is not threading.current_thread():
            adopt.join(3.0)
        with self._peers_lock:
            peers = [peer for peer in self._peers if peer.live]
        for peer in peers:
            for wid in list(peer.watch_ids):
                self._enqueue(peer, protocol.stop_frame(wid, "sit-end"))
            self._drop_peer(peer)
        if self._opened:
            self._wake()
        if self._thread is not None:
            self._thread.join(2.0)
        for peer in peers:
            peer.done.wait(0.5)
        self._kick.set()
        if self._sender is not None:
            self._sender.join(2.0)
        if self._outbox is not None:
            try:
                self._outbox.close()
            except Exception:
                pass
            self._outbox = None
        if not self._opened:
            return
        pointer = _link.pointer_path(self.desk)
        pid_file = _link._pid_path(pointer)
        for path in (pointer, pid_file, pid_file.with_name(pid_file.name + ".tmp")):
            try:
                path.unlink()
            except OSError:
                pass
        self._transport.cleanup()
