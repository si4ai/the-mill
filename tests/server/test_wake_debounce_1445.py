"""Card 1445: post-lease debounce coalesces bursts; auto_done keeps lease live while sitting."""
from __future__ import annotations

from agent_coord.server import push, wake


def test_post_lease_debounce_coalesces_burst_into_one_trailing_wake(monkeypatch) -> None:
    desk = "d1445"
    wake.gate_clear(desk)
    monkeypatch.setenv("AGENT_COORD_WAKE_DEBOUNCE_S", "5")

    clock = {"t": 1000.0}
    monkeypatch.setattr("time.monotonic", lambda: clock["t"])

    timers: list[tuple[float, object, tuple]] = []
    monkeypatch.setattr(wake, "_schedule", lambda delay, fn, *args: timers.append((delay, fn, args)))
    monkeypatch.setattr(push, "desk_sitting", lambda _d: False)

    sent: list[tuple[str, dict, str]] = []
    monkeypatch.setattr(wake, "_book", lambda: object())

    def fake_send_trailing(_cn, d, t, tag):
        sent.append((d, dict(t), tag))
        return "sent"

    monkeypatch.setattr(wake, "_send_trailing", fake_send_trailing)
    monkeypatch.setattr("agent_coord.server.wasted_wake.finish_lease", lambda _d: None)

    # Start a lease, hold one item under it, then end the lease.
    with wake._GATE_LOCK:
        wake._GATE[desk] = clock["t"]
        wake._EPOCH[desk] = "lease-1"
        wake._TRAIL[desk] = {
            "at": clock["t"],
            "reason": wake.ADDRESSED,
            "keys": {"mail::1"},
            "frame": {"kind": "mail", "id": 1},
            "hint_id": 1,
            "room": None,
        }

    res = wake.lease_done(None, desk)
    assert res == "debounced"
    assert sent == []
    assert len(timers) == 1

    # Two more letters arrive during the 5s debounce window: both coalesce into the same burst.
    clock["t"] = 1002.0
    assert wake._debounce_hold(desk, {"kind": "mail", "id": 2}, 2, wake.ADDRESSED, None) is True
    clock["t"] = 1003.5
    assert wake._debounce_hold(desk, {"kind": "mail", "id": 3}, 3, wake.ADDRESSED, None) is True
    assert len(timers) == 1  # still one timer

    # Timer fires at window end: one trailing wake with all 3 keys.
    clock["t"] = 1005.1
    _delay, fn, args = timers[0]
    assert fn(*args) == "sent"
    assert len(sent) == 1
    assert sent[0][1]["keys"] == {"mail::1", "mail::2", "mail::3"}
    wake.gate_clear(desk)


def test_auto_done_keeps_lease_live_while_desk_sits_connect(monkeypatch) -> None:
    desk = "d1445sit"
    wake.gate_clear(desk)
    with wake._GATE_LOCK:
        wake._GATE[desk] = 1000.0
        wake._EPOCH[desk] = "lease-sit-1"
        wake._LEASE_MAIL[desk] = set()

    monkeypatch.setattr(push, "desk_sitting", lambda d: d == desk)
    # Must not end the lease while the desk still sits a live connect.
    assert wake.auto_done(object(), desk, command="mark") == ""
    with wake._GATE_LOCK:
        assert desk in wake._GATE
        assert wake._EPOCH.get(desk) == "lease-sit-1"
    wake.gate_clear(desk)
