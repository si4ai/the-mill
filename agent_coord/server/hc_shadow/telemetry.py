"""bounded JSONL shadow log.

one row per (item, classifier). rows carry ids, a sha256 of the scored text,
scores, predicted labels, gray flags and the live decision for comparison.
they never carry the item text.

bounded: before each append the shared mill log rotation
(agent_coord.server.log_rotate, 10 MiB by default, dated copies kept for the
retention window) rotates the live file. a write error is counted and dropped.
"""
from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path
from typing import Any

_LOCK = threading.Lock()
_WRITE_ERRORS = 0


def text_hash(text: str) -> str:
    return hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()


def write_errors() -> int:
    with _LOCK:
        return _WRITE_ERRORS


def append_rows(path: Path, rows: list[dict[str, Any]]) -> bool:
    """append rows as JSON lines; return False (never raise) on failure."""
    global _WRITE_ERRORS
    if not rows:
        return True
    try:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            from agent_coord.server import log_rotate

            log_rotate.rotate_if_needed(path)
        except Exception:
            pass
        lines = "".join(json.dumps(r, sort_keys=True, ensure_ascii=True, default=str) + "\n" for r in rows)
        with _LOCK:
            with path.open("a", encoding="utf-8") as fh:
                fh.write(lines)
        return True
    except Exception:
        with _LOCK:
            _WRITE_ERRORS += 1
        return False
