"""Main watched-command runner."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any
from agent_coord.client.tw.link import _desk
from agent_coord.client.tw.protocol import bounded_int, command_word, error_lines, fit_argv, lease_token

import agent_coord.client.tw.proc as _proc


def self_reported_tokens(env) -> tuple[int | None, str | None]:
    """Card 1322: (tokens, tokens_na) the desk self-reports for this run, from MILL_TW_TOKENS
    (a non-negative integer) or MILL_TW_TOKENS_NA (a short reason token such as not_exposed).
    A count wins over a reason. A bad value is ignored, so the run stays missing, never zero."""
    import re

    from agent_coord.client.tw.protocol import bounded_int

    raw = str(env.get("MILL_TW_TOKENS", "") or "").strip()
    if raw.isdigit():
        got = bounded_int(int(raw))
        if got is not None:
            return got, None
    na = str(env.get("MILL_TW_TOKENS_NA", "") or "").strip()
    if re.fullmatch(r"[a-z][a-z0-9_]{0,31}", na):
        return None, na
    return None, None


def run_argv(
    desk: str,
    argv: list[str],
    log_path: str | None = None,
    *,
    arm_forward: bool = False,
    linked: Any = None,
    watch_id: str | None = None,
    call_fn: Any = None,
    card: int | None = None,
    pr: int | None = None,
    stdin_stream: Any = None,
    full: bool = False,
    cap_bytes: int | None = None,
) -> int:
    from agent_coord.client.tw.cap import OutputCap, repeat_notice, resolve_cap_bytes

    who = _desk(desk)
    _proc._reclaim_lost(who)
    if not argv or any(not isinstance(part, str) or part == "" for part in argv):
        return 2
    if watch_id is None:
        watch_id = "tw-" + uuid.uuid4().hex[:16]
    else:
        watch_id = str(watch_id).strip()
        if not watch_id:
            return 2
    # Card 1502: a run started inside another run inherits that run's id here.
    outer_watch = os.environ.get(_proc._WATCH_ENV, "").strip() or None
    if outer_watch is not None and (outer_watch == watch_id or not _proc._WATCH_ID.fullmatch(outer_watch)):
        outer_watch = None  # the office refuses a parent that is not a watch id, or names the run itself
    session: Any = linked
    gate: Any = None
    sink = None
    cap = None
    lock = threading.Lock()
    pumps: list[threading.Thread] = []
    counters: dict[str, int] = {}
    held: dict[str, bytearray] = {}
    procs: list[Any] = []
    finished: dict[str, Any] | None = None
    started = False
    job = None
    restore = None
    killed = threading.Event()
    session_lock = threading.Lock()
    undelivered_end: dict[str, Any] | None = None
    try:
        if linked is None:
            try:
                session = _proc.open_session(who)
            except OSError as exc:
                _proc._link_failed(exc)
                return 1
            try:
                registered = session.request(
                    {"type": "register", "key": watch_id, "argv": fit_argv(list(argv))}
                )
            except OSError:
                _proc._recipe()
                return 1
            if not (isinstance(registered, dict) and registered.get("ok") is True):
                print(
                    "tw: the link refused this run: %s"
                    % ((registered or {}).get("msg") or (registered or {}).get("code") or "no reason given"),
                    file=sys.stderr,
                )
                return 1
        noted = False

        def _lose() -> None:
            nonlocal session
            if session is None:
                return
            try:
                session.close()
            except OSError:
                pass
            session = None

        def _note() -> None:
            nonlocal noted
            if noted:
                return
            noted = True
            from agent_coord.client.session_errors import tw_link_lost

            print(tw_link_lost(), file=sys.stderr)

        def _keep_end(body: dict[str, Any]) -> None:
            # Card 1636: an end hop the link did not take waits in the hop file for the next connect.
            nonlocal undelivered_end
            if body.get("kind") in ("exit", "crash"):
                undelivered_end = dict(body)
                _proc.keep_undelivered_exit(who, body)

        def _send(body: dict[str, Any]) -> dict[str, Any] | None:
            if session is None:
                _note()
                _keep_end(body)
                return None
            try:
                with session_lock:
                    if session is None:
                        _note()
                        return None
                    reply = session.request(body)
            except OSError:
                _lose()
                _note()
                _keep_end(body)
                return None
            if isinstance(reply, dict) and reply.get("ok") is True:
                return reply
            _keep_end(body)
            return None

        from agent_coord.client.tw.run_ipc import RunGate

        gate = RunGate(who, watch_id, call_fn or _proc._desk_forward, _send)
        try:
            gate.open()
        except OSError as exc:
            print("tw: run endpoint failed: %s" % exc, file=sys.stderr)
            return 1
        env = os.environ.copy()
        env[_proc._WATCH_ENV] = watch_id
        try:
            proc = subprocess.Popen(
                _proc._launch_argv(argv),
                stdin=subprocess.PIPE if _proc._feed_piped_stdin(stdin_stream) else None,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
            )
        except FileNotFoundError:
            print(_proc._not_found(argv), file=sys.stderr)
            return 1
        except OSError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        procs.append(proc)
        job = _proc._assign_job(proc.pid)
        if arm_forward:
            restore = _proc._arm_forward(procs, killed)
        target = Path(log_path) if log_path else _proc.log_file(who, watch_id)
        target.parent.mkdir(parents=True, exist_ok=True)
        sink = open(target, "ab")
        print("%s pid=%s log=%s" % (watch_id, os.getpid(), target), file=sys.stderr, flush=True)
        counters = {"stdout": 0, "stderr": 0, "stdin": 0}
        # Cards 1613 and 1631: the log keeps every byte; the caller sees a tunable cap unless --full or 0.
        resolved_cap, _cap_err = resolve_cap_bytes(cap_bytes, full=full)
        cap = OutputCap(full=full or resolved_cap == 0, cap_bytes=resolved_cap)
        argv_bytes = _proc._argv_bytes(argv)
        if _proc._feed_piped_stdin(stdin_stream) and proc.stdin is not None:
            pumps.append(
                threading.Thread(
                    target=_proc._feed_stdin,
                    args=(stdin_stream, proc.stdin, lock, counters),
                    daemon=True,
                )
            )
        pumps.append(
            threading.Thread(
                target=_proc._pump,
                args=(proc.stdout, sink, "stdout", lock, counters, sys.stdout, cap, held),
                daemon=True,
            )
        )
        pumps.append(
            threading.Thread(
                target=_proc._pump,
                args=(proc.stderr, sink, "stderr", lock, counters, sys.stderr, cap, held),
                daemon=True,
            )
        )
        for pump in pumps:
            pump.start()
        observed_ms = _proc._ts_ms()
        observed = _proc._iso(observed_ms)
        runs = _proc._load(who)
        runs[watch_id] = {
            "pid": proc.pid,
            "argv": list(argv),
            "stop": False,
            "tw_pid": os.getpid(),
            "log": str(target),
            "start": observed,
        }
        _proc._save(who, runs)
        started = True
        start_body = _proc._event_body(watch_id, "start", proc.pid)
        start_body["ts_ms"] = observed_ms
        card_id = bounded_int(card, positive=True)
        pr_id = bounded_int(pr, positive=True)
        if card_id is not None:
            start_body["card"] = card_id
        if pr_id is not None:
            start_body["pr"] = pr_id
        word = command_word(argv)
        if word is not None:
            start_body["cmd"] = word
        # Card 1596: the start names the paired session it rides, so the office counts the run
        # on that session (the connect posts the hop itself, unstamped).
        sess_name = _proc._session_name()
        if sess_name:
            start_body["session"] = sess_name
        # Card 1522: the office reads the nesting parent from the start hop, so the outer run's id rides it.
        if outer_watch:
            start_body["parent_watch_id"] = outer_watch
        start_ms = observed_ms
        # Card 1321: a woken run exported MILL_LEASE; a run started by hand has none.
        lease = lease_token(os.environ.get("MILL_LEASE"))
        if lease is not None:
            start_body["wake_lease"] = lease
        _send(start_body)
        stopped = False
        crashed = False
        while proc.poll() is None:
            if killed.is_set():
                crashed = True
                break
            if _proc._flagged(who, watch_id):
                stopped = True
                break
            if session is not None and not getattr(session, "relay", False):
                msg = None
                try:
                    with session_lock:
                        ready = _proc._pending(session._conn) if session is not None else False
                        if ready:
                            msg = session.read()
                except OSError:
                    _lose()
                    _note()
                    msg = None
                if msg is not None:
                    if (
                        isinstance(msg, dict)
                        and msg.get("type") == "stop"
                        and str(msg.get("watch_id") or "") == watch_id
                        and str(msg.get("reason") or "") != "sit-end"
                    ):
                        stopped = True
                        break
                    continue
            time.sleep(0.05)
        if stopped or crashed:
            _proc._end_all(procs)
        else:
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                _proc._end_all(procs)
        _proc._drain_pumps(pumps, lock, counters)
        with lock:
            cap.finish({"stdout": sys.stdout, "stderr": sys.stderr}, str(target))
        with lock:
            stdout_bytes = int(counters.get("stdout", 0))
            stderr_bytes = int(counters.get("stderr", 0))
            stdin_bytes = int(counters.get("stdin", 0))
        code = proc.returncode
        if code is None:
            code = 1
        code = int(code)
        code, kind_name, cause = _proc._finish_event(
            code, stopped=stopped, crashed=crashed
        )
        body = _proc._event_body(
            watch_id, kind_name, proc.pid, cause=cause, exit_code=code
        )
        bytes_in = bounded_int(argv_bytes + stdin_bytes)
        bytes_out = bounded_int(stdout_bytes + stderr_bytes)
        if bytes_in is not None:
            body["bytes_in"] = bytes_in
        if bytes_out is not None:
            body["bytes_out"] = bytes_out
        body["stdout_bytes"] = stdout_bytes
        body["stderr_bytes"] = stderr_bytes
        body["capped"] = cap.capped
        body["shown_bytes"] = cap.shown_bytes
        body["log"] = True
        # Card 1502: one record, the same object on the exit hop and on stderr. The command word only (card 1303).
        from agent_coord.helpers import tw_record
        from agent_coord.install.packver import package_version

        reported = self_reported_tokens(os.environ)
        record = tw_record.build(
            watch_id=watch_id,
            command=word,
            start_ms=start_ms,
            end_ms=int(body["ts_ms"]),
            exit_code=code,
            cause=cause,
            card=card_id,
            pr=pr_id,
            bytes_in=bytes_in,
            bytes_out=bytes_out,
            desk=who,
            session=_proc._session_name(),
            parent_watch_id=outer_watch,
            version=package_version(),
            # Card 1631: the record carries the cap facts to the office (the link keeps record keys it cleans).
            capped=cap.capped,
            shown_bytes=cap.shown_bytes,
            cap_bytes=cap.cap_bytes,
            # Card 1322: the desk self-reports this run's tokens (MILL_TW_TOKENS) or why the
            # platform exposes none (MILL_TW_TOKENS_NA). Unset leaves the run missing, not zero.
            tokens=reported[0],
            tokens_na=reported[1],
        )
        body["record"] = record
        got = _send(body)
        if isinstance(got, dict):
            for line in error_lines(got.get("errors")):
                print(line, file=sys.stderr)
        mid_line = stderr_bytes > 0 and counters.get("stderr_last") not in (None, b"\n")
        out_sha = cap.digest.hexdigest()
        try:
            notice = repeat_notice(
                list(_proc._load(who).items()),
                watch_id,
                list(argv),
                code,
                stdout_bytes + stderr_bytes,
                out_sha,
                cap_bytes=cap.cap_bytes,
            )
        except (OSError, ValueError, TypeError):
            notice = None
        if notice:
            print(("\n" if mid_line else "") + notice, file=sys.stderr, flush=True)
            mid_line = False
        finished = {
            "pid": proc.pid,
            "argv": list(argv),
            "stop": False,
            "tw_pid": 0,
            "state": "finished",
            "exit_code": code,
            "log": str(target),
            "out_bytes": stdout_bytes + stderr_bytes,
            "shown_bytes": cap.shown_bytes,
            "capped": cap.capped,
            "cap_bytes": cap.cap_bytes,
            "out_sha": out_sha,
        }
        # The record is its own line: a wrapped stderr that stopped mid-line gets one newline first.
        # Card 1502: the printed record goes through the mill redactor (a CodeQL sanitizer). The session
        # name comes from the connect's local bridge, which the scanner reads as derived from the secret.
        from agent_coord.server.redact import redact_secrets

        print(redact_secrets(("\n" if mid_line else "") + tw_record.line(record)), file=sys.stderr, flush=True)
        return code
    finally:
        if gate is not None:
            gate.begin_exit()
        _proc._end_all(procs)
        _proc._drain_pumps(pumps, lock, counters, idle=1.0)
        if restore is not None:
            restore()
        _proc._close_job(job)
        if cap is not None and sink is not None:
            # Card 1613: an error after the pumps ended still prints what the cap held back.
            with lock:
                cap.finish({"stdout": sys.stdout, "stderr": sys.stderr}, str(target))
        if sink is not None:
            with lock:
                for key in list(held):
                    _proc._release_log_line(sink, held, key)
            sink.close()
        if finished is not None:
            # Write the finished row and any undelivered end together so readers
            # never observe a finished run that has lost its pending exit.
            if undelivered_end is not None:
                from .exit_spool import UNDELIVERED, _hop

                finished[UNDELIVERED] = _hop(undelivered_end)
            _proc._store_finished(who, watch_id, finished)
        elif started:
            _proc._drop(who, watch_id)
        if gate is not None:
            gate.close()
        if session is not None:
            try:
                session.close()
            except OSError:
                pass
