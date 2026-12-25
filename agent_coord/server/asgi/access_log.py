"""ASGI request latency samples and access-log writer."""

from __future__ import annotations

import logging
import os
from pathlib import Path

import agent_coord.server.asgi as _asgi


_log = logging.getLogger("mill.wall")

_samples: list[float] = []

_SAMPLE_CAP = 200

_n = 0

_ms_max = 0.0

def latency_snapshot() -> dict[str, float | int]:
    """Cheap mill-wall timing for unit/benchmark. Not a Wall API."""
    xs = sorted(_samples)
    n = len(xs)
    if not n:
        return {"n": _n, "p50_ms": 0.0, "p95_ms": 0.0, "max_ms": _ms_max}
    p50 = xs[n // 2]
    p95 = xs[min(n - 1, int(n * 0.95))]
    return {"n": _n, "p50_ms": p50, "p95_ms": p95, "max_ms": _ms_max}

def _note_ms(ms: float) -> None:
    global _n, _ms_max
    _n += 1
    _ms_max = max(_ms_max, ms)
    _samples.append(ms)
    if len(_samples) > _SAMPLE_CAP:
        del _samples[0 : len(_samples) - _SAMPLE_CAP]
    if _n % 50 == 0:
        snap = latency_snapshot()
        _log.info(
            "mill-wall latency n=%s p50=%.1fms p95=%.1fms max=%.1fms",
            snap["n"],
            snap["p50_ms"],
            snap["p95_ms"],
            snap["max_ms"],
        )

def _access_log_path() -> Path:
    home = Path(os.environ.get("AGENT_COORD_MILL_HOME") or "").expanduser()
    if not str(home):
        home = Path.home() / ".mill"
    logs = home / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    return logs / "mill-wall-access.log"

def _line(method: str, path: str, status: int, ms: float, nbytes: int, req_b: int = 0) -> str:
    return f"{method} {path} {status} req_b={req_b} resp_b={nbytes} {ms:.1f}ms"

def record_access(
    log_path: Path,
    method: str,
    path: str,
    status: int,
    ms: float,
    nbytes: int,
    req_b: int = 0,
) -> str:
    """Redact door secrets, then store one mill-wall access line."""
    from agent_coord.server.redact import redact_secrets

    line = redact_secrets(_asgi._line(method, path, status, ms, nbytes, req_b=req_b))
    _log.info(line)
    try:
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass
    return line
