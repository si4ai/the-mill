"""Per-peer socket accept, request dispatch, route registration, and drop."""

from __future__ import annotations

from typing import Any
from agent_coord.client.tw import protocol

import agent_coord.client.tw.link as _link


class PeerServe:
    @staticmethod
    def _aborted(exc: OSError) -> bool:
        return exc.errno == 995 or getattr(exc, "winerror", None) == 995

    def _on_conn(self, conn: Any) -> None:
        with self._peers_lock:
            live = [peer for peer in self._peers if peer.live]
            if len(live) >= protocol.MAX_SESSIONS:
                self.marks.append("cap")
                peer = None
            else:
                peer = _link._Peer(conn)
                self._peers.append(peer)
        if peer is None:
            try:
                conn.write(protocol.dumps(protocol.reply(False, "cap", code="cap")))
                while _link._read_some(conn):
                    pass
            except OSError:
                pass
            return
        try:
            self._serve(peer)
        finally:
            peer.live = False
            with self._peers_lock:
                for wid in list(peer.watch_ids):
                    if self._by_watch.get(wid) is peer:
                        self._by_watch.pop(wid, None)
            if not self._stop.is_set():
                self._note_crash(peer)
            peer.done.set()

    def _serve(self, peer: _Peer) -> None:
        conn = peer.conn
        while True:
            try:
                self._flush(peer)
            except OSError:
                return
            if self._stop.is_set():
                return
            try:
                line = _link._read_line(conn)
            except ValueError:
                _link._discard_rest(conn)
                try:
                    self._push(peer, protocol.line_too_long())
                except OSError:
                    return
                continue
            except OSError as exc:
                if self._aborted(exc):
                    continue
                return
            if line is None:
                return
            try:
                msg = protocol.loads(line)
            except (UnicodeError, ValueError):
                try:
                    self._push(peer, protocol.reply(False, "bad line"))
                except OSError:
                    return
                continue
            try:
                reply = self._dispatch(peer, msg)
                if reply is not None:
                    self._push(peer, reply)
            except OSError:
                return

    def _dispatch(self, peer: _Peer, msg: dict[str, Any]) -> dict[str, Any] | None:
        kind_name = str(msg.get("type") or "")
        if kind_name == "register":
            return self._register(msg)
        if kind_name == "event":
            return self._event(peer, msg)
        if kind_name == "sample":
            return self._sample(msg)
        if kind_name == "status":
            return self._status(msg)
        return protocol.reply(False, "unknown type")

    def _register(self, msg: dict[str, Any]) -> dict[str, Any]:
        key = str(msg.get("key") or "").strip()
        if not key or any(ch in key for ch in "\r\n="):
            return protocol.reply(False, "key required")
        try:
            argv = _link._argv_text(msg.get("argv"))
        except ValueError:
            return protocol.reply(False, "argv required")
        with self._route_lock:
            _link.add_route(self.desk, key, argv)
        return protocol.reply(True, "registered")

    def _drop_peer(self, peer: _Peer) -> None:
        """Unblock a peer read so close does not leave the link accepting hops."""
        cancel = getattr(peer.conn, "cancel", None)
        if cancel is not None:
            try:
                cancel()
            except OSError:
                pass
            return
        fileno = getattr(peer.conn, "fileno", None)
        if fileno is None:
            return
        try:
            fd = fileno()
        except (OSError, ValueError):
            return
        if not isinstance(fd, int) or fd < 0:
            return
        import socket

        try:
            sock = socket.socket(fileno=fd)
        except (OSError, ValueError):
            return
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except (OSError, ValueError):
            pass
        finally:
            try:
                sock.detach()
            except (OSError, ValueError):
                pass
