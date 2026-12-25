"""OS process start time, process table, ancestry, and parent lookup."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import agent_coord.client.tw.run_ipc as _run_ipc


def process_start(pid: int) -> int | None:
    """Stable start stamp for pid. None when this OS cannot read one (fail closed)."""
    who = int(pid)
    if who <= 0:
        return None
    if os.name == "nt":
        return _run_ipc._win_start(who)
    if sys.platform.startswith("linux"):
        return _run_ipc._linux_start(who)
    if sys.platform == "darwin":
        return _run_ipc._darwin_start(who)
    return None

def _win_start(pid: int) -> int | None:
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL

    class FILETIME(ctypes.Structure):
        _fields_ = [("lo", wintypes.DWORD), ("hi", wintypes.DWORD)]

    kernel.GetProcessTimes.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(FILETIME),
        ctypes.POINTER(FILETIME),
        ctypes.POINTER(FILETIME),
        ctypes.POINTER(FILETIME),
    ]
    kernel.GetProcessTimes.restype = wintypes.BOOL
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        return None
    created = FILETIME()
    exited = FILETIME()
    kernel_time = FILETIME()
    user_time = FILETIME()
    try:
        ok = kernel.GetProcessTimes(
            handle,
            ctypes.byref(created),
            ctypes.byref(exited),
            ctypes.byref(kernel_time),
            ctypes.byref(user_time),
        )
        if not ok:
            return None
        return (int(created.hi) << 32) | int(created.lo)
    finally:
        kernel.CloseHandle(handle)

def _linux_start(pid: int) -> int | None:
    try:
        text = Path("/proc/%s/stat" % pid).read_text(encoding="utf-8")
        rest = text.rsplit(")", 1)[1].split()
        return int(rest[19])
    except (OSError, IndexError, ValueError):
        return None

def _darwin_start(pid: int) -> int | None:
    """Wall-clock seconds from ps. A failed read is None so the run refuses."""
    import datetime

    try:
        env = os.environ.copy()
        env["LC_ALL"] = "C"
        out = subprocess.check_output(
            ["ps", "-p", str(pid), "-o", "lstart="],
            text=True,
            env=env,
            timeout=2,
        )
        stamp = datetime.datetime.strptime(out.strip(), "%a %b %d %H:%M:%S %Y")
        return int(stamp.replace(tzinfo=datetime.timezone.utc).timestamp())
    except (OSError, ValueError, subprocess.SubprocessError):
        return None

def process_table() -> dict[int, tuple[int, str]]:
    """pid -> (parent pid, exe). Real parents, launchers included. {} on failure."""
    if os.name == "nt":
        try:
            from agent_coord.lib.proc import _win_process_table

            return _win_process_table()
        except Exception:
            return {}
    if sys.platform.startswith("linux"):
        return _run_ipc._linux_table()
    return _run_ipc._ps_table()

def _linux_table() -> dict[int, tuple[int, str]]:
    table: dict[int, tuple[int, str]] = {}
    root = Path("/proc")
    if not root.is_dir():
        return table
    for entry in root.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            text = (entry / "stat").read_text(encoding="utf-8")
            rest = text.rsplit(")", 1)[1].split()
            table[int(entry.name)] = (int(rest[1]), "")
        except (OSError, IndexError, ValueError):
            continue
    return table

def _ps_table() -> dict[int, tuple[int, str]]:
    table: dict[int, tuple[int, str]] = {}
    try:
        out = subprocess.check_output(
            ["ps", "-ax", "-o", "pid=,ppid="],
            text=True,
            timeout=2,
        )
    except (OSError, subprocess.SubprocessError):
        return table
    for line in out.splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        try:
            table[int(parts[0])] = (int(parts[1]), "")
        except ValueError:
            continue
    return table

def is_descendant(
    caller: int,
    root: int,
    *,
    table: dict[int, tuple[int, str]],
    starts: dict[int, int | None],
    root_start: int,
    fetch: _StartFn | None = None,
) -> bool:
    """True when caller is root, or a real descendant, and neither pid was reused.

    caller start must be at or after root_start. root's live start must still
    equal the start recorded when the run opened. Launchers stay in the walk.
    """
    if int(caller) <= 0 or int(root) <= 0 or root_start is None:
        return False

    def start_of(pid: int) -> int | None:
        if pid in starts:
            return starts[pid]
        if fetch is None:
            return None
        value = fetch(pid)
        starts[pid] = value
        return value

    live_root = start_of(int(root))
    if live_root is None or int(live_root) != int(root_start):
        return False
    caller_start = start_of(int(caller))
    if caller_start is None or int(caller_start) < int(root_start):
        return False
    pid = int(caller)
    seen: set[int] = set()
    while pid > 0 and pid not in seen and len(seen) < 64:
        if pid == int(root):
            return True
        seen.add(pid)
        row = table.get(pid)
        if not row:
            return False
        parent = int(row[0])
        if parent <= 0 or parent == pid:
            return False
        pid = parent
    return False

def _read_pointer(home: Path, pid: int) -> dict[str, Any] | None:
    path = home / "tw-run" / str(int(pid)) / "pointer.json"
    try:
        row = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return None
    if not isinstance(row, dict):
        return None
    try:
        if int(row.get("pid") or 0) != int(pid):
            return None
        if row.get("start") is None:
            return None
    except (TypeError, ValueError):
        return None
    if row.get("kind") not in ("pipe", "unix"):
        return None
    if not str(row.get("address") or "") or not str(row.get("watch_id") or ""):
        return None
    if not str(row.get("desk") or ""):
        return None
    return row

def lookup_parent(
    pid: int | None = None,
    *,
    table: dict[int, tuple[int, str]] | None = None,
    starts: dict[int, int | None] | None = None,
    home: Path | None = None,
    fetch: _StartFn | None = None,
) -> dict[str, Any] | None:
    """Nearest live tw on this process's real parent chain. None when there is none.

    The optional watch environment variable is not read. A pointer counts only
    when that pid's live start still matches the start the run recorded.
    """
    root = home if home is not None else _run_ipc._home()
    chain = table if table is not None else _run_ipc.process_table()
    known = starts if starts is not None else {}
    if fetch is None and starts is None:
        fetch = _run_ipc.process_start
    current = int(os.getpid() if pid is None else pid)
    seen: set[int] = set()
    while current > 0 and current not in seen and len(seen) < 64:
        seen.add(current)
        row = _run_ipc._read_pointer(root, current)
        if row is not None:
            if current in known:
                live = known[current]
            elif fetch is not None:
                live = fetch(current)
                known[current] = live
            else:
                live = None
            try:
                recorded = int(row["start"])
            except (TypeError, ValueError):
                recorded = -1
            if live is not None and int(live) == recorded:
                return row
        parent_row = chain.get(current)
        if not parent_row:
            break
        parent = int(parent_row[0])
        if parent <= 0 or parent == current:
            break
        current = parent
    return None
