"""Card 1450: the per-desk report, how each desk works its cards. Read at request time, no writes, no new schema.

One row per desk over a window (1d, 7d or 30d): the cards it claimed, passed, still holds and had passed
back, the minutes from claim to pass, whether passes met the card's ETA, its tw run ends and failed-run
kinds, the holds it keeps and the letters it sent. With cards=1 each desk also lists its cards.

Every number is a count over rows the office already writes: todo moves in `transition` (claim, assign,
take_over, pass_ship, pass_back), the card row (`todo`), tw runs in `transition` (tw_start and the end
row; the run's card is meta.card on the start), `hold` and `mail`. Fixture rosters (meta.fx, and the
fx-, cold-test and t-<8 hex> roster names) are left out, the same rule as the card score. The contract
is docs/protocol/desk-report.md.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import Any

from agent_coord.server.records.doing_errors import FAILED_KINDS, _int, _rows, kind_of

WINDOWS = {"1d": 1, "7d": 7, "30d": 30}
DEFAULT_WINDOW = "7d"
DESKS_CAP = 200
CARD_LIMIT = 50
CARD_LIMIT_MAX = 200
KINDS_MAX = 5
KIND_ORDER = (*FAILED_KINDS, "left_open")
_NOT_FX = "JSON_EXTRACT(t.meta, '$.fx') IS NULL"
_FX_ROSTER = r"REGEXP_LIKE(rn.name, '^(fx-|cold-test\\b|t-[0-9a-f]{8}$)', 'i')"
_END_KEY = {"tw_finished": "finished", "tw_failed": "failed", "tw_stale": "stale", "clear": "cleared",
            None: "still_running"}


def _iso(at: Any) -> str | None:
    return at.strftime("%Y-%m-%dT%H:%M:%SZ") if isinstance(at, datetime) else None


def _minutes(a: Any, b: Any) -> float | None:
    if not isinstance(a, datetime) or not isinstance(b, datetime):
        return None
    return round(max(0.0, (b - a).total_seconds()) / 60.0, 1)


def _spread(values: list[float]) -> dict[str, Any]:
    """n, median and p90 (nearest rank) of the minutes; null when there are none."""
    vals = sorted(values)
    if not vals:
        return {"n": 0, "median": None, "p90": None}
    mid = len(vals) // 2
    median = vals[mid] if len(vals) % 2 else round((vals[mid - 1] + vals[mid]) / 2, 1)
    return {"n": len(vals), "median": median, "p90": vals[max(0, math.ceil(0.9 * len(vals)) - 1)]}


def _in(col: str, ids: list[int] | None) -> tuple[str, tuple]:
    """An AND clause keeping COL to the desk ids, or nothing when every desk is read."""
    if ids is None:
        return "", ()
    if not ids:
        return " AND 1 = 0", ()
    return f" AND {col} IN ({', '.join(['%s'] * len(ids))})", tuple(ids)


def window_days(window: str) -> int:
    key = str(window or DEFAULT_WINDOW).strip().lower()
    if key not in WINDOWS:
        raise ValueError("window= is 1d|7d|30d (default 7d)")
    return WINDOWS[key]


def desk_ids(cn, names: list[str]) -> dict[str, int]:
    """Requested desk name to its id; a name that is not a desk is absent."""
    if not names:
        return {}
    marks = ", ".join(["%s"] * len(names))
    rows = _rows(cn, "SELECT id, name FROM name WHERE type = 'desk' AND id > 0 AND name IN (" + marks + ")", tuple(names))
    by_fold = {str(r["name"]).casefold(): int(r["id"]) for r in rows}
    return {n: by_fold[n.casefold()] for n in names if n.casefold() in by_fold}


def _clocks(cn) -> tuple[datetime, datetime]:
    row = _rows(cn, "SELECT UTC_TIMESTAMP(6) AS utc, NOW(6) AS book", ())[0]
    return row["utc"], row["book"]


def _claimed(cn, since: datetime, ids: list[int] | None) -> dict[int, int]:
    """Claims in the window per desk: claim and take_over by the desk, assign for the assigned desk (meta.to)."""
    sql = (
        "SELECT who, COUNT(*) AS n FROM ("
        " SELECT IF(t.reason = 'assign', CAST(JSON_UNQUOTE(JSON_EXTRACT(t.meta, '$.to')) AS UNSIGNED), t.desk_id) AS who"
        " FROM transition t WHERE t.activity_type = 'todo' AND t.to_state = 'claimed'"
        " AND t.reason IN ('claim', 'assign', 'take_over') AND t.at >= %s AND " + _NOT_FX + ") x"
        " WHERE who > 0"
    )
    more, args = _in("who", ids)
    return {int(r["who"]): int(r["n"]) for r in _rows(cn, sql + more + " GROUP BY who", (since, *args))}


def _passes(cn, since: datetime, ids: list[int] | None) -> list[dict]:
    """Each pass_ship in the window with the start of the claim it ends (the card's newest move to claimed before it)
    and the card's status now."""
    more, args = _in("t.desk_id", ids)
    sql = (
        "SELECT t.id AS move, t.activity_id AS card, t.desk_id, t.at AS passed_at,"
        " (SELECT c.at FROM transition c WHERE c.activity_type = 'todo' AND c.activity_id = t.activity_id"
        "   AND c.to_state = 'claimed' AND c.id < t.id ORDER BY c.id DESC LIMIT 1) AS claimed_at,"
        " d.status, rn.name AS roster, JSON_UNQUOTE(JSON_EXTRACT(d.meta, '$.slug')) AS need,"
        " JSON_UNQUOTE(JSON_EXTRACT(d.meta, '$.eta_at')) AS eta_at"
        " FROM transition t JOIN todo d ON d.id = t.activity_id LEFT JOIN name rn ON rn.id = d.roster_id"
        " WHERE t.activity_type = 'todo' AND t.reason = 'pass_ship' AND t.at >= %s AND " + _NOT_FX + more
        + " ORDER BY t.id"
    )
    return _rows(cn, sql, (since, *args))


def _backs(cn, since: datetime, ids: list[int] | None) -> list[dict]:
    """Each pass --back in the window, with the desk that shipped the card last (0 when no ship is on record)."""
    sql = (
        "SELECT t.activity_id AS card, IFNULL((SELECT s.desk_id FROM transition s WHERE s.activity_type = 'todo'"
        "   AND s.activity_id = t.activity_id AND s.reason = 'pass_ship' AND s.id < t.id ORDER BY s.id DESC LIMIT 1), 0)"
        " AS who FROM transition t WHERE t.activity_type = 'todo' AND t.reason = 'pass_back' AND t.at >= %s AND "
        + _NOT_FX
    )
    return [r for r in _rows(cn, sql, (since,)) if ids is None or int(r["who"]) in ids]


def _holding(cn, ids: list[int] | None) -> list[dict]:
    """The cards claimed now, with the desk that holds each."""
    more, args = _in("d.assigned_id", ids)
    sql = (
        "SELECT d.id AS card, d.assigned_id AS desk_id, rn.name AS roster,"
        " JSON_UNQUOTE(JSON_EXTRACT(d.meta, '$.slug')) AS need, JSON_UNQUOTE(JSON_EXTRACT(d.meta, '$.eta_at')) AS eta_at,"
        " (SELECT c.at FROM transition c WHERE c.activity_type = 'todo' AND c.activity_id = d.id"
        "   AND c.to_state = 'claimed' ORDER BY c.id DESC LIMIT 1) AS claimed_at"
        " FROM todo d LEFT JOIN name rn ON rn.id = d.roster_id"
        " WHERE d.status = 'claimed' AND d.assigned_id IS NOT NULL AND NOT " + _FX_ROSTER
        + " AND NOT EXISTS (SELECT 1 FROM activity a WHERE a.type = 'todo' AND a.id = d.id AND a.deleted IS NOT NULL)"
        + more + " ORDER BY d.id"
    )
    return _rows(cn, sql, tuple(args))


_RUN_FROM = (
    " FROM transition s LEFT JOIN transition e ON e.activity_type = 'doing' AND e.activity_id = s.activity_id"
    " AND e.reason IN ('tw_finished', 'tw_failed', 'tw_stale', 'clear')"
    " WHERE s.activity_type = 'doing' AND s.to_state = 'active' AND s.reason = 'tw_start' AND s.at >= %s"
    " AND JSON_EXTRACT(s.meta, '$.fx') IS NULL"
)


def _runs(cn, since: datetime, ids: list[int] | None) -> list[dict]:
    """tw runs started in the window, counted per desk, end reason, exit code and cause."""
    more, args = _in("s.desk_id", ids)
    sql = (
        "SELECT s.desk_id, e.reason AS end_reason, JSON_EXTRACT(e.meta, '$.exit_code') AS ec,"
        " JSON_UNQUOTE(JSON_EXTRACT(e.meta, '$.cause')) AS cause, COUNT(*) AS n" + _RUN_FROM + more
        + " GROUP BY s.desk_id, e.reason, ec, cause"
    )
    return _rows(cn, sql, (since, *args))


def _card_runs(cn, since: datetime, ids: list[int] | None) -> list[dict]:
    """tw runs that named a card (tw --card, meta.card on the start), per desk and card."""
    more, args = _in("s.desk_id", ids)
    sql = (
        "SELECT s.desk_id, CAST(JSON_EXTRACT(s.meta, '$.card') AS UNSIGNED) AS card, e.reason AS end_reason,"
        " COUNT(*) AS n, IFNULL(SUM(TIMESTAMPDIFF(SECOND, s.at, e.at)), 0) AS seconds,"
        " IFNULL(SUM(CAST(JSON_EXTRACT(e.meta, '$.bytes_in') AS UNSIGNED)), 0) AS bytes_in,"
        " IFNULL(SUM(CAST(JSON_EXTRACT(e.meta, '$.bytes_out') AS UNSIGNED)), 0) AS bytes_out" + _RUN_FROM
        + " AND JSON_EXTRACT(s.meta, '$.card') IS NOT NULL" + more + " GROUP BY s.desk_id, card, e.reason"
    )
    return _rows(cn, sql, (since, *args))


def _holds(cn, ids: list[int] | None) -> dict[int, int]:
    more, args = _in("desk_id", ids)
    sql = "SELECT desk_id, COUNT(*) AS n FROM hold WHERE desk_id IS NOT NULL" + more + " GROUP BY desk_id"
    return {int(r["desk_id"]): int(r["n"]) for r in _rows(cn, sql, tuple(args))}


def _letters(cn, since_book: datetime, ids: list[int] | None) -> dict[int, int]:
    more, args = _in("m.desk_id", ids)
    sql = (
        "SELECT m.desk_id, COUNT(*) AS n FROM mail m JOIN name rn ON rn.id = m.roster_id"
        " WHERE m.created >= %s AND NOT " + _FX_ROSTER + more + " GROUP BY m.desk_id"
    )
    return {int(r["desk_id"]): int(r["n"]) for r in _rows(cn, sql, (since_book, *args))}


def _eta_text(raw: Any) -> str | None:
    text = str(raw or "").strip()
    return None if not text or text == "None" else text.replace("T", " ")[:19]


def _eta_result(eta_at: Any, passed_at: Any) -> str:
    """hit when the pass came at or before the card's eta_at, missed when after, unset with no ETA."""
    text = _eta_text(eta_at)
    if text is None:
        return "unset"
    try:
        due = datetime.fromisoformat(text)
    except ValueError:
        return "unset"
    return "hit" if passed_at <= due else "missed"


def _eta_iso(raw: Any) -> str | None:
    text = _eta_text(raw)
    return None if text is None else text.replace(" ", "T") + "Z"


def _runs_block() -> dict[str, int]:
    return {"started": 0, "finished": 0, "failed": 0, "stale": 0, "cleared": 0, "still_running": 0}


def _empty_desk() -> dict[str, Any]:
    return {
        "desk": "",
        "cards": {
            "claimed": 0, "passed": 0, "still_claimed": 0, "passed_back": 0,
            "claim_to_pass_minutes": {"n": 0, "median": None, "p90": None},
            "eta": {"hit": 0, "missed": 0, "unset": 0, "hit_rate": None},
        },
        "tw_runs": {**_runs_block(), "failed_kinds": []},
        "holds_now": 0,
        "letters_sent": 0,
    }


def _card_row(card: int, roster: Any, need: Any, status: str) -> dict[str, Any]:
    return {
        "card": card, "roster": str(roster or ""), "need": str(need or ""), "status": status,
        "claimed_at": None, "passed_at": None, "claim_to_pass_minutes": None, "eta_at": None,
        "eta_result": "open", "passed_back": 0,
        "tw_runs": {**_runs_block(), "run_minutes": 0.0, "bytes_in": 0, "bytes_out": 0},
    }


def read(cn, *, window: str = DEFAULT_WINDOW, desks: list[str] | None = None, cards: bool = False,
         card_limit: int = CARD_LIMIT) -> dict[str, Any]:
    """The report. desks is the requested desk names (None = every desk with activity). A bad window, a bad
    card_limit or a name that is not a desk raises ValueError. Counts are rows in the window; a desk's
    cards_total says when card_rows was cut."""
    days = window_days(window)
    key = str(window or DEFAULT_WINDOW).strip().lower()
    if not 1 <= int(card_limit) <= CARD_LIMIT_MAX:
        raise ValueError(f"card_limit= is 1 to {CARD_LIMIT_MAX} (default {CARD_LIMIT})")
    utc, book = _clocks(cn)
    since, since_book = utc - timedelta(days=days), book - timedelta(days=days)
    ids: list[int] | None = None
    if desks is not None:
        found = desk_ids(cn, desks)
        missing = [d for d in desks if d not in found]
        if missing:
            raise ValueError(f"no desk {missing[0][:64]}")
        ids = sorted(set(found.values()))

    rows: dict[int, dict[str, Any]] = {}
    card_rows: dict[int, dict[int, dict[str, Any]]] = {}

    def desk(i: int) -> dict[str, Any]:
        return rows.setdefault(i, _empty_desk())

    for i, n in _claimed(cn, since, ids).items():
        desk(i)["cards"]["claimed"] = n

    leads: dict[int, list[float]] = {}
    for r in _passes(cn, since, ids):
        i, card = int(r["desk_id"]), int(r["card"])
        c = desk(i)["cards"]
        c["passed"] += 1
        lead = _minutes(r["claimed_at"], r["passed_at"])
        if lead is not None:
            leads.setdefault(i, []).append(lead)
        result = _eta_result(r["eta_at"], r["passed_at"])
        c["eta"][result] += 1
        row = _card_row(card, r["roster"], r["need"], str(r["status"]))
        row.update(claimed_at=_iso(r["claimed_at"]), passed_at=_iso(r["passed_at"]), claim_to_pass_minutes=lead,
                   eta_at=_eta_iso(r["eta_at"]), eta_result=result)
        card_rows.setdefault(i, {})[card] = row  # rows come in move order: a card's newest pass wins

    for r in _holding(cn, ids):
        i, card = int(r["desk_id"]), int(r["card"])
        desk(i)["cards"]["still_claimed"] += 1
        mine = card_rows.setdefault(i, {})
        if card not in mine:
            row = _card_row(card, r["roster"], r["need"], "claimed")
            row.update(claimed_at=_iso(r["claimed_at"]), eta_at=_eta_iso(r["eta_at"]))
            mine[card] = row

    for r in _backs(cn, since, ids):
        i = int(r["who"])
        if i <= 0:
            continue
        desk(i)["cards"]["passed_back"] += 1
        row = card_rows.get(i, {}).get(int(r["card"]))
        if row is not None:
            row["passed_back"] += 1

    kinds: dict[int, dict[str, int]] = {}
    for r in _runs(cn, since, ids):
        i, n = int(r["desk_id"]), int(r["n"])
        t = desk(i)["tw_runs"]
        t["started"] += n
        t[_END_KEY.get(r["end_reason"], "still_running")] += n
        kind = kind_of(r["end_reason"], r["ec"], r["cause"])
        if kind is not None:
            kinds.setdefault(i, {})[kind] = kinds.get(i, {}).get(kind, 0) + n

    for r in _card_runs(cn, since, ids):
        row = card_rows.get(int(r["desk_id"]), {}).get(int(r["card"]))
        if row is None:
            continue
        t, n = row["tw_runs"], int(r["n"])
        t["started"] += n
        t[_END_KEY.get(r["end_reason"], "still_running")] += n
        t["run_minutes"] = round(t["run_minutes"] + int(r["seconds"] or 0) / 60.0, 1)
        t["bytes_in"] += int(_int(r["bytes_in"]) or 0)
        t["bytes_out"] += int(_int(r["bytes_out"]) or 0)

    for i, n in _holds(cn, ids).items():
        desk(i)["holds_now"] = n
    for i, n in _letters(cn, since_book, ids).items():
        desk(i)["letters_sent"] = n
    for i in ids or []:
        desk(i)

    for i, d in rows.items():
        c = d["cards"]
        c["claim_to_pass_minutes"] = _spread(leads.get(i, []))
        judged = c["eta"]["hit"] + c["eta"]["missed"]
        c["eta"]["hit_rate"] = round(c["eta"]["hit"] / judged, 2) if judged else None
        worst = sorted(kinds.get(i, {}).items(), key=lambda kv: (-kv[1], KIND_ORDER.index(kv[0])))
        d["tw_runs"]["failed_kinds"] = [{"kind": k, "runs": n} for k, n in worst[:KINDS_MAX]]

    names: dict[int, str] = {}
    if rows:
        marks = ", ".join(["%s"] * len(rows))
        for r in _rows(cn, "SELECT id, name FROM name WHERE id IN (" + marks + ")", tuple(sorted(rows))):
            names[int(r["id"])] = str(r["name"])
    out = []
    for i, d in rows.items():
        if i not in names:
            continue
        d["desk"] = names[i]
        if cards:
            mine = sorted(card_rows.get(i, {}).values(),
                          key=lambda c: (c["passed_at"] or c["claimed_at"] or "", c["card"]), reverse=True)
            d["cards_total"] = len(mine)
            d["card_rows"] = mine[: int(card_limit)]
        out.append(d)
    out.sort(key=lambda d: (-d["cards"]["passed"], -d["tw_runs"]["started"], d["desk"].casefold()))
    return {
        "window": key,
        "since": _iso(since),
        "until": _iso(utc),
        "n": len(out),
        "truncated": len(out) > DESKS_CAP,
        "desks": out[:DESKS_CAP],
    }
