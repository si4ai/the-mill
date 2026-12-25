"""Process group/job teardown and signal forwarding."""

from __future__ import annotations

import os
import subprocess
import threading
from typing import Any

import agent_coord.client.tw.proc as _proc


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
                _proc._end_all(procs)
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
        _proc._end_all(procs)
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
