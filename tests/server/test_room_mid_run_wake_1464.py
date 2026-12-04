# -*- coding: utf-8 -*-
"""Card 1464 E: a named desk that is mid-run gets exactly one follow-up ring after wake-done,
on a room letter (not only a hint). A copy never adds a ring."""
from __future__ import annotations

from agent_coord.server import push, wake
from tests.server.test_wake_lease_F144 import _posts, office  # noqa: F401  (the armed-desk fixture)


def _room_letter(o, n: int, *, named: bool) -> str:
    reason = "addressed" if named else "room"
    return push.emit(
        o["cn"], "builder", "mail", {"id": n, "body": f"room letter {n}", "sender": "grok-tui"},
        reason=reason, room="tw-1223",
    )


def test_a_named_letter_mid_run_rings_once_after_done(office) -> None:  # noqa: F811  # office is the imported armed-desk fixture
    _room_letter(office, 1, named=True)
    assert len(_posts(office, "builder")) == 1  # the run starts
    _room_letter(office, 2, named=True)  # the opener's next turn lands while it runs
    assert len(_posts(office, "builder")) == 1  # held, never zero follow-ups lost, no second run
    assert wake.lease_done(office["cn"], "builder", note="answered 1") == "sent"
    got = _posts(office, "builder")
    assert len(got) == 2 and got[1]["id"] == 2  # exactly one follow-up, carrying the held letter
    # the follow-up run ends: nothing more rings
    assert wake.lease_done(office["cn"], "builder") == "none"
    assert len(_posts(office, "builder")) == 2


def test_two_named_letters_mid_run_still_make_one_follow_up(office) -> None:  # noqa: F811  # office is the imported armed-desk fixture
    _room_letter(office, 1, named=True)
    _room_letter(office, 2, named=True)
    _room_letter(office, 3, named=True)
    wake.lease_done(office["cn"], "builder")
    got = _posts(office, "builder")
    assert len(got) == 2 and got[1]["wake"]["pending_count"] == 2


def test_a_copy_mid_run_adds_no_ring(office) -> None:  # noqa: F811  # office is the imported armed-desk fixture
    _room_letter(office, 1, named=True)
    _room_letter(office, 2, named=False)  # a copy of the same room
    assert wake.lease_done(office["cn"], "builder") == "none"
    assert len(_posts(office, "builder")) == 1  # never two for what was only a copy
