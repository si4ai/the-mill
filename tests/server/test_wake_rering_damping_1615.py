# -*- coding: utf-8 -*-
"""Card 1615: per-item re-ring damping for non-mail items (hints, receipts).

A hint or receipt row that stays waiting is rung again on every leave / unsent
ring and by trailing POSTs. Mail already backs off (card 949); these items did
not. The first ring of an item is immediate; repeats of the same unchanged item
back off 5, 15, 60 minutes, then once per 60 minutes. A different, new item is
never delayed by another item's backoff.
"""
from __future__ import annotations

import pytest

from agent_coord.server import push, wake
from tests.server.test_replay_unread_on_connect_949 import _posts, office  # noqa: F401  # pytest fixture and helper reused from the card 949 module


def _row(kind: str, ident: int, typ: str = "tw") -> dict:
    payload = {"kind": kind, "id": ident}
    if kind == "hint":
        payload.update(type=typ, hint="STALL")
    return {"id": 900 + ident, "kind": kind, "payload": payload}


def _waiting(office, row: dict | None) -> None:
    office["monkeypatch"].setattr(
        "agent_coord.server.records.push.waiting",
        (lambda cn, desk: dict(row)) if row is not None else (lambda cn, desk: None),
    )


def _end_run(office, secs: float) -> None:
    """The woken run ends (wake-done); then secs pass. Pending re-ring timers
    stay pending (see _fire_due), so a test decides when they fire."""
    office["clock"]["t"] += 1
    wake.lease_done(office["cn"], "away")
    wake._GATE.pop("away", None)
    office["clock"]["t"] += secs - 1
    office["timers"][:] = [(w - (secs - 1), cb, a) for w, cb, a in office["timers"]]


def _fire_due(office) -> int:
    """Fire every pending timer whose delay has passed."""
    fired = 0
    while True:
        due = [t for t in office["timers"] if t[0] <= 0]
        if not due:
            return fired
        for t in due:
            office["timers"].remove(t)
            t[1](*t[2])
            wake._GATE.pop("away", None)
            fired += 1


def _leave(office) -> str:
    return push.ring_waiting(office["cn"], "away", "leave")


KINDS = ["hint", "receipt"]


def test_first_ring_of_an_item_is_immediate(office):
    office["monkeypatch"].setattr(wake, "_waiting_work", lambda cn, desk, **k: True)
    _waiting(office, _row("hint", 11))
    assert _leave(office) == "sent"
    assert len(_posts(office)) == 1


kinds = pytest.mark.parametrize("kind", KINDS)


@kinds
def test_repeat_rings_within_cooldown_are_damped(office, kind):
    office["monkeypatch"].setattr(wake, "_waiting_work", lambda cn, desk, **k: True)
    _waiting(office, _row(kind, 12))
    assert _leave(office) == "sent"
    outs = []
    for _ in range(4):  # a leave every minute, all inside the 5 minute cooldown
        _end_run(office, 60)
        _fire_due(office)
        outs.append(_leave(office))
    assert outs == ["deferred"] * 4
    assert len(_posts(office)) == 1


@kinds
def test_rering_after_cooldown_expires(office, kind):
    office["monkeypatch"].setattr(wake, "_waiting_work", lambda cn, desk, **k: True)
    _waiting(office, _row(kind, 13))
    assert _leave(office) == "sent"
    _end_run(office, 299)
    assert _leave(office) == "deferred"
    assert len(_posts(office)) == 1
    _end_run(office, 2)  # 301 s after the first ring: the cooldown has passed
    assert _leave(office) == "sent"
    assert len(_posts(office)) == 2


def test_deferred_timer_rings_when_cooldown_ends(office):
    office["monkeypatch"].setattr(wake, "_waiting_work", lambda cn, desk, **k: True)
    _waiting(office, _row("hint", 14))
    assert _leave(office) == "sent"
    _end_run(office, 60)
    assert _leave(office) == "deferred"
    timers = list(office["timers"])
    assert len(timers) == 1 and timers[0][0] == pytest.approx(240)
    office["clock"]["t"] += 240
    office["timers"][:] = [(w - 240, cb, a) for w, cb, a in office["timers"]]
    assert _fire_due(office) == 1
    assert len(_posts(office)) == 2


def test_backoff_steps_then_hourly_cap(office):
    office["monkeypatch"].setattr(wake, "_waiting_work", lambda cn, desk, **k: True)
    _waiting(office, _row("hint", 15))
    assert _leave(office) == "sent"
    gaps = []
    last_posts = 1
    elapsed = 0.0
    since = 0.0
    for _ in range(60 * 4):  # one leave per minute for 4 hours
        _end_run(office, 60)
        _fire_due(office)
        since += 60
        elapsed += 60
        _leave(office)
        n = len(_posts(office))
        if n > last_posts:
            gaps.append(since)
            since = 0.0
            last_posts = n
    assert gaps[:4] == [300, 900, 3600, 3600], gaps


def test_new_item_rings_immediately_during_another_items_cooldown(office):
    office["monkeypatch"].setattr(wake, "_waiting_work", lambda cn, desk, **k: True)
    _waiting(office, _row("hint", 16))
    assert _leave(office) == "sent"
    _end_run(office, 30)
    assert _leave(office) == "deferred"
    _waiting(office, _row("hint", 17))
    assert _leave(office) == "sent"
    assert [b["id"] for b in _posts(office)] == [16, 17]


def test_new_letter_rings_immediately_during_an_item_cooldown(office):
    office["monkeypatch"].setattr(wake, "_waiting_work", lambda cn, desk, **k: True)
    _waiting(office, _row("receipt", 18))
    assert _leave(office) == "sent"
    _end_run(office, 30)
    assert _leave(office) == "deferred"
    assert wake.post_desk(
        office["cn"], "away", {"kind": "mail", "id": 300, "outcome": "missed"}, hint_id=300
    ) == "sent"
    assert _posts(office)[-1]["id"] == 300


def test_tw_stall_alert_is_not_damped(office):
    frame = {"kind": "stall", "watch_id": 5, "id": 5}
    outs = []
    for _ in range(4):
        outs.append(wake.post_desk(office["cn"], "away", dict(frame)))
        office["clock"]["t"] += 10
        wake._GATE.pop("away", None)
    assert outs == ["sent"] * 4


def test_env_overrides_item_backoff(office, monkeypatch):
    monkeypatch.setenv("AGENT_COORD_WAKE_ITEM_RERING_S", "10,20")
    assert wake.item_rering_delays() == (10.0, 20.0)
    monkeypatch.setenv("AGENT_COORD_WAKE_ITEM_RERING_S", "bad")
    assert wake.item_rering_delays() == wake.ITEM_RERING_DELAYS


def test_reset_clears_item_backoff(office):
    office["monkeypatch"].setattr(wake, "_waiting_work", lambda cn, desk, **k: True)
    _waiting(office, _row("hint", 19))
    assert _leave(office) == "sent"
    _end_run(office, 30)
    assert _leave(office) == "deferred"
    wake.gate_clear("away")
    assert _leave(office) == "sent"
