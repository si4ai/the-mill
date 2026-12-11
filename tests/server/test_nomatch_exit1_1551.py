"""Card 1551: exit 1 from rg, grep or egrep means no match and is not counted as a doing error."""
from __future__ import annotations

import pytest

from agent_coord.server.records import doing_errors as de
from types import SimpleNamespace
from uuid import uuid4

from agent_coord.server.api.mill import rpc
from agent_coord.server.records import join
from agent_coord.server.records.db import rows_done

pytestmark = [pytest.mark.sql, pytest.mark.fresh_schema]


@pytest.fixture
def desk(cn, monkeypatch):
    name = "builder-" + uuid4().hex[:8]
    join.upsert(cn, "Office", name, "", "a" * 64)
    monkeypatch.setattr("agent_coord.server.wake.post_desk", lambda *a, **k: None)
    return name


def _desk_id(cn, desk):
    return int(rows_done(cn, "SELECT id FROM name WHERE type='desk' AND name=%s", (desk,))[0]["id"])


def _event(cn, desk, wid, kind, **kw):
    return rpc._h_tw_event(SimpleNamespace(_cn=cn), {"watch_id": wid, "kind": kind, **kw}, "Office", desk)


def _run(cn, desk, end, cmd=None, card=7, **extra):
    wid = "w" + uuid4().hex[:8]
    _event(cn, desk, wid, "start", card=card, **({"cmd": cmd} if cmd else {}))
    reply = _event(cn, desk, wid, end, **extra) if end else None
    return wid, reply


@pytest.mark.parametrize("cmd", ["rg", "grep", "egrep", "fgrep"])
def test_exit_1_from_a_no_match_command_is_not_a_failure(cmd):
    assert de.kind_of("tw_failed", 1, None, cmd) is None


def test_other_exits_and_commands_still_count():
    assert de.kind_of("tw_failed", 2, None, "rg") == "other_nonzero"
    assert de.kind_of("tw_failed", 1, None, "pytest") == "other_nonzero"
    assert de.kind_of("tw_failed", 1, None, None) == "other_nonzero"
    assert de.kind_of("tw_failed", 1, None) == "other_nonzero"


def test_the_rollup_and_the_card_count_skip_no_match_exits(cn, desk):
    _run(cn, desk, "exit", cmd="rg", exit_code=1)
    _run(cn, desk, "exit", cmd="grep", exit_code=1)
    _run(cn, desk, "exit", cmd="pytest", exit_code=1)
    _, last = _run(cn, desk, "exit", cmd="rg", exit_code=1)
    assert "errors" not in last  # the run itself is not an error
    got = de.desk_errors(cn, _desk_id(cn, desk))["windows"]["last_n"]
    assert got["failed"]["other_nonzero"] == 1 and got["failed_n"] == 1


def test_the_card_count_does_not_count_no_match_exits(cn, desk):
    for _ in range(3):
        _run(cn, desk, "exit", cmd="rg", exit_code=1)
    _, reply = _run(cn, desk, "exit", cmd="pytest", exit_code=1)
    err = reply["errors"]
    assert err["count"] == 1
