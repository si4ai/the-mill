# -*- coding: utf-8 -*-
"""Run a command against the sitting link. Doing stays server-side."""
from __future__ import annotations

import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from agent_coord.client.tw.link import _desk, open_session, pointer_path
from agent_coord.client.tw.protocol import bounded_int, command_word, error_lines, fit_argv, lease_token


def runs_path(desk: str):
    pointer = pointer_path(_desk(desk))
    return pointer.with_name(pointer.name + ".runs.json")


def _ts_ms() -> int:
    return time.time_ns() // 1_000_000


def _iso(ms: int) -> str:
    return datetime.datetime.fromtimestamp(
        ms / 1000.0, datetime.timezone.utc
    ).strftime("%Y-%m-%dT%H:%M:%SZ")


def log_file(desk: str, watch_id: str) -> Path:
    pointer = pointer_path(_desk(desk))
    return pointer.with_name(pointer.name + "." + watch_id + ".log")


def _load(desk: str) -> dict[str, dict[str, Any]]:
    path = runs_path(desk)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return raw


def _save(desk: str, runs: dict[str, dict[str, Any]]) -> None:
    path = runs_path(desk)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(runs), encoding="utf-8")
    tmp.replace(path)


def _alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            return False
        code = wintypes.DWORD()
        ok = kernel.GetExitCodeProcess(handle, ctypes.byref(code))
        kernel.CloseHandle(handle)
        return bool(ok) and code.value == 259
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _windows_image(pid: int) -> str:
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(32768)
        buf = ctypes.create_unicode_buffer(size.value)
        kernel.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        ]
        kernel.QueryFullProcessImageNameW.restype = wintypes.BOOL
        ok = kernel.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size))
        if not ok:
            return ""
        return os.path.basename(buf.value)
    finally:
        kernel.CloseHandle(handle)


def _linux_image(pid: int) -> str:
    try:
        return os.path.basename(os.readlink("/proc/%s/exe" % pid))
    except OSError:
        return ""


def _darwin_image(pid: int) -> str:
    import ctypes

    try:
        lib = ctypes.CDLL("libproc.dylib", use_errno=True)
    except OSError:
        return ""
    buf = ctypes.create_string_buffer(4096)
    lib.proc_pidpath.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
    lib.proc_pidpath.restype = ctypes.c_int
    n = lib.proc_pidpath(int(pid), buf, 4096)
    if n <= 0:
        return ""
    return os.path.basename(buf.value[:n].decode("utf-8", "replace"))


def _image_name(pid: int) -> str:
    if pid <= 0:
        return ""
    if os.name == "nt":
        return _windows_image(pid)
    if sys.platform == "darwin":
        return _darwin_image(pid)
    return _linux_image(pid)


def _windows_cmdline(pid: int) -> str:
    """command line for this pid. empty if the pid is closed."""
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    ntdll = ctypes.WinDLL("ntdll")
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        return ""
    try:
        ntdll.NtQueryInformationProcess.argtypes = [
            wintypes.HANDLE,
            wintypes.ULONG,
            wintypes.LPVOID,
            wintypes.ULONG,
            ctypes.POINTER(wintypes.ULONG),
        ]
        ntdll.NtQueryInformationProcess.restype = wintypes.LONG
        need = wintypes.ULONG(0)
        # 60 is ProcessCommandLineInformation. the first call sizes the buffer.
        ntdll.NtQueryInformationProcess(handle, 60, None, 0, ctypes.byref(need))
        size = max(int(need.value or 0), 16)
        buf = ctypes.create_string_buffer(size)
        status = ntdll.NtQueryInformationProcess(
            handle, 60, buf, size, ctypes.byref(need)
        )
        if status < 0 or status > 0:
            return ""
        length = int.from_bytes(buf.raw[:2], "little")
        if length <= 0:
            return ""
        ptr = int.from_bytes(buf.raw[8:16], "little")
        base = ctypes.addressof(buf)
        if base <= ptr < base + size:
            return ctypes.wstring_at(ptr, length // 2)
        end = min(16 + length, size)
        return buf.raw[16:end].decode("utf-16-le", "replace")
    finally:
        kernel.CloseHandle(handle)


def _posix_cmdline(pid: int) -> str:
    try:
        raw = Path("/proc/%s/cmdline" % pid).read_bytes()
    except OSError:
        raw = b""
    if raw:
        return " ".join(
            part.decode("utf-8", "replace") for part in raw.split(b"\0") if part
        )
    if sys.platform != "darwin":
        return ""
    try:
        out = subprocess.check_output(
            ["ps", "-p", str(int(pid)), "-o", "command="],
            stderr=subprocess.DEVNULL,
            timeout=2,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return out.decode("utf-8", "replace").strip()


def _cmdline(pid: int) -> str:
    if pid <= 0:
        return ""
    if os.name == "nt":
        return _windows_cmdline(pid)
    return _posix_cmdline(pid)


def _python_image(name: str) -> bool:
    base = name.lower()
    if base.endswith(".exe"):
        base = base[:-4]
    return base == "python" or base.startswith("python")


def _cmdline_is_tw(text: str) -> bool:
    """true when the command line is the tw console script or python -m of it."""
    if not text:
        return False
    folded = text.lower()
    if re.search(
        r"(?:^|[\s\"'])-m[\s\"']+agent_coord\.client\.tw(?:$|[\s\"'])",
        folded,
    ):
        return True
    # a path whose last step is the tw script. a later bare argument does not count.
    return re.search(r"[\\/]tw(?:\.exe)?(?=$|[\s\"'])", folded) is not None


def _still_tw(pid: int) -> bool:
    """the pid is alive and still the tw wrapper.

    a console script's image is python, not tw. the command line names tw.
    a reused pid whose program is python but not tw is not the wrapper.
    """
    if pid <= 0 or not _alive(pid):
        return False
    image = _image_name(pid).lower()
    if image in {"tw", "tw.exe"}:
        return True
    if not _python_image(image):
        return False
    return _cmdline_is_tw(_cmdline(pid))


def _end(pid: int) -> None:
    if pid <= 0:
        return
    if os.name == "nt":
        import ctypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = kernel.OpenProcess(0x0001, False, pid)
        if not handle:
            return
        kernel.TerminateProcess(handle, 1)
        kernel.CloseHandle(handle)
        return
    try:
        os.kill(pid, 15)
    except OSError:
        return


def _reclaim_lost(desk: str) -> None:
    """Drop a row whose wrapper is already gone. connect records the crash."""
    runs = _load(desk)
    if not runs:
        return
    kept: dict[str, dict[str, Any]] = {}
    changed = False
    for watch_id, row in runs.items():
        if not isinstance(row, dict):
            changed = True
            continue
        if row.get("state") == "finished":
            kept[watch_id] = row
            continue
        tw_pid = int(row.get("tw_pid") or 0)
        if tw_pid and not _alive(tw_pid):
            if row.get("start") and row.get("exit_code") is None:
                kept[watch_id] = row
                continue
            changed = True
            continue
        kept[watch_id] = row
    if changed:
        _save(desk, kept)


def list_runs(desk: str) -> list[dict[str, Any]]:
    _reclaim_lost(desk)
    runs = _load(desk)
    kept: dict[str, dict[str, Any]] = {}
    rows: list[dict[str, Any]] = []
    for watch_id, row in runs.items():
        if not isinstance(row, dict):
            continue
        pid = int(row.get("pid") or 0)
        finished = row.get("state") == "finished"
        if not finished and not _alive(pid):
            if row.get("start") and row.get("exit_code") is None:
                kept[watch_id] = row
            continue
        kept[watch_id] = row
        item: dict[str, Any] = {
            "watch_id": watch_id,
            "pid": pid,
            "argv": list(row.get("argv") or []),
        }
        if finished:
            item["exit_code"] = row.get("exit_code")
        rows.append(item)
    if kept != runs:
        _save(desk, kept)
    return rows


def running_runs(desk: str) -> list[dict[str, Any]]:
    """Runs still going. The pid here is tw's pid, the one a stop would signal."""
    stored = _load(desk)
    rows: list[dict[str, Any]] = []
    for row in list_runs(desk):
        if row.get("exit_code") is not None:
            continue
        full = stored.get(row["watch_id"])
        if not isinstance(full, dict):
            continue
        rows.append(
            {
                "watch_id": row["watch_id"],
                "tw_pid": int(full.get("tw_pid") or 0),
                "command": list(full.get("argv") or row.get("argv") or []),
                "start": str(full.get("start") or ""),
                "log": str(full.get("log") or ""),
            }
        )
    return rows


def stop_run(desk: str, watch_id: str) -> int:
    wid = str(watch_id or "").strip()
    runs = _load(desk)
    row = runs.get(wid)
    if not isinstance(row, dict):
        return 1
    if row.get("state") == "finished":
        return 0
    row["stop"] = True
    runs[wid] = row
    _save(desk, runs)
    pid = int(row.get("pid") or 0)
    deadline = time.time() + 5.0
    while time.time() < deadline:
        if not _alive(pid):
            return 0
        time.sleep(0.05)
    if _alive(pid):
        _end(pid)
    deadline = time.time() + 2.0
    while time.time() < deadline:
        if not _alive(pid):
            return 0
        time.sleep(0.05)
    return 1


def _pending(conn: Any) -> bool:
    if os.name == "nt":
        import ctypes
        import msvcrt
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        avail = wintypes.DWORD()
        handle = msvcrt.get_osfhandle(conn.fileno())
        ok = kernel.PeekNamedPipe(handle, None, 0, None, ctypes.byref(avail), None)
        return bool(ok) and avail.value > 0
    import select

    readable, _, _ = select.select([conn], [], [], 0)
    return bool(readable)


def _flagged(desk: str, watch_id: str) -> bool:
    row = _load(desk).get(watch_id)
    return isinstance(row, dict) and bool(row.get("stop"))


def _drop(desk: str, watch_id: str) -> None:
    runs = _load(desk)
    if watch_id in runs:
        runs.pop(watch_id, None)
        _save(desk, runs)


def reconcile_ghosts(desk: str, outbox) -> list[str]:
    """A started run with no exit whose tw pid is gone or reused.

    Records a lost crash on the run and in the hop file. Returns watch ids
    that are still live. The host list stays unsent until its call is named.
    """
    runs = _load(desk)
    now = _ts_ms()
    live: list[str] = []
    changed = False
    for watch_id, row in list(runs.items()):
        if not isinstance(row, dict):
            continue
        if row.get("state") == "finished" or row.get("exit_code") is not None:
            continue
        if not row.get("start") or row.get("reconciled"):
            continue
        tw_pid = int(row.get("tw_pid") or 0)
        if _still_tw(tw_pid):
            live.append(watch_id)
            continue
        body = {
            "watch_id": watch_id,
            "kind": "crash",
            "cause": "lost",
            "exit_code": 1,
            "ts_ms": now,
        }
        try:
            outbox.add(body)
        except OSError:
            continue
        fresh = dict(row)
        fresh["state"] = "finished"
        fresh["exit_code"] = 1
        fresh["cause"] = "lost"
        fresh["ts_ms"] = now
        fresh["reconciled"] = True
        fresh["tw_pid"] = 0
        runs.pop(watch_id, None)
        runs[watch_id] = fresh
        changed = True
    if changed:
        finished = [
            key
            for key, item in runs.items()
            if isinstance(item, dict) and item.get("state") == "finished"
        ]
        for key in finished[:-20]:
            runs.pop(key, None)
        _save(desk, runs)
    return live


def _store_finished(desk: str, watch_id: str, row: dict[str, Any]) -> None:
    """Keep a finished run so a later list can show its exit."""
    runs = _load(desk)
    runs.pop(watch_id, None)
    runs[watch_id] = row
    finished = [
        key
        for key, item in runs.items()
        if isinstance(item, dict) and item.get("state") == "finished"
    ]
    for key in finished[:-20]:
        runs.pop(key, None)
    _save(desk, runs)


def _live_snapshot(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "watch_id": row["watch_id"],
        "pid": int(row["pid"]),
        "kind": "",
        "exit_code": None,
        "stdout_bytes": 0,
        "stderr_bytes": 0,
        "log": False,
        "sample": {},
    }


def _local_status(desk: str, watch_id: str | None) -> dict[str, Any] | None:
    """A live local run. Byte counts stay on the sit link."""
    rows: list[dict[str, Any]] = []
    for row in list_runs(desk):
        if watch_id and row["watch_id"] != watch_id:
            continue
        if row.get("exit_code") is not None:
            rows.append(
                {
                    "watch_id": row["watch_id"],
                    "pid": int(row["pid"]),
                    "kind": "exit",
                    "exit_code": row["exit_code"],
                    "stdout_bytes": 0,
                    "stderr_bytes": 0,
                    "log": False,
                    "sample": {},
                }
            )
            continue
        rows.append(_live_snapshot(row))
    if watch_id:
        if not rows:
            return None
        out: dict[str, Any] = {
            "type": "reply",
            "ok": True,
            "msg": "status",
            "watch_id": watch_id,
        }
        out["snapshot"] = rows[0]
        return out
    if not rows:
        return None
    return {"type": "reply", "ok": True, "msg": "status", "snapshot": rows}


def _status_miss(reply: Any) -> bool:
    if not isinstance(reply, dict) or reply.get("ok") is True:
        return False
    return str(reply.get("msg") or "") in ("missing", "down")


def query_status(desk: str, watch_id: str | None = None) -> dict[str, Any]:
    who = _desk(desk)
    local = _local_status(who, watch_id)
    try:
        session = open_session(who)
    except OSError:
        if local is not None:
            return local
        return {"type": "reply", "ok": False, "msg": "down"}
    try:
        msg: dict[str, Any] = {"type": "status"}
        if watch_id:
            msg["watch_id"] = watch_id
        reply = session.request(msg)
        if _status_miss(reply) and local is not None:
            return local
        return reply if isinstance(reply, dict) else {"type": "reply", "ok": False, "msg": "bad"}
    except OSError:
        if local is not None:
            return local
        return {"type": "reply", "ok": False, "msg": "down"}
    finally:
        session.close()


def _mirror(stream: Any, chunk: bytes) -> None:
    buf = getattr(stream, "buffer", None)
    if buf is not None:
        buf.write(chunk)
        buf.flush()
        return
    stream.write(chunk.decode("utf-8", "replace"))
    stream.flush()


_LOG_LINE_MAX = 4096


def _hold_log_line(sink: Any, held: dict[str, bytearray], key: str, chunk: bytes) -> None:
    """Add a byte to its stream's pending log line. Call with the pump lock held.

    The two pipes are read by two threads, so bytes written one at a time would
    cut one stream's line with the other's. A stream's line reaches the log whole,
    at its newline, or after _LOG_LINE_MAX bytes of a line with none.
    """
    line = held.setdefault(key, bytearray())
    line += chunk
    if chunk == b"\n" or len(line) >= _LOG_LINE_MAX:
        _release_log_line(sink, held, key)


def _release_log_line(sink: Any, held: dict[str, bytearray], key: str) -> None:
    """Write what a stream still holds, an unterminated last line included. Call with the pump lock held."""
    line = held.pop(key, None)
    if line and sink is not None:
        sink.write(bytes(line))
        sink.flush()


def _pump(
    stream: Any,
    sink: Any,
    key: str,
    lock: Any,
    counters: dict[str, int],
    mirror: Any,
    cap: Any = None,
    held: dict[str, bytearray] | None = None,
) -> None:
    if stream is None:
        return
    if held is None:
        held = {}
    while True:
        # one byte. a 4096 read on a pipe waits until that many bytes or exit.
        chunk = stream.read(1)
        if not chunk:
            with lock:
                _release_log_line(sink, held, key)
            return
        with lock:
            counters[key] = counters.get(key, 0) + len(chunk)
            counters[key + "_last"] = chunk
            _hold_log_line(sink, held, key, chunk)
            if cap is not None:
                cap.feed(key, chunk, mirror)
            elif mirror is not None:
                try:
                    _mirror(mirror, chunk)
                except OSError:
                    pass


def _drain_pumps(pumps: list[Any], lock: Any, counters: dict[str, int], idle: float = 2.0) -> None:
    """Wait until every pump has read its pipe to the end before the cap finishes or the log closes.

    A fixed join gave up after a few seconds, and on a slow or loaded host a pump still
    copying output one byte at a time lost the rest: held bytes were never printed and the
    log was closed under the pump. Keep waiting while the byte counters move, and stop only
    when no pump has moved a byte for idle seconds (a grandchild still holds the pipe open).
    """
    last: tuple[int, ...] | None = None
    since = time.monotonic()
    while any(pump.is_alive() for pump in pumps):
        for pump in pumps:
            pump.join(0.05)
        with lock:
            now = tuple(int(counters.get(key, 0)) for key in ("stdout", "stderr", "stdin"))
        if now != last:
            last = now
            since = time.monotonic()
        elif time.monotonic() - since >= idle:
            return


def _argv_bytes(argv: list[str]) -> int:
    """Byte length of the arguments handed to the child. Separators are not counted."""
    total = 0
    for part in argv:
        total += len(part.encode("utf-8"))
    return total


def _feed_stdin(stream: Any, proc_stdin: Any, lock: Any, counters: dict[str, int]) -> None:
    """Copy the caller's stdin to the child and count the bytes that were written."""
    try:
        while True:
            chunk = stream.read(1)
            if not chunk:
                break
            proc_stdin.write(chunk)
            proc_stdin.flush()
            with lock:
                counters["stdin"] = counters.get("stdin", 0) + len(chunk)
    except OSError:
        pass
    finally:
        try:
            proc_stdin.close()
        except OSError:
            pass


def _finish_event(
    code: int, *, stopped: bool, crashed: bool
) -> tuple[int, str, str | None]:
    """exit code, kind, and cause for a run that has ended.

    a stop stays an exit. the signal from that stop is not a crash.
    an outside signal is a crash, and the code is 128 plus the signal
    so tw does not exit with only the low 8 bits.
    """
    signaled = code < 0 and not stopped
    if signaled:
        code = 128 + ((-code) & 127)
    if crashed or signaled:
        return code, "crash", "killed"
    return code, "exit", "stopped" if stopped else None


def _event_body(
    watch_id: str,
    kind: str,
    pid: int,
    *,
    cause: str | None = None,
    exit_code: int | None = None,
) -> dict[str, Any]:
    msg: dict[str, Any] = {
        "type": "event",
        "watch_id": watch_id,
        "kind": kind,
        "pid": pid,
    }
    if cause:
        msg["cause"] = cause
    if exit_code is not None:
        msg["exit_code"] = exit_code
    msg["ts_ms"] = _ts_ms()
    return msg


def _end_all(procs: list[Any]) -> None:
    for proc in procs:
        if proc.poll() is None:
            proc.terminate()
    for proc in procs:
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=2)


def _assign_job(pid: int):
    """Windows: the child ends when the job handle closes with this process."""
    if os.name != "nt" or pid <= 0:
        return None
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)

    class _Basic(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _Io(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_ulonglong),
            ("WriteOperationCount", ctypes.c_ulonglong),
            ("OtherOperationCount", ctypes.c_ulonglong),
            ("ReadTransferCount", ctypes.c_ulonglong),
            ("WriteTransferCount", ctypes.c_ulonglong),
            ("OtherTransferCount", ctypes.c_ulonglong),
        ]

    class _Ext(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _Basic),
            ("IoInfo", _Io),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    job = kernel.CreateJobObjectW(None, None)
    if not job:
        return None
    info = _Ext()
    info.BasicLimitInformation.LimitFlags = 0x2000
    if not kernel.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
        kernel.CloseHandle(job)
        return None
    proc = kernel.OpenProcess(0x0101, False, pid)
    if not proc:
        kernel.CloseHandle(job)
        return None
    ok = kernel.AssignProcessToJobObject(job, proc)
    kernel.CloseHandle(proc)
    if not ok:
        kernel.CloseHandle(job)
        return None
    return job


def _close_job(job) -> None:
    if not job:
        return
    import ctypes

    ctypes.WinDLL("kernel32", use_last_error=True).CloseHandle(job)


def _arm_forward(procs: list[Any], killed: threading.Event):
    """Forward a stop of this process to the child. Returns a restore callable."""
    if os.name == "nt":
        import ctypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        handler_type = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_uint)

        def _on_ctrl(ctrl):
            if ctrl in (0, 1):
                killed.set()
                _end_all(procs)
            return 0

        held = handler_type(_on_ctrl)
        kernel.SetConsoleCtrlHandler(held, 1)

        def restore() -> None:
            kernel.SetConsoleCtrlHandler(held, 0)

        restore.held = held
        return restore

    import signal

    previous: dict[int, Any] = {}

    def _on_signal(signum, frame):
        killed.set()
        _end_all(procs)
        prev = previous.get(signum)
        if callable(prev):
            prev(signum, frame)

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            previous[sig] = signal.signal(sig, _on_signal)
        except (ValueError, OSError):
            pass

    def restore() -> None:
        for sig, prev in previous.items():
            try:
                signal.signal(sig, prev)
            except (ValueError, OSError):
                pass

    return restore


def _session_name() -> str | None:
    """The paired session name this process rides (root for the connect's own shell), else None."""
    try:
        from agent_coord.client.seat import sock

        name = sock.env_session_name() or ""
    except Exception:
        return None
    return name if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name) else None


def _recipe() -> None:
    from agent_coord.client.session_errors import tw_bridge_hint

    print(tw_bridge_hint(), file=sys.stderr)


_WATCH_ENV = "MILL_TW_WATCH"
_WATCH_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_PYTHONS = frozenset({"python", "python3", "py"})


def _link_failed(exc: OSError) -> None:
    """Card 1525: the link did not open. With a live session the connect is there, so do not say it is not."""
    from agent_coord.client.seat.sock import env_endpoint

    ep = env_endpoint()
    if ep and not ep.get("ended"):
        why = "its link file is missing" if isinstance(exc, FileNotFoundError) else (
            "its link refused" if isinstance(exc, ConnectionRefusedError) else "its link did not match the connect")
        print("tw: this session's connect is up, but tw could not use it: %s. Restart the connect." % why,
              file=sys.stderr)
        return
    _recipe()


def _launch_argv(argv: list[str]) -> list[str]:
    """Card 1532: a bare python, python3 or py that PATH does not find runs under the interpreter tw runs under."""
    head = argv[0]
    if head.casefold() in _PYTHONS and shutil.which(head) is None and sys.executable:
        return [sys.executable, *argv[1:]]
    return argv


def _not_found(argv: list[str]) -> str:
    # The program word is what the caller typed; it goes through the mill redactor before it is printed.
    from agent_coord.server.redact import redact_secrets

    return "tw: %s not found on PATH (name its full path, or put its folder on PATH)" % redact_secrets(argv[0])


def _desk_forward(verb: str, args: dict[str, Any], watch_id: str) -> Any:
    """Forward from this tw process. It already shares the connect's shell."""
    from agent_coord.client.ws import mill_ws_call

    body = dict(args)
    body["verb"] = verb
    body["watch_id"] = watch_id
    return mill_ws_call(body, via_run=False)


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
    _reclaim_lost(who)
    if not argv or any(not isinstance(part, str) or part == "" for part in argv):
        return 2
    if watch_id is None:
        watch_id = "tw-" + uuid.uuid4().hex[:16]
    else:
        watch_id = str(watch_id).strip()
        if not watch_id:
            return 2
    # Card 1502: a run started inside another run inherits that run's id here.
    outer_watch = os.environ.get(_WATCH_ENV, "").strip() or None
    if outer_watch is not None and (outer_watch == watch_id or not _WATCH_ID.fullmatch(outer_watch)):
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
    try:
        if linked is None:
            try:
                session = open_session(who)
            except OSError as exc:
                _link_failed(exc)
                return 1
            try:
                registered = session.request(
                    {"type": "register", "key": watch_id, "argv": fit_argv(list(argv))}
                )
            except OSError:
                _recipe()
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

        def _send(body: dict[str, Any]) -> dict[str, Any] | None:
            if session is None:
                _note()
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
                return None
            if isinstance(reply, dict) and reply.get("ok") is True:
                return reply
            return None

        from agent_coord.client.tw.run_ipc import RunGate

        gate = RunGate(who, watch_id, call_fn or _desk_forward, _send)
        try:
            gate.open()
        except OSError as exc:
            print("tw: run endpoint failed: %s" % exc, file=sys.stderr)
            return 1
        env = os.environ.copy()
        env[_WATCH_ENV] = watch_id
        try:
            proc = subprocess.Popen(
                _launch_argv(argv),
                stdin=subprocess.PIPE if stdin_stream is not None else None,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
            )
        except FileNotFoundError:
            print(_not_found(argv), file=sys.stderr)
            return 1
        except OSError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        procs.append(proc)
        job = _assign_job(proc.pid)
        if arm_forward:
            restore = _arm_forward(procs, killed)
        target = Path(log_path) if log_path else log_file(who, watch_id)
        target.parent.mkdir(parents=True, exist_ok=True)
        sink = open(target, "ab")
        print("%s pid=%s log=%s" % (watch_id, os.getpid(), target), file=sys.stderr, flush=True)
        counters = {"stdout": 0, "stderr": 0, "stdin": 0}
        # Cards 1613 and 1631: the log keeps every byte; the caller sees a tunable cap unless --full or 0.
        resolved_cap, _cap_err = resolve_cap_bytes(cap_bytes, full=full)
        cap = OutputCap(full=full or resolved_cap == 0, cap_bytes=resolved_cap)
        argv_bytes = _argv_bytes(argv)
        if stdin_stream is not None and proc.stdin is not None:
            pumps.append(
                threading.Thread(
                    target=_feed_stdin,
                    args=(stdin_stream, proc.stdin, lock, counters),
                    daemon=True,
                )
            )
        pumps.append(
            threading.Thread(
                target=_pump,
                args=(proc.stdout, sink, "stdout", lock, counters, sys.stdout, cap, held),
                daemon=True,
            )
        )
        pumps.append(
            threading.Thread(
                target=_pump,
                args=(proc.stderr, sink, "stderr", lock, counters, sys.stderr, cap, held),
                daemon=True,
            )
        )
        for pump in pumps:
            pump.start()
        observed_ms = _ts_ms()
        observed = _iso(observed_ms)
        runs = _load(who)
        runs[watch_id] = {
            "pid": proc.pid,
            "argv": list(argv),
            "stop": False,
            "tw_pid": os.getpid(),
            "log": str(target),
            "start": observed,
        }
        _save(who, runs)
        started = True
        start_body = _event_body(watch_id, "start", proc.pid)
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
        sess_name = _session_name()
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
            if _flagged(who, watch_id):
                stopped = True
                break
            if session is not None and not getattr(session, "relay", False):
                msg = None
                try:
                    with session_lock:
                        ready = _pending(session._conn) if session is not None else False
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
            _end_all(procs)
        else:
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                _end_all(procs)
        _drain_pumps(pumps, lock, counters)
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
        code, kind_name, cause = _finish_event(
            code, stopped=stopped, crashed=crashed
        )
        body = _event_body(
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
            session=_session_name(),
            parent_watch_id=outer_watch,
            version=package_version(),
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
                list(_load(who).items()),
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
        _end_all(procs)
        _drain_pumps(pumps, lock, counters, idle=1.0)
        if restore is not None:
            restore()
        _close_job(job)
        if cap is not None and sink is not None:
            # Card 1613: an error after the pumps ended still prints what the cap held back.
            with lock:
                cap.finish({"stdout": sys.stdout, "stderr": sys.stderr}, str(target))
        if sink is not None:
            with lock:
                for key in list(held):
                    _release_log_line(sink, held, key)
            sink.close()
        if finished is not None:
            _store_finished(who, watch_id, finished)
        elif started:
            _drop(who, watch_id)
        if gate is not None:
            gate.close()
        if session is not None:
            try:
                session.close()
            except OSError:
                pass
