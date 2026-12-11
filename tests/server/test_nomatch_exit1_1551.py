"""Card 1551: exit 1 from rg, grep or egrep means no match and is not counted as a doing error."""
from __future__ import annotations

import pytest

from agent_coord.server.records import doing_errors as de
from tests.server.test_doing_errors_sql_1303 import _desk_id, _event, _run  # noqa: F401
from tests.server.test_doing_errors_sql_1303 import desk  # noqa: F401

pytestmark = [pytest.mark.sql, pytest.mark.fresh_schema]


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
