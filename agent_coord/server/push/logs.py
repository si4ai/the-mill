"""Redacted push, broadcast, API, and performance log helpers."""

from __future__ import annotations

import logging
from typing import Any
from agent_coord.server import perf
from agent_coord.server.redact import redact_secrets

import agent_coord.server.push as _push


_log = logging.getLogger("mill.push")


# All mill-home logs rotate through log_rotate (#797). Perf lines keep ms stamps (F171).
_PERF_LOG = "mill-perf.log"


def dest_log(filename: str, msg: str) -> None:
    line = redact_secrets(msg).rstrip()
    try:
        _push._log.info(line)
    except Exception:
        pass
    try:
        from datetime import datetime, timezone

        from agent_coord.config import mill_home, settings
        from agent_coord.server import log_rotate as lr

        s = settings()
        lr.set_limits(
            max_bytes=int(s.get("log_max_bytes") or lr.MAX_BYTES),
            retain_days=int(s.get("log_retain_days") or lr.RETAIN_DAYS),
        )
        path = mill_home() / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        now = datetime.now(timezone.utc)
        if filename == _push._PERF_LOG:
            # Milliseconds, so the lines of one command sort and join (F171).
            text = now.isoformat(timespec="milliseconds")[:23] + "Z " + line + "\n"
        else:
            text = now.strftime("%Y-%m-%dT%H:%M:%SZ ") + line + "\n"
        with lr._lock:
            lr.rotate_if_needed(path)
            with path.open("a", encoding="utf-8") as f:
                f.write(text)
    except Exception:
        pass


def _bc_log(msg: str) -> None:
    _push.dest_log("mill-backchannel.log", msg)


def api_log(msg: str) -> None:
    _push.dest_log("mill-api.log", msg)


def perf_write(op: str, ms: float, kv: dict[str, Any], rid: str | None = None) -> None:
    """One mill-perf.log line: op, ms, the command's rid when there is one, then kv."""
    try:
        parts = [f"op={op}", f"ms={ms:.2f}"]
        if rid:
            parts.append(f"rid={rid}")
        for k, v in kv.items():
            if v is None:
                continue
            parts.append(f"{k}={v}")
        _push.dest_log(_push._PERF_LOG, " ".join(parts))
    except Exception:
        pass


def perf_log(op: str, ms: float, **kv: Any) -> None:
    """A perf line, unless perf is off (F171). Inside a /ws command it carries its rid."""
    if not perf.ON:
        return
    try:
        _push.perf_write(op, ms, kv, perf.note(op, ms, kv))
    except Exception:
        pass
