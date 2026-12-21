# -*- coding: utf-8 -*-
"""Card 1613: cap what a tw run prints to the caller, and notice a repeated large or failing run.

The log file always keeps the complete output. The caller sees at most CAP_BYTES of command
output: the first HEAD_BYTES live, the rest held until the run ends. When the output is within
the cap, the held rest is printed at the end unchanged. When it is over, the held middle is
dropped and a marker line plus the last TAIL_BYTES follow.
"""
from __future__ import annotations

import hashlib
import sys
from typing import Any

CAP_BYTES = 16384
HEAD_BYTES = 8192
TAIL_BYTES = CAP_BYTES - HEAD_BYTES


def _mirror(stream: Any, chunk: bytes) -> None:
    if not chunk:
        return
    buf = getattr(stream, "buffer", None)
    try:
        if buf is not None:
            buf.write(chunk)
            buf.flush()
            return
        stream.write(chunk.decode("utf-8", "replace"))
        stream.flush()
    except OSError:
        pass


def _align_tail(data: bytes, at_line_start: bool) -> bytes:
    """Drop a partial first line from the tail when a newline follows within half of it."""
    if at_line_start:
        return data
    nl = data.find(b"\n")
    if 0 <= nl < len(data) // 2:
        return data[nl + 1 :]
    return data


class OutputCap:
    def __init__(self, *, full: bool = False) -> None:
        self.full = full
        self.total = 0
        self.newlines = 0
        self.last = b""
        self.digest = hashlib.sha256()
        self.shown = 0  # bytes of the output already printed to the caller
        self.held: list[tuple[str, bytes]] = []  # bytes HEAD_BYTES..CAP_BYTES, printed at the end if within the cap
        self.tail = bytearray()
        self.tail_streams: list[tuple[int, str]] = []  # (offset in tail, stream) where the stream changes
        self.done = False
        self.head_last = b""
        self.before_tail = b""

    def feed(self, key: str, chunk: bytes, mirror: Any) -> None:
        """Called under the pump lock for each chunk read from the command."""
        self.digest.update(key.encode("ascii") + b":" + chunk)
        self.newlines += chunk.count(b"\n")
        self.last = chunk[-1:]
        start = self.total
        self.total += len(chunk)
        if not self.tail_streams or self.tail_streams[-1][1] != key:
            self.tail_streams.append((len(self.tail), key))
        self.tail += chunk
        if len(self.tail) > TAIL_BYTES:
            drop = len(self.tail) - TAIL_BYTES
            self.before_tail = bytes(self.tail[drop - 1 : drop])
            del self.tail[:drop]
            kept = [(max(off - drop, 0), name) for off, name in self.tail_streams]
            merged: list[tuple[int, str]] = []
            for off, name in kept:
                if merged and merged[-1][1] == name:
                    continue
                merged.append((off, name))
            self.tail_streams = merged
        if self.full:
            _mirror(mirror, chunk)
            return
        if start < HEAD_BYTES:
            live = chunk[: HEAD_BYTES - start]
            _mirror(mirror, live)
            self.shown += len(live)
            self.head_last = live[-1:]
        if start < CAP_BYTES and self.total > HEAD_BYTES:
            lo = max(start, HEAD_BYTES) - start
            hi = min(self.total, CAP_BYTES) - start
            if hi > lo:
                self.held.append((key, chunk[lo:hi]))

    @property
    def capped(self) -> bool:
        return not self.full and self.total > CAP_BYTES

    def lines(self) -> int:
        if self.total == 0:
            return 0
        return self.newlines + (0 if self.last == b"\n" else 1)

    def finish(self, streams: dict[str, Any], log_path: str, err: Any = None) -> None:
        """Print what was held back. Runs once, after both pumps have ended."""
        if self.done:
            return
        self.done = True
        if self.full:
            return
        if not self.capped:
            for key, chunk in self.held:
                _mirror(streams[key], chunk)
            self.held = []
            return
        self.held = []
        err = err if err is not None else sys.stderr
        tail = bytes(self.tail)
        # A tail that begins right after a newline starts a line.
        at_line_start = self.before_tail == b"\n"
        cut = len(tail) - len(_align_tail(tail, at_line_start))
        omitted = self.total - self.shown - (len(tail) - cut)
        lead = "" if self.head_last == b"\n" else "\n"
        marker = lead + "tw: output capped: %d bytes, %d lines; %d bytes from the middle left out; full log: %s\n" % (
            self.total,
            self.lines(),
            omitted,
            log_path,
        )
        _mirror(err, marker.encode("utf-8", "replace"))
        pos = cut
        pieces = self.tail_streams or [(0, "stdout")]
        for index, (off, key) in enumerate(pieces):
            end = pieces[index + 1][0] if index + 1 < len(pieces) else len(tail)
            lo = max(off, pos)
            if end > lo:
                _mirror(streams.get(key, streams["stdout"]), tail[lo:end])



def repeat_notice(
    previous: list[tuple[str, dict[str, Any]]],
    watch_id: str,
    argv: list[str],
    exit_code: int,
    out_bytes: int,
    out_sha: str,
) -> str | None:
    """One line when an earlier finished run of this desk ran the same command and either both
    failed or both printed the same large output. previous is oldest first: (watch_id, row)."""
    same = [
        (wid, row)
        for wid, row in previous
        if wid != watch_id and isinstance(row, dict) and row.get("state") == "finished" and list(row.get("argv") or []) == list(argv)
    ]
    if not same:
        return None
    failed = [(wid, row) for wid, row in same if exit_code != 0 and row.get("exit_code") not in (0, None)]
    large = [
        (wid, row)
        for wid, row in same
        if out_bytes > CAP_BYTES and row.get("out_sha") == out_sha and int(row.get("out_bytes") or 0) == out_bytes
    ]
    if large:
        wid, _row = large[-1]
        return "tw: repeat: this same command printed the same %d bytes %d time(s) before on this desk (last %s)" % (
            out_bytes,
            len(large),
            wid,
        )
    if failed:
        wid, row = failed[-1]
        return "tw: repeat: this same command failed %d time(s) before on this desk (last %s, exit %s)" % (
            len(failed),
            wid,
            row.get("exit_code"),
        )
    return None
