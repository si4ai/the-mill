"""Glance packet section assembly and build entrypoint."""

from __future__ import annotations

import json
import secrets
import time
from datetime import datetime
from typing import Any
from agent_coord.const import (
    CONST_ADMIN,
    CONST_HOLD,
    CONST_DOING,
    CONST_MAIL,
    CONST_OFFICE,
    CONST_ROSTER,
    CONST_SCORE,
    CONST_TODO,
    CONST_WATCH_NAME,
)
from agent_coord.server.admin.guard import ADMIN_ROSTER_ID, OFFICE_ROSTER_ID

import agent_coord.server.glance as _glance


SECTIONS = ("alerts", "office", "platform", "logs", "book", "door")


_WATCH = ("mill_span", "mill_between", "mill_wall_event")


_KEPT_OFF = (
    "mill-wall.floor_n",
    "mill-wall.floor_ms",
    "mill-wall.floor_bytes",
    "mill-desk.idle_verbs",
)


_LOG_LINES = (
    ("mill-wall.api_n", "mill-api.log", "mill commands in the last hour"),
    ("mill-wall.api_ms", "mill-perf.log", "p95 milliseconds of those commands"),
    ("mill-wall.api_bytes", "mill-api.log", "request plus response bytes of those commands"),
    ("mill-wall.ws_push", "mill-backchannel.log", "hub pushes that landed"),
    ("mill-wall.ws_miss", "mill-backchannel.log", "hub fanout misses"),
    ("mill-wall.err_n", "mill-api.log and mill-wall-svc.log", "command 500s and service crashes"),
    ("mill-wall.edge_refused", "mill-backchannel.log", "rows a refused transition edge skipped"),
    ("mill-wall.ticks", "mill-perf.log", "tick lines in the last hour"),
    ("mill-desk.hint_drop", "mill-perf.log", "sit drops in the last hour"),
)


_UNSTORED = (
    "p50 and max of one call",
    "4xx versus 5xx",
    "largest paths by response bytes",
    "answering, empty, or failed per activity window",
    "op=score.history count",
    "session hint files",
    "mill-wall-svc-out.log",
)


_STATION_TODOS = (
    "Station cards still fail when the book is asked with a lan cut. "
    "The wall asks those cards on the project book."
)


_TRUST_CHART = {
    "high": (
        "Any seated desk may mint a roster or a label. "
        "A label is mill label NAME NAME --yes first, then label-add. "
        "A seated desk may assign a card that has no assignee."
    ),
    "limited": (
        "Minting a roster or a label, and assigning a card, stay with Admin."
    ),
    "assign": "Nobody overwrites an assignee. The assignee releases the card first.",
}


_TYPES = (CONST_MAIL, CONST_TODO, CONST_DOING, CONST_HOLD, CONST_SCORE)


def _key_status(revoked, expires, enabled, now: datetime) -> str:
    if revoked:
        return "revoked"
    if isinstance(expires, datetime) and expires < now:
        return "expired"
    if not enabled:
        return "pending"
    return "enabled"


def _drain(cn) -> dict[str, Any] | None:
    rows = _glance._q(
        cn,
        "SELECT LEFT(body, 240) FROM mail "
        "WHERE body LIKE 'MAINTENANCE_DRAIN%' "
        "ORDER BY id DESC LIMIT 1 /* glance:drain */",
    )
    if not rows or not rows[0] or not rows[0][0]:
        return None
    from agent_coord.protocol.presence.drain import drain_public_dict, parse_maintenance_drain

    parsed = parse_maintenance_drain(str(rows[0][0]))
    if not parsed:
        return None
    public = drain_public_dict(parsed)
    phase = str(public.get("phase") or "")
    eta = _glance._iso(public.get("eta_at"))
    if phase not in ("draining", "overdue") or not eta:
        return None
    return {"phase": phase, "eta_at": eta}


def _routes(raw: Any) -> list[dict[str, Any]]:
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8", "replace")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            return []
    if not isinstance(raw, dict):
        return []
    out = []
    for key, item in raw.items():
        route = str(key or "")
        if route == "/api/floor" or route.startswith("/api/floor/"):
            continue
        if not _glance._SAFE_ROUTE.fullmatch(route) or not isinstance(item, dict):
            continue
        n = _glance._num(item.get("n"))
        ms = _glance._num(item.get("ms"))
        if n is None:
            continue
        out.append({"route": route, "n": n, "ms": 0 if ms is None else ms})
    out.sort(key=lambda row: (-row["n"], row["route"]))
    return out[:64]


def build(cn, *, api_only: bool = False) -> dict[str, Any]:
    """Office-wide packet. Station and signed_in are filled per request."""
    from agent_coord.server.score_tick import BOOK_PERF, EVERY_S, WINDOW_S

    cfg = _glance.office_config(api_only=api_only)
    scores = _glance._office_scores(cn)
    ver = _glance.versions()

    system_rows = _glance._q(
        cn,
        "SELECT d.name, JSON_UNQUOTE(JSON_EXTRACT(s.meta, '$.n')) FROM score s "
        "JOIN name d ON d.id = s.desk_id "
        "JOIN member m ON m.desk_id = s.desk_id "
        f"WHERE s.kpi = 'system' AND m.name_id = {OFFICE_ROSTER_ID} "
        "/* glance:system-scores */",
    )
    commands = 0
    with_score: set[str] = set()
    if system_rows is not None:
        for name, value in system_rows:
            desk = _glance._name(name)
            if not desk:
                continue
            with_score.add(desk)
            n = _glance._num(value)
            if n is not None:
                commands += n
    join_rows = _glance._q(
        cn,
        "SELECT d.name FROM seat j "
        "JOIN name d ON d.id = j.desk_id /* glance:join-desks */",
    )
    here: list[str] = []
    if join_rows is not None:
        for (name,) in join_rows:
            desk = _glance._name(name)
            if desk and desk not in with_score and desk not in here:
                here.append(desk)
    here.sort()

    hour_rows = _glance._q(
        cn,
        "SELECT e.value FROM score s "
        "JOIN score_evidence e ON e.score_id = s.id "
        "WHERE s.kpi = 'wall' "
        "AND e.`timestamp` = STR_TO_DATE("
        "CONCAT('1970-01-01 ', LPAD(HOUR(NOW()), 2, '0'), ':00:00'), '%Y-%m-%d %H:%i:%s') "
        "AND e.taken = CURDATE() "
        "LIMIT 1 /* glance:wall-hour */",
    )
    routes = _glance._routes(hour_rows[0][0]) if hour_rows else []

    episodes = []
    for kpi in BOOK_PERF:
        cell = _glance._cell(scores, kpi)
        if not cell["stored"]:
            continue
        episodes.append({"kpi": kpi, "value": cell["value"], "target": cell["target"]})

    type_rows = _glance._q(
        cn,
        "SELECT type, COUNT(*) FROM activity GROUP BY type /* glance:activity-types */",
    )
    activity = {name: 0 for name in _glance._TYPES}
    book_open = type_rows is not None
    if type_rows is not None:
        for typ, n in type_rows:
            key = str(typ or "")
            if key in activity:
                activity[key] = _glance._num(n) or 0
    live = {
        "mail": _glance._count(cn, "SELECT COUNT(*) FROM mail /* glance:live-mail */"),
        "todo": _glance._count(cn, "SELECT COUNT(*) FROM todo /* glance:live-todo */"),
        "join": _glance._count(cn, "SELECT COUNT(*) FROM seat /* glance:live-join */"),
        "hold": _glance._count(cn, "SELECT COUNT(*) FROM hold /* glance:live-hold */"),
        "score": _glance._count(cn, "SELECT COUNT(*) FROM score /* glance:live-score */"),
    }
    name_rows = _glance._q(
        cn,
        "SELECT SUM(deleted IS NULL), SUM(deleted IS NOT NULL) FROM name /* glance:names */",
    )
    name_live = _glance._num(name_rows[0][0]) if name_rows and name_rows[0] else None
    name_retired = _glance._num(name_rows[0][1]) if name_rows and name_rows[0] else None
    types: dict[str, Any] = {}
    for name in _glance._TYPES:
        types[name] = {"activity": activity[name], "live": live.get(name)}
    types[CONST_WATCH_NAME] = {"live": name_live, "retired": name_retired}

    seed_rows = _glance._q(
        cn,
        f"SELECT type, IF(id = {OFFICE_ROSTER_ID}, '{CONST_OFFICE}', '{CONST_ADMIN}'), deleted IS NULL FROM name "
        f"WHERE id IN ({OFFICE_ROSTER_ID}, {ADMIN_ROSTER_ID}) /* glance:seeds */",
    )
    seeds = [
        {"type": CONST_ROSTER, "name": CONST_OFFICE, "present": False, "retired": False},
        {"type": CONST_ROSTER, "name": CONST_ADMIN, "present": False, "retired": False},
    ]
    found: dict[tuple[str, str], bool] = {}
    for row in seed_rows or []:
        found[(str(row[0] or ""), str(row[1] or ""))] = bool(row[2])
    for seed in seeds:
        alive = found.get((seed["type"], seed["name"]))
        if alive is None:
            continue
        seed["present"] = True
        seed["retired"] = not alive

    admin_rows = _glance._q(
        cn,
        "SELECT d.name FROM member m "
        "JOIN name d ON d.id = m.desk_id "
        "JOIN name r ON r.id = m.name_id "
        f"WHERE r.type = '{CONST_ROSTER}' AND r.name = '{CONST_ADMIN}' "
        "ORDER BY d.name /* glance:admin */",
    )
    admin = []
    for row in admin_rows or []:
        desk = _glance._name(row[0])
        if desk and desk not in admin:
            admin.append(desk)

    pack = _glance._pack_routines()
    live_rows = _glance._q(
        cn,
        "SELECT ROUTINE_NAME FROM information_schema.ROUTINES "
        "WHERE ROUTINE_SCHEMA = DATABASE() AND ROUTINE_NAME LIKE 'mill\\_%' "
        "/* glance:routines */",
    )
    if pack is None or live_rows is None:
        routines: dict[str, Any] = {
            "pack": None,
            "live": None,
            "missing": None,
            "extra": None,
            "watch": {name: None for name in _glance._WATCH},
        }
        missing_n = None
    else:
        live_names = {str(row[0]) for row in live_rows if row and row[0]}
        missing = sorted(pack - live_names)
        extra = sorted(name for name in (live_names - pack) if _glance._SAFE_NAME.fullmatch(name))
        routines = {
            "pack": len(pack),
            "live": len(live_names),
            "missing": missing[:50],
            "extra": extra[:50],
            "watch": {name: name in live_names for name in _glance._WATCH},
        }
        missing_n = len(missing)

    invite_rows = _glance._q(
        cn,
        "SELECT label, ttl_seconds, expires_at, revoked_at, enabled_at "
        "FROM mill_invite ORDER BY created_at DESC /* glance:invites */",
    )
    now = _glance._now()
    counts = {"pending": 0, "enabled": 0, "revoked": 0, "expired": 0}
    keys = []
    if invite_rows is not None:
        for label, ttl_s, expires, revoked, enabled in invite_rows:
            status = _glance._key_status(revoked, expires, enabled, now)
            counts[status] = counts.get(status, 0) + 1
            text = str(label or "").strip()[:64]
            keys.append(
                {
                    "label": text,
                    "status": status,
                    "ttl_seconds": _glance._num(ttl_s),
                    "expires_at": _glance._iso(expires),
                }
            )
    welcome_invites = _glance._count(cn, "SELECT COUNT(*) FROM mill_invite /* glance:welcome-invites */")
    welcome_joined = _glance._count(cn, "SELECT COUNT(*) FROM mill_invite_join /* glance:welcome-joined */")

    touched = _glance._cell(scores, "mill-office.activities")
    lines = []
    for kpi, source, caption in _glance._LOG_LINES:
        cell = _glance._cell(scores, kpi)
        lines.append(
            {
                "kpi": kpi,
                "value": cell["value"],
                "stored": cell["stored"],
                "target": cell["target"],
                "source": source,
                "caption": caption,
            }
        )

    packet = {
        "secrets": "redacted",
        "alerts": {
            "secrets": "redacted",
            "err_n": _glance._cell(scores, "mill-wall.err_n"),
            "ws_miss": _glance._cell(scores, "mill-wall.ws_miss"),
            "hint_drop": _glance._cell(scores, "mill-desk.hint_drop"),
            "edge_refused": _glance._cell(scores, "mill-wall.edge_refused"),
            "drain": _glance._drain(cn),
            "standing": [{"id": "station_todos", "line": _glance._STATION_TODOS}],
            "version": ver,
            "routines_missing": missing_n,
            "tw_offline": _glance._tw_offline(cn),
        },
        "office": {
            "secrets": "redacted",
            "door": cfg["door"],
            "trust": cfg["trust"],
            "https": True,
            "bind": cfg["bind"],
            "lan_only": cfg["lan_only"],
            "cert_present": cfg["cert_present"],
            "one_process": True,
            "api_only": cfg["api_only"],
            "serves_glass": cfg["serves_glass"],
            "static_cache": cfg["static_cache"],
            "api_cache": cfg["api_cache"],
            "mysql": {"host": cfg["mysql_host"], "database": cfg["mysql_database"]},
            "seeds": seeds,
            "station": "",
            "signed_in": False,
        },
        "platform": {
            "secrets": "redacted",
            "desks_with_score": len(with_score) if system_rows is not None else None,
            "verbs_today": commands if system_rows is not None else None,
            "desks_here_without": len(here) if join_rows is not None else None,
            "desks_here_without_names": here[:50],
            "ticks": _glance._cell(scores, "mill-wall.ticks"),
            "hint_drop": _glance._cell(scores, "mill-desk.hint_drop"),
            "routes": routes,
            "episodes": episodes,
            "kept_off": list(_glance._KEPT_OFF),
        },
        "logs": {
            "secrets": "redacted",
            "window_s": WINDOW_S,
            "every_s": EVERY_S,
            "lines": lines,
            "unstored": list(_glance._UNSTORED),
            "slowest_verb": _glance.slowest_command(),
        },
        "book": {
            "secrets": "redacted",
            "open": book_open,
            "types": types,
            "seats_here": live.get("join"),
            "promises_held": live.get("hold"),
            "retired_names": name_retired,
            "admin": admin,
            "routines": routines,
            "activity_touched_last_hour": {
                "value": touched["value"],
                "stored": touched["stored"],
            },
            "transition": _glance._transition_block(cn),
        },
        "door": {
            "secrets": "redacted",
            "default_ttl": cfg["default_ttl"],
            "keys_stored": invite_rows is not None,
            "counts": counts,
            "keys": keys[:100],
            "welcome": {
                "invites": welcome_invites,
                "joined": welcome_joined,
                "stored": welcome_invites is not None and welcome_joined is not None,
            },
            "allow": cfg["allow"],
            "allow_enforced": cfg["door"] == "ip",
            "directory": {
                "issuer_set": cfg["issuer_set"],
                "client_id_present": cfg["client_id_present"],
                "logout_url_present": cfg["logout_url_present"],
                "sign_out_link": cfg["sign_out_link"],
            },
            "trust": cfg["trust"],
            "trust_chart": dict(_glance._TRUST_CHART),
        },
    }
    return _glance.seal(packet)


def _tw_offline(cn) -> list[dict[str, Any]]:
    """card 1090: offline desks with live tw rows (offline time, count). A fact, not a gate."""
    from agent_coord.server.records import doing

    return doing.offline_tasks(_glance._q(cn, doing.OFFLINE_TASKS_SQL))


def _transition_block(cn) -> dict[str, Any]:
    """card 1098: read-only transition analysis for the Book tab (no Admin session)."""
    from agent_coord.server import transition_admin

    try:
        return transition_admin.glance_block(cn)
    except Exception:
        return {"mode": "", "pairs": [], "windows": {}}
