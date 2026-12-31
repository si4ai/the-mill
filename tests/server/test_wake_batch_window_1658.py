"""card 1658: coalesce non-urgent mail letters into a configurable batch wake window."""
from __future__ import annotations

import threading

from agent_coord.server import push, wake


def _setup_fake_post(monkeypatch, desk: str):
    """stub network, dns, db, and wake target so post_desk runs deterministically."""
    sent: list[dict] = []
    timers: list[tuple[float, object, tuple, threading.Event]] = []

    class FakeTimer:
        def __init__(self, delay, fn, args):
            self.delay = delay
            self.fn = fn
            self.args = args
            self.cancelled = False

        def cancel(self):
            self.cancelled = True

    def fake_schedule_batch(delay, fn, *args):
        t = FakeTimer(delay, fn, args)
        timers.append(t)
        return t

    monkeypatch.setattr(wake, "_schedule_batch", fake_schedule_batch)
    monkeypatch.setattr(wake, "_schedule", lambda delay, fn, *args: None)
    monkeypatch.setattr(push, "desk_sitting", lambda _d: False)
    monkeypatch.setattr(wake, "mail_picked_up", lambda _cn, _d, _mid, locked=False: False)
    monkeypatch.setattr(wake, "_waiting_work", lambda _cn, _d, locked=False: True)
    monkeypatch.setattr(wake, "_adopt_from_book", lambda _cn, _d: None)
    monkeypatch.setattr(wake, "_record_ring", lambda _cn, _d, _lease, _wid: None)
    monkeypatch.setattr(wake, "check_url", lambda url: (url, "hooks.example.com"))
    monkeypatch.setattr(wake, "public_host", lambda _host: True)
    monkeypatch.setattr(wake, "_book", lambda: type("Cn", (), {"close": lambda self: None})())
    monkeypatch.setattr(
        "agent_coord.server.records.join.wake_target",
        lambda _cn, d: ("https://hooks.example.com/wake", "k-secret") if d == desk else None,
    )
    monkeypatch.setattr(
        "agent_coord.server.records.join.wake_state",
        lambda _cn, _d: {"wake_on": "all"},
    )
    monkeypatch.setattr(
        "agent_coord.server.records.push.pending",
        lambda _cn, _d: len(sent) + 1,
    )
    monkeypatch.setattr(
        "agent_coord.server.records.push.peek_pending",
        lambda _cn, _d, limit=20: [],
        raising=False,
    )

    def fake_post(url, body, **kw):
        sent.append({"url": url, "body": dict(body)})
        return 200, None

    monkeypatch.setattr(wake, "_post_status", fake_post)
    return sent, timers


def test_non_urgent_letters_coalesce_into_single_batched_wake(monkeypatch) -> None:
    desk = "d1658-batch"
    wake.gate_clear(desk)
    monkeypatch.setenv("MILL_WAKE_COALESCE_SEC", "120")
    sent, timers = _setup_fake_post(monkeypatch, desk)

    # three non-urgent mail letters arrive within the batch window.
    for mid in (101, 102, 103):
        res = wake.post_desk(
            None,
            desk,
            {"kind": "mail", "id": mid, "body": f"update {mid}"},
            hint_id=mid,
            reason=wake.ADDRESSED,
        )
        assert res == "coalesced"

    assert sent == []
    assert len(timers) == 1
    assert timers[0].delay == 120.0
    assert timers[0].cancelled is False

    # batch timer fires once: sends one trailing batch wake covering all 3 letters.
    flushed = timers[0].fn(*timers[0].args)
    assert flushed == "sent"
    assert len(sent) == 1
    assert sent[0]["body"]["wake"]["pending_count"] == 3
    wake.gate_clear(desk)


def test_urgent_wake_bypasses_batch_and_cancels_pending_timer(monkeypatch) -> None:
    desk = "d1658-urgent"
    wake.gate_clear(desk)
    monkeypatch.setenv("MILL_WAKE_COALESCE_SEC", "180")
    sent, timers = _setup_fake_post(monkeypatch, desk)

    # first a non-urgent letter opens the batch window.
    assert (
        wake.post_desk(
            None,
            desk,
            {"kind": "mail", "id": 201, "body": "fyi status note"},
            hint_id=201,
            reason=wake.ADDRESSED,
        )
        == "coalesced"
    )
    assert len(timers) == 1
    assert timers[0].cancelled is False

    # then an urgent letter arrives: bypasses batch, cancels timer, wakes immediately.
    assert (
        wake.post_desk(
            None,
            desk,
            {"kind": "mail", "id": 202, "body": "[urgent] production alert"},
            hint_id=202,
            reason=wake.ADDRESSED,
        )
        == "sent"
    )
    assert len(sent) == 1
    assert timers[0].cancelled is True
    # stale timer firing afterwards is a no-op.
    assert timers[0].fn(*timers[0].args) == "none"
    assert len(sent) == 1
    wake.gate_clear(desk)


def test_receipt_and_priority_flags_bypass_batch_window(monkeypatch) -> None:
    assert wake.is_urgent_wake({"kind": "mail", "id": 1, "body": "normal note"}) is False
    assert wake.is_urgent_wake({"kind": "mail", "id": 2, "receipt": 1, "body": "normal"}) is True
    assert wake.is_urgent_wake({"kind": "mail", "id": 3, "urgent": True, "body": "normal"}) is True
    assert wake.is_urgent_wake({"kind": "mail", "id": 4, "priority": "high", "body": "normal"}) is True
    assert wake.is_urgent_wake({"kind": "mail", "id": 5, "body": "URGENT: fix now"}) is True
    assert wake.is_urgent_wake({"kind": "tw", "watch_id": "w1"}) is True
    assert wake.is_urgent_wake({"kind": "mail", "id": 6}, trailing="batch") is True


def test_window_zero_fires_immediately(monkeypatch) -> None:
    desk = "d1658-zero"
    wake.gate_clear(desk)
    monkeypatch.setenv("MILL_WAKE_COALESCE_SEC", "0")
    sent, timers = _setup_fake_post(monkeypatch, desk)

    res = wake.post_desk(
        None,
        desk,
        {"kind": "mail", "id": 301, "body": "regular update"},
        hint_id=301,
        reason=wake.ADDRESSED,
    )
    assert res == "sent"
    assert len(sent) == 1
    assert timers == []
    wake.gate_clear(desk)


def test_gate_clear_and_lease_synced_cancel_batch_timer(monkeypatch) -> None:
    desk = "d1658-cancel"
    wake.gate_clear(desk)
    monkeypatch.setenv("MILL_WAKE_COALESCE_SEC", "60")
    sent, timers = _setup_fake_post(monkeypatch, desk)

    assert (
        wake.post_desk(
            None,
            desk,
            {"kind": "mail", "id": 401, "body": "normal note"},
            hint_id=401,
            reason=wake.ADDRESSED,
        )
        == "coalesced"
    )
    assert len(timers) == 1
    assert timers[0].cancelled is False

    # desk connects and syncs: pending batch timer is cancelled cleanly.
    wake.lease_synced(desk, frames=[{"kind": "mail", "id": 401}])
    assert timers[0].cancelled is True
    assert timers[0].fn(*timers[0].args) == "none"
    assert sent == []

    # open another batch and verify cancel_all_batches cancels it on shutdown.
    assert (
        wake.post_desk(
            None,
            desk,
            {"kind": "mail", "id": 402, "body": "another note"},
            hint_id=402,
            reason=wake.ADDRESSED,
        )
        == "coalesced"
    )
    assert len(timers) == 2
    assert wake.cancel_all_batches() == 1
    assert timers[1].cancelled is True
    wake.gate_clear(desk)


def test_coalesce_s_env_parsing(monkeypatch) -> None:
    monkeypatch.delenv("MILL_WAKE_COALESCE_SEC", raising=False)
    monkeypatch.delenv("AGENT_COORD_WAKE_COALESCE_S", raising=False)
    assert wake.coalesce_s() == 0.0

    monkeypatch.setenv("MILL_WAKE_COALESCE_SEC", "45")
    assert wake.coalesce_s() == 45.0

    monkeypatch.setenv("MILL_WAKE_COALESCE_SEC", "-10")
    assert wake.coalesce_s() == 0.0

    monkeypatch.setenv("MILL_WAKE_COALESCE_SEC", "not-a-number")
    assert wake.coalesce_s() == 0.0
