# -*- coding: utf-8 -*-
"""mill-wake-check (card 1614): compact wake read, FYI auto-mark, and the
guaranteed wake-done when nothing actionable is left."""
from __future__ import annotations

import json

from agent_coord.client import wake_check


def _reply(result, n=1, of=1):
    return json.dumps({"ok": True, "result": result, "page": {"n": n, "of": of}})


def _letter(mid, body, tos=("d",), copied=None, receipt=0):
    row = {
        "id": mid,
        "from": "x",
        "body": body,
        "mail_tos": [{"deskId": t, "receipt": receipt} for t in tos],
        "to": list(tos),
    }
    if copied:
        row["copied"] = list(copied)
    return row


def _inbox(*letters):
    return json.dumps({"ok": True, "result": {"group_by": "tree", "groups": [{"key": "r", "items": list(letters)}]}})


class FakeMill:
    def __init__(self, inbox=None, mine=None, holds=None, fail=None, wake_ok=True, mark_ok=True):
        self.inbox = inbox if inbox is not None else _inbox()
        self.mine = mine or [_reply([])]
        self.holds = holds or {"holds": []}
        self.fail = fail
        self.wake_ok = wake_ok
        self.mark_ok = mark_ok
        self.calls: list[list[str]] = []

    def __call__(self, args):
        self.calls.append(list(args))
        if self.fail and args[0] == self.fail:
            return 1, json.dumps({"ok": False, "error": "transport"}), ""
        if args[0] == "inbox":
            return 0, self.inbox, ""
        if args[0] == "todo":
            return 0, self.mine[int(args[-1]) - 1], ""
        if args[0] == "hold":
            return 0, json.dumps({"ok": True, "result": self.holds}), ""
        if args[0] == "mark":
            return (0 if self.mark_ok else 1), json.dumps({"ok": self.mark_ok}), ""
        if args[0] == "wake-done":
            return (0 if self.wake_ok else 1), json.dumps({"ok": self.wake_ok}), ""
        raise AssertionError(args)

    def verbs(self):
        return [c[0] for c in self.calls]


def _check(fake, **kw):
    opts = dict(dry_run=False, desk="")
    opts.update(kw)
    return wake_check.check(fake, **opts)


def test_empty_inbox_is_noop_and_ends_lease(monkeypatch):
    monkeypatch.setenv("MILL_LEASE", "0123456789ab")
    fake = FakeMill()
    code, out = _check(fake)
    assert code == 0
    assert out == {"noop": True, "unread": 0, "cards": 0, "wake_done": True}
    assert ["wake-done", "--lease", "0123456789ab", "--note", "no-op"] in fake.calls


def test_fyi_only_wake_marks_fyi_and_ends_lease(monkeypatch):
    monkeypatch.delenv("MILL_LEASE", raising=False)
    fake = FakeMill(inbox=_inbox(
        _letter(1, "FYI the-mill 0.8.25rc1: bump PR merged."),
        _letter(2, "fyi rco 0.3.2: fold PR open."),
    ))
    code, out = _check(fake)
    assert code == 0 and out["noop"] is True and out["unread"] == 0
    assert out["marked_fyi"] == [1, 2] and out["wake_done"] is True
    assert ["mark", "1", "2"] in fake.calls
    assert ["wake-done", "--note", "no-op"] in fake.calls
    assert fake.verbs().index("mark") < fake.verbs().index("wake-done")


def test_room_copy_is_fyi_only_when_desk_is_named():
    inbox = _inbox(_letter(7, "validator: post-ship PASSED", tos=("a", "d"), copied=("d",)))
    fake = FakeMill(inbox=inbox)
    _code, out = _check(fake, desk="d")
    assert out["marked_fyi"] == [7] and out["noop"] is True
    fake = FakeMill(inbox=inbox)
    _code, out = _check(fake)
    assert "marked_fyi" not in out and out["noop"] is False and out["mail"] == [7]
    assert "mark" not in fake.verbs()


def test_actionable_request_is_not_marked_and_lease_stays(monkeypatch):
    monkeypatch.setenv("MILL_LEASE", "0123456789ab")
    fake = FakeMill(inbox=_inbox(
        _letter(1, "FYI release: shipped."),
        _letter(2, "builder: please review PR #12 and reply."),
        _letter(3, "Doing: measuring RCO #116. FYI later."),
    ))
    code, out = _check(fake, desk="d")
    assert code == 0 and out["noop"] is False
    assert out["mail"] == [2, 3] and out["marked_fyi"] == [1]
    assert ["mark", "1"] in fake.calls
    assert "wake-done" not in fake.verbs()


def test_required_receipt_is_not_auto_marked_unless_fyi_word():
    fake = FakeMill(inbox=_inbox(
        _letter(4, "Room note for members", tos=("a", "d"), copied=("d",), receipt=1),
        _letter(5, "FYI receipt only", receipt=1),
    ))
    _code, out = _check(fake, desk="d")
    assert out["mail"] == [4] and out["marked_fyi"] == [5]
    assert ["mark", "5"] in fake.calls


def test_keep_fyi_marks_nothing_but_still_closes_empty_lease():
    fake = FakeMill(inbox=_inbox(_letter(1, "FYI x")))
    _code, out = _check(fake, keep_fyi=True)
    assert "mark" not in fake.verbs() and out["mail"] == [1] and out["noop"] is False
    fake = FakeMill()
    _code, out = _check(fake, keep_fyi=True)
    assert out["wake_done"] is True


def test_open_card_keeps_lease_open_after_fyi_mark():
    fake = FakeMill(
        inbox=_inbox(_letter(1, "FYI x")),
        mine=[_reply([{"id": 6, "need_id": "b", "status": "claimed"}])],
    )
    _code, out = _check(fake)
    assert out["noop"] is False and out["todo"] == [6] and out["marked_fyi"] == [1]
    assert "wake-done" not in fake.verbs()


def test_shipped_card_is_not_actionable():
    fake = FakeMill(mine=[_reply([{"id": 5, "need_id": "a", "status": "shipped"}])])
    _code, out = _check(fake)
    assert out["noop"] is True and out["wake_done"] is True


def test_cards_across_pages_are_actionable():
    fake = FakeMill(mine=[
        _reply([{"id": 5, "status": "done"}], 1, 2),
        _reply([{"id": 6, "status": "open"}], 2, 2),
    ])
    _code, out = _check(fake)
    assert out["noop"] is False and out["todo"] == [6]


def test_bad_lease_is_left_out(monkeypatch):
    monkeypatch.setenv("MILL_LEASE", "not-a-lease")
    fake = FakeMill()
    _check(fake)
    assert ["wake-done", "--note", "no-op"] in fake.calls


def test_dry_run_changes_nothing(monkeypatch):
    monkeypatch.setenv("MILL_LEASE", "0123456789ab")
    fake = FakeMill(inbox=_inbox(_letter(1, "FYI x")))
    code, out = _check(fake, dry_run=True)
    assert code == 0 and out["noop"] is True and out["marked_fyi"] == [1]
    assert out["would_run"] == "mill wake-done --lease 0123456789ab --note no-op"
    assert "mark" not in fake.verbs() and "wake-done" not in fake.verbs()


def test_failed_read_marks_nothing_and_closes_nothing():
    for verb in ("inbox", "todo"):
        fake = FakeMill(inbox=_inbox(_letter(1, "FYI x")), fail=verb)
        code, out = _check(fake)
        assert code == 1 and out["ok"] is False and "noop" not in out
        assert "mark" not in fake.verbs() and "wake-done" not in fake.verbs()


def test_failed_mark_exits_1_and_does_not_end_lease():
    fake = FakeMill(inbox=_inbox(_letter(1, "FYI x")), mark_ok=False)
    code, out = _check(fake)
    assert code == 1 and out["ok"] is False and out["unmarked_fyi"] == [1]
    assert "wake-done" not in fake.verbs()


def test_failed_wake_done_exits_1():
    fake = FakeMill(wake_ok=False)
    code, out = _check(fake)
    assert code == 1 and out["wake_done"] is False


def test_holds_owned_by_desk_are_listed_but_not_actionable():
    fake = FakeMill(holds={"holds": [{"resource": "r1", "owner": "d"}, {"resource": "r2", "owner": "e"}]})
    _code, out = _check(fake, desk="d")
    assert out["holds"] == ["r1"] and out["noop"] is True


def test_main_prints_one_json_line_and_accepts_close_noop(monkeypatch, capsys):
    fake = FakeMill()
    monkeypatch.setattr(wake_check, "run_mill", fake)
    assert wake_check.main(["--close-noop"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 1 and json.loads(lines[0])["wake_done"] is True
