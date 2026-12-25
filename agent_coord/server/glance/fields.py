"""Scalar sanitizers, timestamp formatting, and table cell helpers."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

import agent_coord.server.glance as _glance


_SAFE_NAME = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


_SAFE_ROUTE = re.compile(r"^/api/[A-Za-z0-9_./-]{1,60}$")


_SAFE_STATION = re.compile(r"^[0-9A-Fa-f:.%]{1,45}$")


_SAFE_ALLOW = re.compile(r"^[0-9A-Fa-f:.]+(?:/\d{1,3})?$")


_TARGET = re.compile(r"^\d{0,6}$")


def _num(raw: Any) -> int | None:
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        return int(float(text))
    except (TypeError, ValueError):
        return None


def _target(raw: Any) -> str:
    text = str(raw or "").strip()
    return text if _glance._TARGET.fullmatch(text) else ""


def _iso(raw: Any) -> str | None:
    if raw is None:
        return None
    if hasattr(raw, "isoformat"):
        try:
            return raw.isoformat(sep=" ", timespec="seconds")[:32]
        except TypeError:
            return raw.isoformat()[:32]
    text = str(raw).strip()
    return text[:32] if text else None


def _name(raw: Any) -> str:
    text = str(raw or "").strip()
    return text if _glance._SAFE_NAME.fullmatch(text) else ""


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _q(cn, sql: str) -> list[tuple] | None:
    cur = cn.cursor()
    try:
        cur.execute(sql)
        return list(cur.fetchall() or [])
    except Exception:
        return None
    finally:
        try:
            cur.close()
        except Exception:
            pass


def _cell(scores: dict[str, tuple], kpi: str) -> dict[str, Any]:
    row = scores.get(kpi)
    if not row:
        return {"value": None, "stored": False, "target": ""}
    value = _glance._num(row[0])
    target = _glance._target(row[1] if len(row) > 1 else "")
    if value is None:
        return {"value": None, "stored": False, "target": target}
    return {"value": value, "stored": True, "target": target}


def _count(cn, sql: str) -> int | None:
    rows = _glance._q(cn, sql)
    if not rows or not rows[0]:
        return None
    return _glance._num(rows[0][0])
