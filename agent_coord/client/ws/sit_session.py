"""One sitting /ws (_sit_session): multiplex hints and RPC replies, serve the
localhost bridge for mill_ws_call, and reconnect a recoverable close while
the bridge stays up. Also the backchannel log line and the hint drop notice.

Split out of agent_coord/client/ws.py with no behavior change.
"""
from __future__ import annotations

import asyncio
import json
import os
import socket
import sys
import threading
import time
import uuid
from collections.abc import Collection
from pathlib import Path
from typing import Any

from agent_coord.client.fsreplace import replace_file
from agent_coord.helpers.ident import desk as slug_desk


_OWNER_DICT: dict | None = None


class _OwnerView:
    """Attribute access to one ws module's namespace dict."""

    __slots__ = ("_ns",)

    def __init__(self, ns: dict) -> None:
        object.__setattr__(self, "_ns", ns)

    def __getattr__(self, name: str):
        try:
            return self._ns[name]
        except KeyError:
            raise AttributeError(name) from None


def _ws():
    """The ws module these names belong to, looked up per call.

    Every name that lived at the top of the former ws.py is read through it,
    so a test or caller that patches or replaces agent_coord.client.ws.<name>
    is seen here exactly as when the code lived in ws.py. The namespace dict
    is used, so a copy of the package __init__ loaded from __file__ under
    another module name (not in sys.modules) still resolves to its own state.
    """
    ns = _OWNER_DICT
    if ns is None:
        import sys

        ns = sys.modules["agent_coord.client.ws"].__dict__
    return _OwnerView(ns)


def _bc_log(msg: str) -> None:
    _ws().dest_log("mill-backchannel.log", msg)


async def _notify_drop(ws: Any, frame: dict[str, Any]) -> None:
    """Tell the office a frame left the 256 cap. Do not wait for a reply."""
    try:
        await ws.send(_ws().json.dumps(_ws().drop_notice(frame), default=str))
    except Exception as e:
        _ws()._bc_log(f"hint drop notify err={type(e).__name__}")


async def _sit_session(
    ws: Any,
    desk: str,
    stop: threading.Event,
    buf: HintBuf | None,
    *,
    bridge_host: str = "127.0.0.1",
    reconnect: Any = None,
    outcome: dict | None = None,
    first_frame: str | None = None,
) -> None:
    """One sitting /ws: multiplex HINT vs RPC; thread TCP bridge for mill_ws_call.

    first_frame is a frame the caller already read (connect -r reads the first
    frame before this bridge is published, #332); it is handled first.

    reconnect, when set, is an async callable that returns a new socket.
    A recoverable close keeps this bridge up and calls it after backoff.
    4401 and 4000 do not reconnect.
    """
    who = _ws().slug_desk(desk)
    pending: dict[str, _ws().asyncio.Queue] = {}
    late_box: dict[str, dict[str, _ws().Any]] = {}
    rpc_reqs: _ws().asyncio.Queue = _ws().asyncio.Queue()
    from agent_coord.client.seat import sock as seat_sock

    keys = seat_sock.Keys()  # card 1448: session secret plus paired shells

    def _note_session(req: dict[str, _ws().Any], reply: dict[str, _ws().Any]) -> None:
        """Card 1448: tell the office a paired session opened or ended, so `mill connected`
        and the Wall list it before its first call and drop it when the parent ends it."""
        op = str(req.get("op") or "")
        if not reply.get("ok"):
            return
        if op == "pair_redeem":
            note = {"session_note": "open", "session": {
                "name": reply.get("name", ""), "tw": reply.get("tw", ""), "label": reply.get("label", "")}}
        elif op in ("pair_end", "pair_revoke") and reply.get("found"):
            note = {"session_note": "end", "session": {"name": reply.get("ended", "")}}
        else:
            return

        async def _go() -> None:
            try:
                await ws.send(_ws().json.dumps(note, default=str))
            except Exception as e:
                _ws()._bc_log(f"session note err={type(e).__name__}")

        try:
            _ws().asyncio.run_coroutine_threadsafe(_go(), loop)
        except Exception:
            pass
    secret = keys.root
    my_pid = _ws().os.getpid()
    parent_pid = _ws()._shell_ppid()
    loop = _ws().asyncio.get_running_loop()
    err_box: dict[str, BaseException] = {}
    if buf is not None:
        def _send_exit(notice: dict[str, _ws().Any]) -> None:
            async def _go() -> None:
                try:
                    await ws.send(_ws().json.dumps(notice, default=str))
                except Exception as e:
                    _ws()._bc_log(f"route exit notify err={type(e).__name__}")

            try:
                loop.call_soon_threadsafe(lambda: _ws().asyncio.create_task(_go()))
            except Exception:
                pass

        buf.set_sender(_send_exit)

    def _release_rpc(rid: str) -> None:
        """Card 1283: once the reply is queued, a held self-hint may close the sit."""
        if buf is None:
            return
        held = buf.rpc_release(rid)
        if held is None:
            return
        frame, hint, t0 = held
        _ws().finish_sit_exit(buf, frame, hint, t0, stop, outcome)

    async def on_frame(msg: dict[str, _ws().Any]) -> None:
        if str(msg.get("kind") or "") == "sync" and "sync" in msg:
            line = _ws().json.dumps(_ws().sync_view(msg), default=str)
            if not _ws().gate_line(line):
                print(line, flush=True)
            if buf is not None:
                # #618: what was missed (or rung by a webhook doorbell) walks this desk's
                # chain now, the same walk a live hint takes; no vendor poke on replay.
                from agent_coord.client.dispatch import replay_items

                for item in replay_items(buf.desk, msg.get("sync") or []):
                    buf.put_recv(item)
            return
        if _ws()._is_rpc_reply(msg):
            rid = str(msg.get("id") or "")
            q = pending.get(rid)
            if q is not None:
                try:
                    q.put_nowait(msg)
                except _ws().asyncio.QueueFull:
                    _ws().stash_rpc_reply(late_box, msg)
                else:
                    _release_rpc(rid)
            elif rid:
                _ws().stash_rpc_reply(late_box, msg)
            return
        if buf is not None:
            buf.put_recv(msg)
            for old in buf.pop_drops():
                _ws().asyncio.create_task(_ws()._notify_drop(ws, old))
        else:
            print(_ws()._json_line({"HINT": msg}), flush=True)  # card 1513: JSON, not a dict repr

    async def multiplex() -> None:
        ws_task: _ws().asyncio.Task | None = _ws().asyncio.create_task(ws.recv())
        rpc_task: _ws().asyncio.Task | None = _ws().asyncio.create_task(rpc_reqs.get())
        try:
            while not stop.is_set():
                tasks = {t for t in (ws_task, rpc_task) if t is not None}
                if not tasks:
                    break
                done, _ = await _ws().asyncio.wait(tasks, return_when=_ws().asyncio.FIRST_COMPLETED)
                if ws_task is not None and ws_task in done:
                    try:
                        raw = ws_task.result()
                    except Exception as e:
                        err_box["exc"] = e
                        break
                    try:
                        msg = _ws().json.loads(raw)
                    except _ws().json.JSONDecodeError:
                        _ws().fail_lone_rpc(pending, raw)
                        ws_task = _ws().asyncio.create_task(ws.recv())
                        continue
                    try:
                        from agent_coord.config import mill_debug

                        if mill_debug():
                            print(
                                _ws()._json_line({"DEBUG": "ws", **(msg if isinstance(msg, dict) else {"raw": raw})}),
                                flush=True,
                            )
                    except Exception:
                        pass
                    if isinstance(msg, dict):
                        await on_frame(msg)
                    elif buf is not None:
                        buf.put_recv({"raw": raw})
                    ws_task = _ws().asyncio.create_task(ws.recv())
                if rpc_task is not None and rpc_task in done:
                    try:
                        wire, wait_q = rpc_task.result()
                    except Exception:
                        break
                    req_id = str((wire or {}).get("id") or "")
                    pending[req_id] = wait_q
                    if buf is not None:
                        buf.rpc_hold(req_id)
                    try:
                        await ws.send(_ws().json.dumps(wire, default=str))
                        _ws()._bc_log(
                            f"ws rpc bridge send desk={who} verb={wire.get('verb')} id={req_id}"
                        )
                    except Exception as e:
                        try:
                            wait_q.put_nowait(
                                {"id": req_id, "ok": False, "error": str(e)[:240]}
                            )
                        except _ws().asyncio.QueueFull:
                            pass
                        pending.pop(req_id, None)
                        _release_rpc(req_id)
                    rpc_task = _ws().asyncio.create_task(rpc_reqs.get())
        finally:
            for t in (ws_task, rpc_task):
                if t is not None and not t.done():
                    t.cancel()
            # Prefer superseded/token-rejected over opaque "sitting socket closed" (#66).
            closed_err = _ws().bridge_close_error(err_box.get("exc"))
            for rid, q in list(pending.items()):
                _release_rpc(rid)
                try:
                    q.put_nowait(
                        {
                            "id": rid,
                            "ok": False,
                            "error": closed_err,
                        }
                    )
                except _ws().asyncio.QueueFull:
                    pass

    # Card 1448: each bridge client gets its own thread, so one slow call does not
    # hold the others. Calls share the one /ws; replies match by id. Over the cap
    # a caller gets a loud refusal, never a silent wait.
    slots = _ws().threading.BoundedSemaphore(_ws().BRIDGE_INFLIGHT)

    def _bridge_one(conn: _ws().socket.socket) -> None:
        """Serve one bridge client: read one request line, answer one reply line."""
        caller: str | None = None
        try:
            if conn.family == getattr(_ws().socket, "AF_UNIX", None) and not seat_sock.same_user(conn):
                # Card 1448: the kernel names the caller's user; another user is refused unread.
                conn.sendall((_ws().json.dumps({"id": None, "ok": False, "error": seat_sock.ERR_USER}) + "\n").encode("utf-8"))
                return
            conn.settimeout(30.0)
            buf_b = b""
            while b"\n" not in buf_b:
                chunk = conn.recv(65536)
                if not chunk:
                    break
                buf_b += chunk
            line = buf_b.split(b"\n", 1)[0].decode("utf-8", "replace")
            try:
                req = _ws().json.loads(line) if line else {}
            except _ws().json.JSONDecodeError:
                req = {}
            reply: dict[str, _ws().Any]
            caller = keys.who(req.get("secret")) if isinstance(req, dict) and not req.get("op") else None
            if not isinstance(req, dict):
                reply = {"id": None, "ok": False, "error": "ws rpc: bad shape"}
            elif req.get("op"):
                reply = seat_sock.handle_op(keys, who, req)  # card 1448: status and pairing
                _note_session(req, reply)
            elif caller is None:
                ended = keys.ended(req.get("secret"))
                if ended:
                    reply = {"id": req.get("id"), "ok": False, "error": ended}
                else:
                    reply = {"id": req.get("id"), "ok": False, "error": "ws rpc: bridge auth failed"}
            elif not keys.track(caller, conn):
                reply = {"id": req.get("id"), "ok": False, "error": seat_sock.ERR_ENDED_BY_PARENT}
            else:
                req_id = str(req.get("id") or "")
                command = str(req.get("verb") or req.get("cmd") or "").strip()
                args = req.get("args", {})
                if not req_id:
                    reply = {"id": None, "ok": False, "error": "ws rpc: id required"}
                elif not command:
                    reply = {"id": req_id, "ok": False, "error": "ws rpc: command required"}
                elif args is not None and not isinstance(args, dict):
                    reply = {
                        "id": req_id,
                        "ok": False,
                        "error": "ws rpc: args must be an object",
                    }
                else:
                    if args is None:
                        args = {}
                    stashed = _ws().pop_rpc_reply(late_box, req_id)
                    if stashed is not None:
                        reply = stashed
                    elif stop.is_set():
                        # Card 1448: the sit is ending; answer now, not after the 30s wait.
                        reply = {"id": req_id, "ok": False, "error": _ws().bridge_close_error(err_box.get("exc"))}
                    else:
                        if caller is not None and caller != seat_sock.ROOT:
                            # Card 1448: stamp a paired session's calls with its name and tw run.
                            sess = keys.session(caller)
                            keys.note_call(caller, command)
                            if sess.get("tw") and not args.get("watch_id"):
                                args = dict(args)
                                args["watch_id"] = sess["tw"]
                            seat_sock.tw_log(who, sess.get("tw", ""), "call %s %s" % (caller, command))
                        wire = {"id": req_id, "verb": command, "args": _ws().with_connect_roster(command, args)}
                        if caller is not None and caller != seat_sock.ROOT:
                            wire["session"] = {"name": caller, "tw": sess.get("tw", ""), "label": sess.get("label", "")}
                        client_mill = " ".join(str(req.get("mill") or "").split())[:64]
                        if client_mill:
                            wire["mill"] = client_mill
                        if req.get("borrow") == 1:
                            wire["borrow"] = 1  # card 1242: a --desk borrow, not a sit
                        wait_q: _ws().asyncio.Queue = _ws().asyncio.Queue(maxsize=1)

                        async def _submit(
                            _wire: dict[str, _ws().Any] = wire,
                            _q: _ws().asyncio.Queue = wait_q,
                            _rid: str = req_id,
                        ) -> dict[str, _ws().Any]:
                            hit = _ws().pop_rpc_reply(late_box, _rid)
                            if hit is not None:
                                return hit
                            await rpc_reqs.put((_wire, _q))
                            try:
                                return await _ws().asyncio.wait_for(_q.get(), timeout=30.0)
                            except TimeoutError:
                                pending.pop(_rid, None)
                                _release_rpc(_rid)
                                try:
                                    return _q.get_nowait()
                                except _ws().asyncio.QueueEmpty:
                                    hit = _ws().pop_rpc_reply(late_box, _rid)
                                    if hit is not None:
                                        return hit
                                    raise

                        try:
                            fut = _ws().asyncio.run_coroutine_threadsafe(_submit(), loop)
                            reply = fut.result(timeout=35.0)
                        except TimeoutError:
                            pending.pop(req_id, None)
                            _release_rpc(req_id)
                            reply = {
                                "id": req_id,
                                "ok": False,
                                "error": _ws().rpc_timeout_error(command, req_id, args),
                            }
                        except Exception as e:
                            text = str(e)[:240]
                            reply = {
                                "id": req_id,
                                "ok": False,
                                "error": text or _ws().rpc_timeout_error(command, req_id, args),
                            }
                        if str(reply.get("id") or "") != req_id:
                            if reply.get("id"):
                                _ws().stash_rpc_reply(late_box, reply)
                            reply = {
                                "id": req_id,
                                "ok": False,
                                "error": _ws().rpc_timeout_error(command, req_id, args),
                            }
            line_out = (_ws().json.dumps(reply, default=str) + "\n").encode("utf-8")
            if caller is not None:
                # Card 1448: a session the parent ended was already answered and cut.
                keys.finish(conn, line_out)
            else:
                conn.sendall(line_out)
        except Exception as e:
            _ws()._bc_log(f"ws rpc bridge client err desk={who} err={type(e).__name__}")
        finally:
            keys.untrack(conn)
            try:
                conn.close()
            except OSError:
                pass
            slots.release()

    def _bridge_serve(port_box: dict[str, _ws().Any], srv_box: dict[str, _ws().Any]) -> None:
        """Sync accept loop (thread). Avoids asyncio Proactor cross-thread stalls.

        Card 1448: a private Unix socket where the OS has one (0700 folder, 0600
        socket, kernel-reported peer user); 127.0.0.1 TCP on Windows.
        """
        try:
            if seat_sock.supported():
                from agent_coord.client.offices import current_host_key

                try:
                    office = current_host_key()
                except ValueError:
                    office = ""
                path = seat_sock.runtime_dir() / seat_sock.socket_name(who, office)
                srv = seat_sock.bind(path)
                srv_box["srv"] = srv
                srv_box["ino"] = _ws().os.lstat(path).st_ino
                srv.listen(_ws().BRIDGE_LISTEN)
                port_box["sock"] = str(path)
            else:
                srv = _ws().socket.socket(_ws().socket.AF_INET, _ws().socket.SOCK_STREAM)
                srv_box["srv"] = srv
                srv.setsockopt(_ws().socket.SOL_SOCKET, _ws().socket.SO_REUSEADDR, 1)
                srv.bind((bridge_host, 0))
                srv.listen(_ws().BRIDGE_LISTEN)
                port_box["port"] = int(srv.getsockname()[1])
        except OSError as e:
            _ws()._bc_log(f"ws rpc bridge bind err desk={who} err={type(e).__name__}")
            port_box["err"] = str(e)[:200]
            return
        try:
            srv.settimeout(0.4)
            while not stop.is_set():
                try:
                    conn, _addr = srv.accept()
                except _ws().socket.timeout:
                    continue
                except OSError:
                    break
                if not slots.acquire(blocking=False):
                    try:
                        conn.sendall((_ws().json.dumps({"id": None, "ok": False, "error": _ws().BRIDGE_BUSY}) + "\n").encode("utf-8"))
                    except OSError:
                        pass
                    try:
                        conn.close()
                    except OSError:
                        pass
                    continue
                try:
                    _ws().threading.Thread(
                        target=_bridge_one,
                        args=(conn,),
                        name=f"mill-ws-rpc-{who}-call",
                        daemon=True,
                    ).start()
                except RuntimeError:
                    slots.release()
                    try:
                        conn.close()
                    except OSError:
                        pass
        finally:
            try:
                srv.close()
            except OSError:
                pass
            if port_box.get("sock"):
                seat_sock.unlink_own(_ws().Path(port_box["sock"]), int(srv_box.get("ino") or 0))

    port_box: dict[str, _ws().Any] = {}
    srv_box: dict[str, _ws().Any] = {}
    bridge_thread = _ws().threading.Thread(
        target=_bridge_serve,
        args=(port_box, srv_box),
        name=f"mill-ws-rpc-{who}",
        daemon=True,
    )
    bridge_thread.start()
    for _ in range(50):
        if port_box.get("port") or port_box.get("sock") or port_box.get("err"):
            break
        await _ws().asyncio.sleep(0.02)
    port = int(port_box.get("port") or 0)
    sock_path = str(port_box.get("sock") or "")
    if not port and not sock_path:
        srv = srv_box.get("srv")
        if srv is not None:
            try:
                srv.close()
            except OSError:
                pass
        bridge_thread.join(timeout=2.0)
        raise RuntimeError("ws rpc bridge: no local port")
    _ws().write_rpc_bridge(who, port=port, secret=secret, pid=my_pid, parent_pid=parent_pid, sock=sock_path)
    _ws().clear_connect_starting(who, pid=my_pid)
    _ws().note_bridge_ready(who)
    _ws()._bc_log(f"ws rpc bridge up desk={who} " + ("unix" if sock_path else f"port={port}"))
    if first_frame is not None:
        try:
            first = _ws().json.loads(first_frame)
        except _ws().json.JSONDecodeError:
            first = None
        if isinstance(first, dict):
            await on_frame(first)
    attempt = 0
    opened = _ws().time.monotonic()
    mux_task: _ws().asyncio.Task | None = None
    terminal_code: int | None = None
    dropped_at: float | None = None

    async def _pause(code: int | None) -> None:
        nonlocal attempt, opened
        if _ws().time.monotonic() - opened >= _ws()._RECONNECT_HEALTHY_S:
            attempt = 0
        opened = _ws().time.monotonic()
        delay = _ws().reconnect_delay_s(attempt)
        attempt += 1
        secs = _ws().retry_notice_seconds(delay)
        what = "seat still held by the dropped socket" if code == _ws().WS_IN_USE_CLOSE else "server restarting"
        print(f"{what}, retrying in {secs}s", file=_ws().sys.stderr, flush=True)
        _ws()._bc_log(f"ws reconnect desk={who} in {secs}s code={code}")
        deadline = _ws().time.monotonic() + secs
        while not stop.is_set() and _ws().time.monotonic() < deadline:
            await _ws().asyncio.sleep(min(0.2, max(0.0, deadline - _ws().time.monotonic())))

    try:
        while not stop.is_set():
            err_box.clear()
            mux_task = _ws().asyncio.create_task(multiplex())
            while not stop.is_set() and not mux_task.done():
                await _ws().asyncio.sleep(0.2)
            if stop.is_set():
                break
            exc = err_box.get("exc")
            code = _ws().close_code_of(exc)
            stale = (
                code == _ws().WS_IN_USE_CLOSE
                and dropped_at is not None
                and _ws().time.monotonic() - dropped_at < _ws()._STALE_SEAT_S
            )
            if reconnect is None or (code in _ws()._TERMINAL_CLOSE and not stale) or exc is None:
                if code in _ws()._TERMINAL_CLOSE:
                    terminal_code = code
                break
            if code != _ws().WS_IN_USE_CLOSE:
                dropped_at = _ws().time.monotonic()
            await _pause(code)
            if stop.is_set():
                break
            fresh = None
            while not stop.is_set():
                try:
                    fresh = await reconnect()
                except _ws().asyncio.CancelledError:
                    raise
                except Exception as e:
                    await _pause(_ws().close_code_of(e))
                    continue
                break
            if fresh is None:
                break
            ws = fresh
            opened = _ws().time.monotonic()
    finally:
        if terminal_code in _ws()._CLOSE_EXIT:
            line = _ws().close_line(terminal_code, err_box.get("exc"), who)
            print(_ws().json.dumps(line), flush=True)
            if line.get("busy"):
                _ws().write_connect_busy(who, line["next"])
            if outcome is not None:
                outcome["exit"] = _ws()._CLOSE_EXIT[terminal_code]
        _ws().clear_rpc_bridge(who, pid=my_pid)
        stop.set()
        if mux_task is not None and not mux_task.done():
            mux_task.cancel()
        if mux_task is not None:
            try:
                await mux_task
            except _ws().asyncio.CancelledError:
                pass
            except Exception:
                pass
        try:
            srv = srv_box.get("srv")
            if srv is not None:
                srv.close()
        except OSError:
            pass
        bridge_thread.join(timeout=2.0)
        _ws()._bc_log(f"ws rpc bridge down desk={who}")
