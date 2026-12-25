"""RunGate IPC server for watched tw runs."""

from __future__ import annotations

import json
import os
import secrets
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable
from agent_coord.client.fsreplace import replace_file
from agent_coord.client.outbound import canonical_command

import agent_coord.client.tw.run_ipc as _run_ipc
from .limits import LINE_MAX, LISTEN


class RunGate:
    """One run's endpoint. Open before the child. Close sets the exiting flag first."""

    def __init__(
        self,
        desk: str,
        watch_id: str,
        call_fn: Callable[[str, dict[str, Any], str], Any],
        event_fn: Callable[[dict[str, Any]], bool],
    ) -> None:
        self.desk = str(desk)
        self.watch_id = str(watch_id)
        self.call_fn = call_fn
        self.event_fn = event_fn
        self.pid = os.getpid()
        self.start = 0
        self.exiting = False
        self.inflight = 0
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.children: dict[str, dict[str, int]] = {}
        self.below: dict[str, str] = {}
        self.ready = threading.Event()
        self.error: BaseException | None = None
        self.kind = ""
        self.address = ""
        self._thread: threading.Thread | None = None
        self._pointer: Path | None = None
        self._pipe: Any = None
        self._srv: Any = None

    def begin_exit(self) -> None:
        self.exiting = True

    def open(self) -> None:
        self.pid = os.getpid()
        started = _run_ipc.process_start(self.pid)
        if started is None:
            raise OSError("process start unreadable")
        self.start = int(started)
        try:
            if os.name == "nt":
                self._open_pipe()
            else:
                self._open_unix()
            self._write_pointer()
        except Exception:
            self.close()
            raise

    def _open_pipe(self) -> None:
        from agent_coord.client.tw.win_pipe import Pipe

        self.kind = "pipe"
        self.address = "\\\\.\\pipe\\mill-tw-run-" + secrets.token_hex(16)
        self._pipe = Pipe(
            "run",
            address=self.address,
            owner_only=True,
            first_instance=True,
            buffer_size=LINE_MAX,
        )
        self._thread = threading.Thread(target=self._serve_pipe, name="mill-tw-run", daemon=True)
        self._thread.start()
        if not self.ready.wait(5):
            raise OSError("run endpoint did not open")
        if self.error is not None:
            raise OSError("run endpoint did not open: %s" % self.error) from self.error

    def _serve_pipe(self) -> None:
        try:
            self._pipe.serve(self.stop, self._on_pipe, self.ready)
        except BaseException as exc:
            self.error = exc
            self.ready.set()

    def _on_pipe(self, io: Any) -> None:
        try:
            self._speak(io, int(getattr(io, "peer_pid", 0) or 0))
        except Exception:
            return

    def _open_unix(self) -> None:
        from agent_coord.client.tw.unix_sock import bind_private

        self.kind = "unix"
        directory = _run_ipc._home() / "tw-run" / str(self.pid)
        directory.mkdir(parents=True, exist_ok=True)
        _run_ipc._own(directory, directory=True)
        self.address = _run_ipc._socket_address(directory, self.pid)
        self._srv = bind_private(Path(self.address), LISTEN)
        self._thread = threading.Thread(target=self._serve_unix, name="mill-tw-run", daemon=True)
        self._thread.start()
        if not self.ready.wait(5):
            raise OSError("run endpoint did not open")

    def _serve_unix(self) -> None:
        import socket

        from agent_coord.client.tw.unix_sock import peer_pid

        srv = self._srv
        srv.settimeout(0.2)
        self.ready.set()
        try:
            while not self.stop.is_set():
                try:
                    conn, _addr = srv.accept()
                except socket.timeout:
                    continue
                except OSError:
                    break
                if self.stop.is_set():
                    conn.close()
                    break
                pid = peer_pid(conn)
                threading.Thread(
                    target=self._speak_unix,
                    args=(conn, pid),
                    name="mill-tw-run-peer",
                    daemon=True,
                ).start()
        finally:
            try:
                srv.close()
            except OSError:
                pass

    def _speak_unix(self, conn: Any, peer: int) -> None:
        fileobj = conn.makefile("rwb", buffering=0)
        try:
            self._speak(fileobj, peer)
        finally:
            try:
                fileobj.close()
            finally:
                try:
                    conn.close()
                except OSError:
                    pass

    def _speak(self, conn: Any, peer_pid: int) -> None:
        try:
            try:
                line = _run_ipc._read_line(conn)
            except ValueError:
                _run_ipc._write_line(conn, {"ok": False, "error": _run_ipc.ERR_LONG})
                return
            if not line:
                return
            try:
                frame = json.loads(line.decode("utf-8"))
            except (UnicodeError, json.JSONDecodeError):
                _run_ipc._write_line(conn, {"ok": False, "error": _run_ipc.ERR_BAD})
                return
            if not isinstance(frame, dict):
                _run_ipc._write_line(conn, {"ok": False, "error": _run_ipc.ERR_BAD})
                return
            peer_start = _run_ipc.process_start(peer_pid) if peer_pid else None
            starts: dict[int, int | None] = {}
            if peer_pid and peer_start is not None:
                starts[int(peer_pid)] = peer_start
            live_root = _run_ipc.process_start(self.pid)
            if live_root is not None:
                starts[int(self.pid)] = live_root
            reply = self.handle_frame(
                frame,
                peer_pid=int(peer_pid),
                peer_start=peer_start,
                table=_run_ipc.process_table(),
                starts=starts,
                fetch=_run_ipc.process_start,
            )
            try:
                _run_ipc._write_line(conn, reply, _run_ipc.REPLY_MAX)
            except OSError as exc:
                if str(exc) != _run_ipc.ERR_LONG:
                    raise
                # Say why, instead of dropping the connection (the caller read that as "run ended").
                _run_ipc._write_line(conn, {"ok": False, "error": _run_ipc.ERR_REPLY_LONG})
        except OSError:
            return

    def handle_frame(
        self,
        frame: dict[str, Any],
        *,
        peer_pid: int,
        peer_start: int | None,
        table: dict[int, tuple[int, str]],
        starts: dict[int, int | None],
        fetch: _StartFn | None,
    ) -> dict[str, Any]:
        if not _run_ipc.is_descendant(
            peer_pid,
            self.pid,
            table=table,
            starts=starts,
            root_start=self.start,
            fetch=fetch,
        ):
            return {"ok": False, "error": _run_ipc.ERR_PEER}
        kind = str(frame.get("type") or "")
        if kind == "status":
            if self.exiting:
                return {"ok": False, "error": _run_ipc.ERR_ENDED}
            return {"ok": True, "desk": self.desk, "watch_id": self.watch_id}
        if kind == "call":
            return self._forward_call(frame, self.watch_id)
        if kind == "child":
            return self._child(peer_pid, peer_start)
        if kind == "relay":
            return self._relay(frame, peer_pid, table, starts, fetch)
        return {"ok": False, "error": _run_ipc.ERR_REFUSED}

    def _reserve(self) -> str | None:
        with self.lock:
            if self.exiting:
                return _run_ipc.ERR_ENDED
            if self.inflight >= _run_ipc.INFLIGHT:
                return _run_ipc.ERR_CAP
            self.inflight += 1
            return None

    def _release(self) -> None:
        with self.lock:
            if self.inflight > 0:
                self.inflight -= 1

    def _forward_call(self, frame: dict[str, Any], watch_id: str) -> dict[str, Any]:
        from agent_coord.helpers.errors import CoordError

        verb = canonical_command(str(frame.get("verb") or ""))
        if verb not in _run_ipc.ALLOW:
            # Card 1605: say why, and which verbs the run does forward.
            return {"ok": False, "error": _run_ipc.not_allowed(verb)}
        reason = self._reserve()
        if reason:
            return {"ok": False, "error": reason}
        try:
            result = self.call_fn(verb, _run_ipc._args(frame), watch_id)
        except CoordError as exc:
            return {"ok": False, "error": str(exc) or _run_ipc.ERR_REFUSED}
        except Exception:
            return {"ok": False, "error": "forward failed"}
        finally:
            self._release()
        return {"ok": True, "result": result}

    def _child(self, peer_pid: int, peer_start: int | None) -> dict[str, Any]:
        reason = self._reserve()
        if reason:
            return {"ok": False, "error": reason}
        child = ""
        kept = False
        try:
            if peer_start is None:
                return {"ok": False, "error": _run_ipc.ERR_PEER}
            child = "tw-" + uuid.uuid4().hex[:16]
            self.children[child] = {"pid": int(peer_pid), "start": int(peer_start)}
            event = {
                "type": "event",
                "watch_id": child,
                "kind": "start",
                "pid": int(peer_pid),
                "parent_watch_id": self.watch_id,
                "ts_ms": time.time_ns() // 1_000_000,
            }
            ok = bool(self.event_fn(event)) if self.event_fn is not None else False
            if not ok:
                return {"ok": False, "error": _run_ipc.ERR_ENDED}
            kept = True
            return {
                "ok": True,
                "watch_id": child,
                "desk": self.desk,
                "parent": self.watch_id,
            }
        finally:
            if child and not kept:
                self.children.pop(child, None)
            self._release()

    def _relay(
        self,
        frame: dict[str, Any],
        peer_pid: int,
        table: dict[int, tuple[int, str]],
        starts: dict[int, int | None],
        fetch: _StartFn | None,
    ) -> dict[str, Any]:
        watch_id = str(frame.get("watch_id") or "")
        inner = frame.get("frame")
        issued = self.children.get(watch_id)
        if not watch_id or not isinstance(inner, dict) or not issued:
            return {"ok": False, "error": _run_ipc.ERR_REFUSED}
        # Only the process the watch id was issued to (the child's own gate)
        # relays for it; a process below that gate talks to that gate.
        if int(peer_pid) != int(issued["pid"]) or not _run_ipc.is_descendant(
            peer_pid,
            int(issued["pid"]),
            table=table,
            starts=starts,
            root_start=int(issued["start"]),
            fetch=fetch,
        ):
            return {"ok": False, "error": _run_ipc.ERR_PEER}
        inner_type = str(inner.get("type") or "")
        if inner_type == "event":
            if self.exiting:
                return {"ok": False, "error": _run_ipc.ERR_ENDED}
            event = dict(inner)
            origin = str(event.get("watch_id") or "") or watch_id
            event["watch_id"] = origin
            if origin == watch_id:
                # The child this run issued: its parent is this run.
                event["parent_watch_id"] = self.watch_id
            else:
                # A run below that child, stamped by the gate that issued it.
                parent = str(event.get("parent_watch_id") or "")
                mine = origin == self.watch_id or origin in self.children
                if not parent or parent == origin or mine:
                    return {"ok": False, "error": _run_ipc.ERR_REFUSED}
                known = self.below.get(origin)
                if known is None:
                    # A new origin opens only with the start the child's gate
                    # sends when it issues a run: under a run of this child,
                    # for a live process below that gate (card 1281).
                    pid = event.get("pid")
                    if (
                        str(event.get("kind") or "") != "start"
                        or (parent != watch_id and self.below.get(parent) != watch_id)
                        or not isinstance(pid, int)
                        or isinstance(pid, bool)
                        or pid == int(issued["pid"])
                        or not _run_ipc.is_descendant(
                            pid,
                            int(issued["pid"]),
                            table=table,
                            starts=starts,
                            root_start=int(issued["start"]),
                            fetch=fetch,
                        )
                    ):
                        return {"ok": False, "error": _run_ipc.ERR_REFUSED}
                    self.below[origin] = watch_id
                elif known != watch_id:
                    return {"ok": False, "error": _run_ipc.ERR_REFUSED}
            ok = bool(self.event_fn(event)) if self.event_fn is not None else False
            if not ok:
                return {"ok": False, "error": _run_ipc.ERR_ENDED}
            return {"ok": True}
        if inner_type == "call":
            origin = str(inner.get("watch_id") or "") or watch_id
            if origin != watch_id and self.below.get(origin) != watch_id:
                return {"ok": False, "error": _run_ipc.ERR_REFUSED}
            return self._forward_call(inner, origin)
        return {"ok": False, "error": _run_ipc.ERR_REFUSED}

    def _write_pointer(self) -> None:
        directory = _run_ipc._home() / "tw-run" / str(self.pid)
        directory.mkdir(parents=True, exist_ok=True)
        _run_ipc._own(directory.parent, directory=True)
        _run_ipc._own(directory, directory=True)
        body = {
            "watch_id": self.watch_id,
            "desk": self.desk,
            "start": self.start,
            "pid": self.pid,
            "kind": self.kind,
            "address": self.address,
        }
        target = directory / "pointer.json"
        tmp = directory / "pointer.json.tmp"
        tmp.write_text(json.dumps(body, separators=(",", ":")), encoding="utf-8")
        _run_ipc._own(tmp, directory=False)
        replace_file(tmp, target)
        _run_ipc._own(target, directory=False)
        self._pointer = target

    def close(self) -> None:
        self.begin_exit()
        self.stop.set()
        srv = self._srv
        if srv is not None:
            try:
                srv.close()
            except OSError:
                pass
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(2)
        pointer = self._pointer
        if pointer is not None:
            try:
                pointer.unlink(missing_ok=True)
            except OSError:
                pass
            self._pointer = None
        if self.kind == "unix" and self.address:
            try:
                os.unlink(self.address)
            except OSError:
                pass
        pipe = self._pipe
        if pipe is not None:
            try:
                pipe.release_security()
            except OSError:
                pass
