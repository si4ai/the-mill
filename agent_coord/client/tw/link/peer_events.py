"""Event ingestion, error posting, call/note/crash handling, and status."""

from __future__ import annotations

import re
import time
from typing import Any
from agent_coord.client.tw import protocol
from agent_coord.client.tw.transport import kind

import agent_coord.client.tw.link as _link


class PeerEvents:
    def _event(self, peer: _Peer, msg: dict[str, Any]) -> dict[str, Any]:
        # Write the hop, ack, then the sender posts it. argv and streams stay here.
        wid = _link._watch_id(msg)
        body: dict[str, Any] = {}
        for key in ("watch_id", "desk", "card", "kind", "cause", "exit_code", "counts", "parent_watch_id"):
            if key in msg:
                body[key] = msg[key]
        pr = protocol.bounded_int(msg.get("pr"), positive=True)
        if pr is not None:
            body["pr"] = pr
        for key in ("bytes_in", "bytes_out"):
            count = protocol.bounded_int(msg.get(key))
            if count is not None:
                body[key] = count
        if body.get("kind") == "start":
            cmd = protocol.command_text(msg.get("cmd"))
            if cmd is not None:
                body["cmd"] = cmd
            lease = protocol.lease_token(msg.get("wake_lease"))
            if lease is not None:
                body["wake_lease"] = lease
        if body.get("kind") in ("exit", "crash"):
            # Card 1502: the run's one record rides its end hop.
            from agent_coord.helpers import tw_record

            record = tw_record.clean(msg.get("record"))
            if record is not None:
                body["record"] = record
        ts_ms = msg.get("ts_ms")
        if isinstance(ts_ms, int) and not isinstance(ts_ms, bool) and ts_ms >= 0:
            body["ts_ms"] = ts_ms
        if msg.get("wake") is False:
            body["wake"] = False
        if wid and "watch_id" not in body:
            body["watch_id"] = wid
        if body.get("kind") == "start":
            # Card 1596: the paired session name the run rides.
            sess = msg.get("session")
            if isinstance(sess, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", sess):
                body["session"] = sess
        if body.get("parent_watch_id") == body.get("watch_id"):
            # Not a nesting link; the office refuses a run that names itself.
            body.pop("parent_watch_id", None)
        if self._outbox is None:
            self.marks.append("tw.event")
            return protocol.reply(False, "hop failed", wid or None)
        errors = None
        try:
            if protocol.wait_for_errors(body.get("kind"), body.get("exit_code")) and self._hop_can_send():
                errors = self._post_for_errors(body)
            else:
                self._outbox.add(body)
        except OSError:
            self.marks.append("tw.event")
            return protocol.reply(False, "hop failed", wid or None)
        if wid:
            peer.watch_ids.add(wid)
            with self._peers_lock:
                self._by_watch[wid] = peer
            self._remember(wid, msg)
        self._kick.set()
        ack = protocol.reply(True, "accepted", wid or None)
        if errors:
            ack["errors"] = errors
        return ack

    def _post_for_errors(self, body: dict[str, Any]) -> dict[str, Any] | None:
        """Post this hop before the ack, so a nonzero exit can print the office count.

        The sender lock is held across the add, so the background sender cannot
        take the row and drop the reply. A not-ok post leaves the row queued.
        Card 1577: tw waits for one bounded office call at most. With rows queued
        ahead, this hop goes behind them and tw does not wait for the backlog.
        """
        from agent_coord.client.tw.outbox import post_through

        with self._send_lock:
            ahead = self._outbox.peek()
            row_id = self._outbox.add(body)
            if ahead is not None:
                return None
            _status, got = post_through(
                self._outbox,
                lambda item: self._call(item, timeout_s=_link.ERRORS_WAIT_S),
                row_id,
                self._note,
            )
        return protocol.relay_errors(got)

    def _call(self, body: dict[str, Any], *, timeout_s: float = 35.0) -> Any:
        """Post one hop over this connect's own sitting /ws.

        Card 1575: the link runs inside the connect. mill_http_call finds the desk by the
        launching shell's pid, so once that shell exits (connect reparented) it found no
        desk, waited 3 s and raised, and every hop stayed queued with nothing logged.
        """
        from agent_coord.client import ws

        try:
            mine = ws.own_bridge()
        except Exception:
            mine = None
        if mine is not None:
            return ws.own_bridge_call(self.desk, body, timeout_s=timeout_s)
        from agent_coord.client.http import mill_http_call

        return mill_http_call(body)

    def _note(self, text: str) -> None:
        """One line on the connect's stderr (its log), never on a tw run's streams."""
        import sys

        try:
            print("mill: " + text, file=sys.stderr, flush=True)
        except (OSError, ValueError):
            pass

    def _note_crash(self, peer: _Peer) -> None:
        if self._outbox is None:
            return
        noted = False
        for wid in list(peer.watch_ids):
            with self._snap_lock:
                row = self._snapshots.get(wid)
                kind_name = str(row.get("kind") or "") if isinstance(row, dict) else ""
            if kind_name in ("exit", "crash"):
                continue
            try:
                box = self._outbox
                if box is None:
                    return
                box.add(
                    {
                        "watch_id": wid,
                        "kind": "crash",
                        "cause": "lost",
                        "ts_ms": time.time_ns() // 1_000_000,
                    }
                )
            except Exception:
                self.marks.append("tw.event")
                continue
            noted = True
            if isinstance(row, dict):
                with self._snap_lock:
                    row["kind"] = "crash"
                    if row.get("exit_code") is None:
                        row["exit_code"] = 1
        if noted:
            self._kick.set()

    def _sample(self, msg: dict[str, Any]) -> dict[str, Any]:
        # Local buffer only. stdout, stderr, log, and sample do not hop.
        wid = _link._watch_id(msg)
        if not wid:
            return protocol.reply(False, "watch_id required")
        self._remember(wid, msg)
        return protocol.reply(True, "noted", wid)

    def _status(self, msg: dict[str, Any]) -> dict[str, Any]:
        wid = _link._watch_id(msg)
        with self._snap_lock:
            if wid:
                row = self._snapshots.get(wid)
                if row is None:
                    return protocol.reply(False, "missing", wid)
                out = protocol.reply(True, "status", wid)
                out["snapshot"] = self._public(row)
                return out
            rows = [self._public(row) for _, row in sorted(self._snapshots.items())]
        out = protocol.reply(True, "status")
        out["snapshot"] = rows
        return out

    def _remember(self, wid: str, msg: dict[str, Any]) -> None:
        with self._snap_lock:
            row = self._snapshots.get(wid)
            if row is None:
                row = {
                    "watch_id": wid,
                    "pid": 0,
                    "kind": "",
                    "exit_code": None,
                    "stdout_bytes": 0,
                    "stderr_bytes": 0,
                    "log": False,
                    "sample": {},
                }
            if isinstance(msg.get("kind"), str) and msg["kind"].strip():
                row["kind"] = msg["kind"].strip()[:32]
            pid = msg.get("pid")
            if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0:
                row["pid"] = pid
            code = msg.get("exit_code")
            if isinstance(code, int) and not isinstance(code, bool):
                row["exit_code"] = code
            row["stdout_bytes"] = _link._byte_count(msg, "stdout", row["stdout_bytes"])
            row["stderr_bytes"] = _link._byte_count(msg, "stderr", row["stderr_bytes"])
            if msg.get("log"):
                row["log"] = True
            sample = _link._numeric(msg.get("sample"))
            if sample:
                row["sample"] = sample
            self._snapshots[wid] = row

    def _public(self, row: dict[str, Any]) -> dict[str, Any]:
        return {
            "watch_id": row["watch_id"],
            "pid": row["pid"],
            "kind": row["kind"],
            "exit_code": row["exit_code"],
            "stdout_bytes": row["stdout_bytes"],
            "stderr_bytes": row["stderr_bytes"],
            "log": bool(row["log"]),
            "sample": dict(row["sample"]),
        }
