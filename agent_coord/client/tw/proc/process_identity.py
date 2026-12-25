"""OS process liveness, image name, cmdline inspection, and termination."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import agent_coord.client.tw.proc as _proc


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
        return _proc._windows_image(pid)
    if sys.platform == "darwin":
        return _proc._darwin_image(pid)
    return _proc._linux_image(pid)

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
        return _proc._windows_cmdline(pid)
    return _proc._posix_cmdline(pid)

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
    if pid <= 0 or not _proc._alive(pid):
        return False
    image = _proc._image_name(pid).lower()
    if image in {"tw", "tw.exe"}:
        return True
    if not _proc._python_image(image):
        return False
    return _proc._cmdline_is_tw(_proc._cmdline(pid))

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
