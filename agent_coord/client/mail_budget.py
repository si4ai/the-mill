"""pointer-first mail payload guidance and size hints (card 1660).

encourages compact pointer-first mill letters (commit sha, pr url, artifact or
log file path) instead of pasting raw logs, stack traces, or full diffs into
the mail body.

precision/recall tradeoff:
- soft budget hints (stderr) are recall-biased for oversized or log/diff-like
  payloads and never block delivery; callers with a legitimate long note can
  pass --allow-long or set MILL_MAIL_WARN_CHARS=0.
- the protocol hard cap (MAIL_BODY_MAX = 4096 chars) remains strict and now
  returns an actionable pointer-first error message with the actual char count.
"""
from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass
from typing import Mapping, TextIO

from agent_coord.protocol.mail import MAIL_BODY_MAX

ENV_WARN_CHARS = "MILL_MAIL_WARN_CHARS"
DEFAULT_WARN_CHARS = 1500
LOG_MIN_LINES = 12

_DIFF_MARKERS = (
    re.compile(r"^diff --git ", re.MULTILINE),
    re.compile(r"^@@ -\d+(?:,\d+)? \+\d+(?:,\d+)? @@", re.MULTILINE),
    re.compile(r"^\+\+\+ b/", re.MULTILINE),
)
_TRACEBACK_MARKER = re.compile(r"^Traceback \(most recent call last\):", re.MULTILINE)
_PYTEST_MARKERS = (
    re.compile(r"^={5,}\s+(?:FAILURES|ERRORS|short test summary info)\s+={5,}", re.MULTILINE),
    re.compile(r"^(?:FAILED|ERROR)\s+\S+::\S+", re.MULTILINE),
)
_LOG_LINE = re.compile(
    r"^(?:\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}|\[?(?:INFO|WARN|WARNING|ERROR|DEBUG|TRACE)\]?[: ])"
)

@dataclass(frozen=True)
class MailBudgetNotice:
    """soft pointer-first warning for a mail body."""

    reason: str
    chars: int
    lines: int
    threshold: int
    hint: str


def warn_chars(env: Mapping[str, str] | None = None) -> int:
    """soft compact-mail threshold in chars; 0 disables soft hints."""
    src = os.environ if env is None else env
    raw = src.get(ENV_WARN_CHARS)
    if raw is None or not str(raw).strip():
        return DEFAULT_WARN_CHARS
    try:
        val = int(str(raw).strip())
    except ValueError:
        return DEFAULT_WARN_CHARS
    if val < 0:
        return DEFAULT_WARN_CHARS
    return val


def looks_like_log_or_diff(text: str) -> str | None:
    """return a short kind tag when text looks like a pasted diff, traceback, or log."""
    lines = text.splitlines()
    if len(lines) < LOG_MIN_LINES:
        return None
    if sum(1 for pat in _DIFF_MARKERS if pat.search(text)) >= 2:
        return "diff"
    if _TRACEBACK_MARKER.search(text):
        return "traceback"
    if any(pat.search(text) for pat in _PYTEST_MARKERS):
        return "test_log"
    log_hits = sum(1 for ln in lines if _LOG_LINE.match(ln.strip()))
    if log_hits >= LOG_MIN_LINES:
        return "raw_log"
    return None


def assess_mail_body(
    text: str,
    *,
    env: Mapping[str, str] | None = None,
) -> MailBudgetNotice | None:
    """return a soft pointer-first notice when a letter is oversized or log-like."""
    limit = warn_chars(env)
    if limit == 0:
        return None
    body = str(text or "")
    chars = len(body)
    lines = len(body.splitlines())
    kind = looks_like_log_or_diff(body)
    if chars > limit:
        extra = f" and looks like a pasted {kind}" if kind else ""
        hint = (
            f"hint: mail body is {chars} chars (soft budget {limit}){extra}; "
            "prefer a compact pointer-first summary (commit sha, pr url, or log/file path) "
            "instead of raw logs or diffs (--allow-long silences this hint)"
        )
        return MailBudgetNotice(
            reason="size",
            chars=chars,
            lines=lines,
            threshold=limit,
            hint=hint,
        )
    if kind:
        hint = (
            f"hint: mail body ({chars} chars, {lines} lines) looks like a pasted {kind}; "
            "prefer a compact pointer-first summary (commit sha, pr url, or log/file path) "
            "instead of raw logs or diffs (--allow-long silences this hint)"
        )
        return MailBudgetNotice(
            reason="log_or_diff",
            chars=chars,
            lines=lines,
            threshold=limit,
            hint=hint,
        )
    return None


def oversize_error_message(actual_chars: int, limit: int = MAIL_BODY_MAX, *, what: str = "body") -> str:
    """actionable error when a body exceeds the hard protocol cap."""
    return (
        f"{what} must be 1..{int(limit)} chars (got {int(actual_chars)}); "
        "send a compact pointer-first summary (commit sha, pr url, or file/log path) "
        "instead of pasting raw logs or diffs"
    )


def emit_budget_hint(notice: MailBudgetNotice | None, stream: TextIO | None = None) -> bool:
    """write a one-line ascii hint to stderr when notice is present."""
    if notice is None:
        return False
    out = sys.stderr if stream is None else stream
    out.write(notice.hint + "\n")
    return True
