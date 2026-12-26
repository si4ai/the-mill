"""Card 1008: timestamps in desk replies carry an explicit zone.

Most stamps are on the book clock (the MySQL session time zone), and they
leave as naive text, so a reader had to guess the zone. A desk reply gets the
book clock's UTC offset on each naive stamp, written as +HH:MM or -HH:MM.
The offset is the one in force at that stamp, so a stamp from the other side
of a daylight-saving change reads right. A stamp that already ends in Z or an
offset is left as it is.

Only values under a timestamp key are changed. A letter or card body that
holds a date is not a timestamp key, so it stays as written.

Precision and recall: the key list is the filter. A timestamp under a key
not listed here stays naive (a miss), and a listed key whose value is not a
date is left alone because the value must match a date and time exactly.
A miss is preferred to changing text that is not a stamp.

The edited line ("edited by DESK at STAMP") on an edited card or letter
carries its stamp inside text, so the stamp at its end gets the offset too.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any

_NAIVE = re.compile(r"^\d{4}-\d\d-\d\d[ T]\d\d:\d\d(?::\d\d(?:\.\d{1,6})?)?$")
_EDITED = re.compile(
    r"^(edited by .+ at )(\d{4}-\d\d-\d\d[ T]\d\d:\d\d(?::\d\d(?:\.\d{1,6})?)?)$"
)

_STAMP_KEYS = frozenset({
    "at",
    "created",
    "updated",
    "deleted",
    "since",
    "heartbeat",
    "body_updated",
    "old_updated",
    "expires",
    "start",
    "end",
})


def _is_stamp_key(key: Any) -> bool:
    if not isinstance(key, str):
        return False
    return key in _STAMP_KEYS or key.endswith("_at") or key.endswith("_stamp")


def _offset_for(text: str) -> str:
    raw = text.replace("T", " ", 1)
    try:
        when = datetime.fromisoformat(raw)
    except ValueError:
        return ""
    local = when.astimezone()
    off = local.utcoffset()
    if off is None:
        return ""
    total = int(off.total_seconds())
    sign = "+" if total >= 0 else "-"
    total = abs(total)
    return "%s%02d:%02d" % (sign, total // 3600, (total % 3600) // 60)


def with_zone(obj: Any, key: Any = None) -> Any:
    """A copy of obj with the book-clock offset added to each naive stamp."""
    if isinstance(obj, dict):
        return {k: with_zone(v, k) for k, v in obj.items()}
    if isinstance(obj, list):
        return [with_zone(v, key) for v in obj]
    if isinstance(obj, datetime) and _is_stamp_key(key):
        text = str(obj)
        zone = _offset_for(text)
        return text + zone if zone else text
    if isinstance(obj, str) and _is_stamp_key(key) and _NAIVE.match(obj):
        zone = _offset_for(obj)
        return obj + zone if zone else obj
    if isinstance(obj, str) and key == "edited":
        m = _EDITED.match(obj)
        if m:
            zone = _offset_for(m.group(2))
            return obj + zone if zone else obj
    return obj
