# -*- coding: utf-8 -*-
"""mill-wake-check: compact wake read, no-op lease close, and --dry-run."""
from __future__ import annotations

import json

from agent_coord.client import wake_check


def _page(result, n=1, of=1):
    return json.dumps({"ok": True, "result": result, "page": {"n": n, "of": of}})


class FakeMill:
    def __init__(self, inbox=None, mine=None, holds=None, fail=None, wake_ok=True):
        self.inbox = inbox or [_page({"groups": []})]
        self.mine = mine or [_page([])]
        self.holds = holds or {"holds": []}
        self.fail = fail
        self.wake_ok = wake_ok
        self.calls: list[list[str]] = []

    def __call__(self, args):
        self.calls.append(list(args))
        if self.fail and args[0] == self.fail:
            return 1, json.dumps({"ok": False, "error": "transport"}), ""
        if args[0] == "inbox":
            return 0, self.inbox[int(args[-1]) - 1], ""
        if args[0] == "todo":
            return 0, self.mine[int(args[-1]) - 1], ""
        if args[0] == "hold":
            return 0, json.dumps({"ok": True, "result": self.holds}), ""
        if args[0] == "wake-done":
            return (0 if self.wake_ok else 1), json.dumps({"ok": self.wake_ok}), ""
        raise AssertionError(args)


def _check(fake, **kw):
    opts = dict(close_noop=False, dry_run=False, desk="")
    opts.update(kw)
    return wake_check.check(fake, **opts)


def test_empty_is_noop_and_compact(monkeypatch):
    monkeypatch.delenv("MILL_LEASE", raising=False)
    fake = FakeMill()
    code, out = _check(fake)
    assert code == 0
    assert out == {"noop": True, "unread": 0, "cards": 0}
    assert not any(c[0] == "wake-done" for c in fake.calls)


def test_unread_mail_across_pages_is_actionable():
    fake = FakeMill(
        inbox=[
            _page({"groups": [{"key": "a", "items": [{"id": 1, "from": "x"}]}]}, 1, 2),
            _page({"groups": [{"key": "b", "items": [{"id": 2, "from": "y", "receipt": 1}]}]}, 2, 2),
        ]
    )
    code, out = _check(fake, close_noop=True)
    assert code == 0 and out["noop"] is False and out["unread"] == 2
    assert out["mail"] == [1, 2]
    assert not any(c[0] == "wake-done" for c in fake.calls)


def test_open_or_claimed_card_is_actionable_shipped_is_not():
    fake = FakeMill(mine=[_page([
        {"id": 5, "need_id": "a", "status": "shipped"},
        {"id": 6, "need_id": "b", "status": "claimed"},
    ])])
    _code, out = _check(fake)
    assert out["noop"] is False
    assert out["todo"] == [6]
    fake = FakeMill(mine=[_page([{"id": 5, "need_id": "a", "status": "shipped"}])])
    _code, out = _check(fake)
    assert out["noop"] is True


def test_close_noop_ends_lease_with_mill_lease(monkeypatch):
    monkeypatch.setenv("MILL_LEASE", "0123456789ab")
    fake = FakeMill()
    code, out = _check(fake, close_noop=True)
    assert code == 0 and out["wake_done"] is True
    assert ["wake-done", "--lease", "0123456789ab", "--note", "no-op"] in fake.calls


def test_close_noop_omits_bad_lease(monkeypatch):
    monkeypatch.setenv("MILL_LEASE", "not-a-lease")
    fake = FakeMill()
    _check(fake, close_noop=True)
    assert ["wake-done", "--note", "no-op"] in fake.calls


def test_dry_run_closes_nothing(monkeypatch):
    monkeypatch.setenv("MILL_LEASE", "0123456789ab")
    fake = FakeMill()
    code, out = _check(fake, close_noop=True, dry_run=True)
    assert code == 0
    assert out["would_run"] == "mill wake-done --lease 0123456789ab --note no-op"
    assert not any(c[0] == "wake-done" for c in fake.calls)


def test_failed_read_is_not_noop_and_closes_nothing():
    fake = FakeMill(fail="inbox")
    code, out = _check(fake, close_noop=True)
    assert code == 1 and out["ok"] is False and "noop" not in out
    assert not any(c[0] == "wake-done" for c in fake.calls)


def test_failed_wake_done_exits_1():
    fake = FakeMill(wake_ok=False)
    code, out = _check(fake, close_noop=True)
    assert code == 1 and out["wake_done"] is False


def test_holds_owned_by_desk_are_listed_but_not_actionable():
    fake = FakeMill(holds={"holds": [{"resource": "r1", "owner": "d"}, {"resource": "r2", "owner": "e"}]})
    _code, out = _check(fake, desk="d")
    assert out["holds"] == ["r1"] and out["noop"] is True


def test_main_prints_one_json_line(monkeypatch, capsys):
    fake = FakeMill()
    monkeypatch.setattr(wake_check, "run_mill", fake)
    assert wake_check.main([]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 1 and json.loads(lines[0])["noop"] is True
