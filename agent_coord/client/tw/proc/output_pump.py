"""Child stdout/stderr pumping, log buffering, and stdin feeding."""

from __future__ import annotations

import time
from typing import Any

import agent_coord.client.tw.proc as _proc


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
    if chunk == b"\n" or len(line) >= _proc._LOG_LINE_MAX:
        _proc._release_log_line(sink, held, key)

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
                _proc._release_log_line(sink, held, key)
            return
        with lock:
            counters[key] = counters.get(key, 0) + len(chunk)
            counters[key + "_last"] = chunk
            _proc._hold_log_line(sink, held, key, chunk)
            if cap is not None:
                cap.feed(key, chunk, mirror)
            elif mirror is not None:
                try:
                    _proc._mirror(mirror, chunk)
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

def _feed_piped_stdin(stream: Any) -> bool:
    """Card 1323: copy stdin to the child only when it is not a terminal.

    A terminal stays the child's own stdin, so an interactive child (an editor,
    a password prompt, git add -p) still sees a tty, and the feeder thread does
    not block on a terminal that never sends EOF. Piped or redirected stdin is
    still copied and counted byte for byte (card 1289). A stream with no
    fileno, or one whose fileno fails, is treated as piped, as before.
    """
    if stream is None:
        return False
    try:
        return not stream.isatty()
    except (AttributeError, OSError, ValueError):
        return True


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
