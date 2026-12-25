"""Card 1502: the one record a tw run returns when its command ends.

tw prints it as a single stderr line after the wrapped command ends, and sends the same object to the
office on the run's exit or crash hop. tw builds and cleans it; the office cleans it again before it
stores it. Card 1303's rule holds: the command word only, no argument, path or value, so there is no
argv, cwd or log path in it.

Line form (stable, machine-parseable): the prefix `tw-record ` and then one compact JSON object on the
same line, ASCII only. A reader takes lines that start with the prefix and parses the rest.

Fields (v 1): v, watch_id, command, start, end, duration_ms, exit_code, ended_by, cause, card, pr, bytes_in,
bytes_out, desk, session, parent_watch_id, version.
Card 1322: a record may also carry tokens (a self-reported non-negative count) or tokens_na (a short
reason token when the platform exposes no per-run figure). Neither means the run reported nothing.
Card 1631: a record from a tw that caps output also carries capped (true when the caller saw the
head/tail summary), shown_bytes (bytes the caller saw) and cap_bytes (the cap in force, 0 when off).
The link and the office keep these through the record, so the stored end hop shows whether a run
was capped. Older records have none of them.
command is the card 1303 command word (git push, pytest, rg). start and end are ISO UTC with
milliseconds and a Z, from tw's own clock; duration_ms is end minus start. ended_by is finished (exit 0,
not killed) or failed, the office's own rule. cause is stopped or killed, else null. session is the paired
session name the run rides (root for the connect's own shell), else null. version is the pack version.

tw never reads or merges the wrapped tool's own data.
"""
from __future__ import annotations

import json
import re
from typing import Any

PREFIX = "tw-record "
VERSION = 1
INT_MAX = 2**53 - 1
_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
_TOKEN_RE = re.compile(r"[a-z][a-z0-9_]{0,31}")
_ISO_RE = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z")
_VERSION_RE = re.compile(r"[A-Za-z0-9._+-]{1,32}")
# The card 1303 command word, the same pattern the office stores on a start.
_CMD_RE = re.compile(r"[a-z0-9][a-z0-9._+-]{0,31}( [a-z][a-z0-9-]{0,31})?")
OTHER = "other"


def iso_ms(ms: int) -> str:
    """Epoch milliseconds as ISO UTC with milliseconds and a Z."""
    import datetime

    when = datetime.datetime.fromtimestamp(ms / 1000.0, datetime.timezone.utc)
    return when.strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (int(ms) % 1000)


def _count(value: Any, *, positive: bool = False) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    if value < (1 if positive else 0) or value > INT_MAX:
        return None
    return value


def build(
    *,
    watch_id: str,
    command: str | None,
    start_ms: int,
    end_ms: int,
    exit_code: int,
    cause: str | None,
    card: int | None,
    pr: int | None,
    bytes_in: int | None,
    bytes_out: int | None,
    desk: str,
    session: str | None,
    parent_watch_id: str | None,
    version: str,
    capped: bool | None = None,
    shown_bytes: int | None = None,
    cap_bytes: int | None = None,
    tokens: int | None = None,
    tokens_na: str | None = None,
) -> dict[str, Any]:
    """The record for one ended run, from tw's own clock stamps (epoch ms) and the final exit code."""
    rec: dict[str, Any] = {
        "v": VERSION,
        "watch_id": watch_id,
        "command": command if isinstance(command, str) and _CMD_RE.fullmatch(command) else OTHER,
        "start": iso_ms(start_ms),
        "end": iso_ms(end_ms),
        "duration_ms": max(0, int(end_ms) - int(start_ms)),
        # Card 1579: exit_code, the name --history and the hop column use (Gardener, agent UX).
        "exit_code": int(exit_code),
        "ended_by": "finished" if exit_code == 0 and cause != "killed" else "failed",
        "cause": cause,
        "card": card,
        "pr": pr,
        "bytes_in": bytes_in,
        "bytes_out": bytes_out,
        "desk": desk,
        "session": session,
        "parent_watch_id": parent_watch_id if parent_watch_id and parent_watch_id != watch_id else None,
        "version": version,
    }
    # Card 1631: cap facts ride the record only when the caller gives them.
    if isinstance(capped, bool):
        rec["capped"] = capped
        rec["shown_bytes"] = _count(shown_bytes)
        rec["cap_bytes"] = _count(cap_bytes)
    # Card 1322: a self-reported token or usage count, or a short N/A reason when the
    # platform exposes none. Neither key when the desk reported nothing (missing, not zero).
    if _count(tokens) is not None:
        rec["tokens"] = _count(tokens)
    elif isinstance(tokens_na, str) and _TOKEN_RE.fullmatch(tokens_na):
        rec["tokens_na"] = tokens_na
    return rec


def line(rec: dict[str, Any]) -> str:
    """The single stderr line: the prefix and the compact ASCII JSON."""
    return PREFIX + json.dumps(rec, separators=(",", ":"), ensure_ascii=True)


def parse(text: str) -> dict[str, Any] | None:
    """The record on one line that starts with the prefix, or None."""
    if not isinstance(text, str) or not text.startswith(PREFIX):
        return None
    try:
        got = json.loads(text[len(PREFIX):])
    except ValueError:
        return None
    return got if isinstance(got, dict) else None


def clean(raw: Any) -> dict[str, Any] | None:
    """A record the office will store, or None when it is not one. Strict types; unknown keys are dropped."""
    if not isinstance(raw, dict) or raw.get("v") != VERSION:
        return None
    wid = raw.get("watch_id")
    if not isinstance(wid, str) or not _ID_RE.fullmatch(wid):
        return None
    command = raw.get("command")
    if not (isinstance(command, str) and (command == OTHER or _CMD_RE.fullmatch(command))):
        return None
    start, end = raw.get("start"), raw.get("end")
    if not (isinstance(start, str) and _ISO_RE.fullmatch(start) and isinstance(end, str) and _ISO_RE.fullmatch(end)):
        return None
    duration = _count(raw.get("duration_ms"))
    # A record from tw 0.8.21 to 0.8.23rc1 names it "exit"; it is kept, stored as exit_code.
    code = raw.get("exit_code", raw.get("exit"))
    if duration is None or isinstance(code, bool) or not isinstance(code, int) or abs(code) > INT_MAX:
        return None
    if raw.get("ended_by") not in ("finished", "failed"):
        return None
    cause = raw.get("cause")
    if cause is not None and not (isinstance(cause, str) and _TOKEN_RE.fullmatch(cause)):
        return None
    session = raw.get("session")
    if session is not None and not (isinstance(session, str) and _ID_RE.fullmatch(session)):
        return None
    parent = raw.get("parent_watch_id")
    if parent is not None and not (isinstance(parent, str) and _ID_RE.fullmatch(parent) and parent != wid):
        return None
    version = raw.get("version")
    if not (isinstance(version, str) and _VERSION_RE.fullmatch(version)):
        return None
    for key in ("card", "pr"):
        if raw.get(key) is not None and _count(raw.get(key), positive=True) is None:
            return None
    for key in ("bytes_in", "bytes_out"):
        if raw.get(key) is not None and _count(raw.get(key)) is None:
            return None
    out: dict[str, Any] = {
        "v": VERSION,
        "watch_id": wid,
        "command": command,
        "start": start,
        "end": end,
        "duration_ms": duration,
        "exit_code": code,
        "ended_by": raw["ended_by"],
        "cause": cause,
        "card": raw.get("card"),
        "pr": raw.get("pr"),
        "bytes_in": raw.get("bytes_in"),
        "bytes_out": raw.get("bytes_out"),
        "desk": str(raw.get("desk") or "")[:64],
        "session": session,
        "parent_watch_id": parent,
        "version": version,
    }
    # Card 1631: keep valid cap facts; a bad value drops only these three keys.
    if isinstance(raw.get("capped"), bool):
        shown = raw.get("shown_bytes")
        cap = raw.get("cap_bytes")
        if (shown is None or _count(shown) is not None) and (cap is None or _count(cap) is not None):
            out["capped"] = raw["capped"]
            out["shown_bytes"] = shown
            out["cap_bytes"] = cap
    # Card 1322: keep a valid self-report; a bad value drops only that key.
    if _count(raw.get("tokens")) is not None:
        out["tokens"] = _count(raw.get("tokens"))
    elif isinstance(raw.get("tokens_na"), str) and _TOKEN_RE.fullmatch(raw["tokens_na"]):
        out["tokens_na"] = raw["tokens_na"]
    return out
