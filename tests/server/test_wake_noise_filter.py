# -*- coding: utf-8 -*-
"""precision-biased wake-noise filter unit and integration tests."""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from agent_coord.server import wake
from agent_coord.server.wake import noise_filter as nf


class _Resp:
    status = 200

    def read(self, n: int = 256) -> bytes:
        return b'{"ok":true}'

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@pytest.fixture(autouse=True)
def _clean_filter(monkeypatch, tmp_path):
    nf.reset_noise_filter()
    for var in (
        "AGENT_COORD_WAKE_FILTER_ENABLED",
        "AGENT_COORD_WAKE_FILTER_PRESET",
        "AGENT_COORD_WAKE_FILTER_DEDUP_S",
        "AGENT_COORD_WAKE_FILTER_EVENTS",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("AGENT_COORD_CONFIG", str(tmp_path / "config.toml"))
    yield
    nf.reset_noise_filter()


def _arm_desk(monkeypatch, desk: str = "builder") -> list[dict[str, Any]]:
    posts: list[dict[str, Any]] = []
    monkeypatch.setattr(
        "agent_coord.server.records.join.wake_target",
        lambda cn, d: ("https://hooks.example.com/wake", "k") if d == desk else None,
    )
    monkeypatch.setattr(
        "agent_coord.server.records.join.wake_state",
        lambda cn, d: {"wake_on": "all"},
    )
    monkeypatch.setattr(wake, "mail_picked_up", lambda cn, d, mid, locked=False: False)
    monkeypatch.setattr(wake, "_waiting_work", lambda cn, d, locked=False: True)
    monkeypatch.setattr(wake, "check_url", lambda u: (u, "hooks.example.com"))
    monkeypatch.setattr(wake, "public_host", lambda h: True)
    monkeypatch.setattr(wake, "desk_roster", lambda cn, d: "the-mill")
    monkeypatch.setattr(wake, "_record_ring", lambda *a, **k: None)
    monkeypatch.setattr("agent_coord.server.records.push.pending", lambda cn, d: 1)
    monkeypatch.setattr("agent_coord.server.records.push.pending_addressed", lambda cn, d: True)

    def _fake_open(req, timeout):
        posts.append({"url": req.full_url, "data": req.data})
        return _Resp()

    monkeypatch.setattr(wake, "_open", _fake_open)
    wake.gate_clear(desk)
    return posts


def test_default_preset_is_precision() -> None:
    cfg = nf.load_noise_filter_config()
    assert cfg.enabled is True
    assert cfg.preset == "precision"
    assert cfg.dedup_window_s == 60.0


def test_toml_and_env_precedence(monkeypatch, tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(
        '[wake_noise_filter]\n'
        'enabled = true\n'
        'preset = "balanced"\n'
        'dedup_window_s = 15.0\n'
        '\n'
        '[wake_noise_filter.events]\n'
        'hold_release = "suppress"\n'
        'fyi_mail = "allow"\n',
        encoding="utf-8",
    )
    c1 = nf.load_noise_filter_config(cfg_path)
    assert c1.preset == "balanced"
    assert c1.dedup_window_s == 15.0
    assert c1.event_overrides == {"hold_release": "suppress", "fyi_mail": "allow"}

    monkeypatch.setenv("AGENT_COORD_WAKE_FILTER_PRESET", "recall")
    monkeypatch.setenv("AGENT_COORD_WAKE_FILTER_DEDUP_S", "42")
    monkeypatch.setenv("AGENT_COORD_WAKE_FILTER_EVENTS", "fyi_mail=suppress,room_chatter=suppress")
    c2 = nf.load_noise_filter_config(cfg_path)
    assert c2.preset == "recall"
    assert c2.dedup_window_s == 42.0
    assert c2.event_overrides["hold_release"] == "suppress"
    assert c2.event_overrides["fyi_mail"] == "suppress"
    assert c2.event_overrides["room_chatter"] == "suppress"


def test_invalid_preset_and_action_raise(monkeypatch) -> None:
    monkeypatch.setenv("AGENT_COORD_WAKE_FILTER_PRESET", "noisy")
    with pytest.raises(ValueError):
        nf.load_noise_filter_config()

    monkeypatch.setenv("AGENT_COORD_WAKE_FILTER_PRESET", "precision")
    monkeypatch.setenv("AGENT_COORD_WAKE_FILTER_EVENTS", "fyi_mail=maybe")
    with pytest.raises(ValueError):
        nf.load_noise_filter_config()


def test_precision_suppresses_non_actionable_categories() -> None:
    cases = [
        ({"kind": "mail", "id": 1, "src": "builder"}, "addressed", "self_event"),
        ({"kind": "mail", "id": 2, "opened": True}, "addressed", "rering_handled"),
        ({"kind": "hint", "type": "version", "id": 3}, "addressed", "version_notice"),
        ({"kind": "mail", "id": 4, "type": "fyi"}, "addressed", "fyi_mail"),
        ({"kind": "mail", "id": 5, "body": "[FYI] status note"}, "addressed", "fyi_mail"),
        ({"kind": "hint", "type": "hold", "id": 6}, "room", "hold_release"),
    ]
    for frame, reason, expected in cases:
        d = nf.evaluate_wake_noise("builder", frame, reason=reason, now=100.0)
        assert d.allow is False, (frame, d)
        assert d.reason == expected

    snap = nf.suppressed_snapshot("builder")
    assert snap["suppressed"] == len(cases)
    assert snap["by_reason"]["fyi_mail"] == 2
    assert snap["by_reason"]["self_event"] == 1


def test_recall_preset_allows_version_fyi_and_handled_but_blocks_self(monkeypatch) -> None:
    monkeypatch.setenv("AGENT_COORD_WAKE_FILTER_PRESET", "recall")
    assert nf.evaluate_wake_noise("builder", {"kind": "hint", "type": "version", "id": 1}, now=10.0).allow is True
    assert nf.evaluate_wake_noise("builder", {"kind": "mail", "type": "fyi", "id": 2}, now=10.0).allow is True
    assert nf.evaluate_wake_noise("builder", {"kind": "mail", "opened": True, "id": 3}, now=10.0).allow is True
    d_self = nf.evaluate_wake_noise("builder", {"kind": "mail", "src": "builder", "id": 4}, now=10.0)
    assert d_self.allow is False and d_self.reason == "self_event"


def test_duplicate_unchanged_window_and_payload_change() -> None:
    frame = {"kind": "mail", "id": 77, "body": "please review"}
    assert nf.evaluate_wake_noise("builder", frame, now=100.0).allow is True
    d2 = nf.evaluate_wake_noise("builder", frame, now=120.0)
    assert d2.allow is False and d2.reason == "duplicate_unchanged"
    # Changed payload is allowed immediately
    assert nf.evaluate_wake_noise("builder", {"kind": "mail", "id": 77, "body": "urgent update"}, now=125.0).allow is True
    # After 60s window expires, same payload is allowed again
    assert nf.evaluate_wake_noise("builder", {"kind": "mail", "id": 77, "body": "urgent update"}, now=186.0).allow is True
    # Trailing/ring retries are exempt from fresh dedup
    assert nf.evaluate_wake_noise("builder", {"kind": "mail", "id": 77, "body": "urgent update"}, trailing="trailing", now=187.0).allow is True


def test_tw_alerts_are_never_suppressed() -> None:
    frame = {"kind": "stall", "watch_id": "w1", "src": "builder", "fyi": True}
    assert nf.classify_noise("builder", frame) == ""
    assert nf.evaluate_wake_noise("builder", frame, now=10.0).allow is True


def test_post_desk_integration_suppresses_noise_without_post_or_lease(monkeypatch) -> None:
    posts = _arm_desk(monkeypatch, "builder")
    logs: list[str] = []
    monkeypatch.setattr(wake, "_wake_log", lambda desk, frame, hid, msg: logs.append(f"{desk}:{msg}"))

    # FYI mail is suppressed before taking a lease or firing a POST
    res1 = wake.post_desk(object(), "builder", {"kind": "mail", "id": 10, "type": "fyi"})
    assert res1 == "skipped"
    assert posts == []
    assert any("skipped reason=noise:fyi_mail" in line for line in logs)

    # Because no lease was taken, a real actionable mail right after still fires
    res2 = wake.post_desk(object(), "builder", {"kind": "mail", "id": 11, "body": "build broke"})
    assert res2 == "sent"
    assert len(posts) == 1

    office_snap = wake.suppressed_snapshot()
    assert office_snap["suppressed"] == 1
    assert office_snap["by_reason"]["fyi_mail"] == 1
    assert office_snap["by_desk"]["builder"]["suppressed"] == 1
    wake.gate_clear("builder")
