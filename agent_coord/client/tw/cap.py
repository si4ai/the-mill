# -*- coding: utf-8 -*-
"""Cards 1613 and 1631: cap what a tw run prints to the caller, and notice a repeated large or failing run.

The log file always keeps the complete output. When the total command output stays within the
configured cap (default 16384 bytes, tunable via MILL_TW_CAP_BYTES or --cap-bytes, 0 disables),
every byte is printed unchanged. When it exceeds the cap, the caller sees the first ~2 KB
(HEAD_BYTES), one marker line with total bytes/lines, omitted bytes/lines, and the full log
path, followed by the last ~4 KB (TAIL_BYTES).
"""
from __future__ import annotations

import hashlib
import os
import sys
from typing import Any, Mapping

ENV_CAP_BYTES = "MILL_TW_CAP_BYTES"
CAP_BYTES = 16384
HEAD_BYTES = 2048
TAIL_BYTES = 4096


def resolve_cap_bytes(
    cap_bytes: int | None = None,
    *,
    full: bool = False,
    env: Mapping[str, str] | None = None,
) -> tuple[int, str | None]:
    """Resolve effective output cap in bytes (0 disables capping).

    Precedence: --full -> explicit --cap-bytes -> MILL_TW_CAP_BYTES -> CAP_BYTES.
    Returns (effective_bytes, error_message).
    """
    if full:
        return 0, None
    if cap_bytes is not None:
        if isinstance(cap_bytes, bool) or not isinstance(cap_bytes, int) or cap_bytes < 0:
            return CAP_BYTES, "tw: --cap-bytes must be a non-negative integer"
        return cap_bytes, None
    source = os.environ if env is None else env
    raw = str(source.get(ENV_CAP_BYTES, "") or "").strip()
    if raw:
        if not raw.isdigit():
            return CAP_BYTES, "tw: %s must be a non-negative integer" % ENV_CAP_BYTES
        return int(raw), None
    return CAP_BYTES, None


def _head_tail_budget(cap_bytes: int) -> tuple[int, int]:
    """Return (head_bytes, tail_bytes) for a positive cap."""
    if cap_bytes >= HEAD_BYTES + TAIL_BYTES:
        return HEAD_BYTES, TAIL_BYTES
    head = cap_bytes // 3
    tail = cap_bytes - head
    return head, tail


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


def _line_count(data: bytes) -> int:
    if not data:
        return 0
    return data.count(b"\n") + (0 if data.endswith(b"\n") else 1)


class OutputCap:
    def __init__(self, *, full: bool = False, cap_bytes: int | None = None) -> None:
        effective = 0 if full else (CAP_BYTES if cap_bytes is None else max(0, int(cap_bytes)))
        self.cap_bytes = effective
        self.full = full or effective == 0
        self.head_bytes, self.tail_bytes = (0, 0) if self.full else _head_tail_budget(effective)
        self.total = 0
        self.newlines = 0
        self.last = b""
        self.digest = hashlib.sha256()
        self.shown = 0  # bytes of the head already printed live to the caller
        self.head_newlines = 0
        self.tail_shown = 0  # bytes of the tail printed in finish()
        self.held: list[tuple[str, bytes]] = []  # bytes head_bytes..cap_bytes, printed if within cap
        self.tail = bytearray()
        self.tail_streams: list[tuple[int, str]] = []  # (offset in tail, stream) where stream changes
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
        if not self.full and self.tail_bytes > 0:
            if not self.tail_streams or self.tail_streams[-1][1] != key:
                self.tail_streams.append((len(self.tail), key))
            self.tail += chunk
            if len(self.tail) > self.tail_bytes:
                drop = len(self.tail) - self.tail_bytes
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
            self.shown += len(chunk)
            return
        if start < self.head_bytes:
            live = chunk[: self.head_bytes - start]
            _mirror(mirror, live)
            self.shown += len(live)
            self.head_newlines += live.count(b"\n")
            self.head_last = live[-1:]
        if start < self.cap_bytes and self.total > self.head_bytes:
            lo = max(start, self.head_bytes) - start
            hi = min(self.total, self.cap_bytes) - start
            if hi > lo:
                self.held.append((key, chunk[lo:hi]))

    @property
    def capped(self) -> bool:
        return not self.full and self.total > self.cap_bytes

    @property
    def shown_bytes(self) -> int:
        if self.full or not self.capped:
            return self.total
        return self.shown + self.tail_shown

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
                self.shown += len(chunk)
            self.held = []
            return
        self.held = []
        err = err if err is not None else sys.stderr
        tail = bytes(self.tail)
        # A tail that begins right after a newline starts a line.
        at_line_start = self.before_tail == b"\n"
        aligned = _align_tail(tail, at_line_start)
        cut = len(tail) - len(aligned)
        self.tail_shown = len(aligned)
        omitted_bytes = max(0, self.total - self.shown - self.tail_shown)
        head_lines = self.head_newlines + (0 if (self.shown == 0 or self.head_last == b"\n") else 1)
        tail_lines = _line_count(aligned)
        omitted_lines = max(0, self.lines() - head_lines - tail_lines)
        lead = "" if (self.shown == 0 or self.head_last == b"\n") else "\n"
        marker = (
            lead
            + "tw: output capped: %d bytes, %d lines; %d bytes (%d lines) from the middle left out; full log: %s\n"
            % (
                self.total,
                self.lines(),
                omitted_bytes,
                omitted_lines,
                log_path,
            )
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
    *,
    cap_bytes: int = CAP_BYTES,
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
    threshold = cap_bytes if cap_bytes > 0 else CAP_BYTES
    large = [
        (wid, row)
        for wid, row in same
        if out_bytes > threshold and row.get("out_sha") == out_sha and int(row.get("out_bytes") or 0) == out_bytes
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
