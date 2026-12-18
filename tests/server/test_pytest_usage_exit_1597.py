# -*- coding: utf-8 -*-
"""Card 1597: pytest usage errors (exit 4) and "no tests collected" (exit 5) are usage, not the
"pytest nonzero exit" count that test failures feed. Exit 4 was already usage; exit 5 was not."""
from __future__ import annotations

import pytest

from agent_coord.server.records import doing_errors as de


def test_pytest_exit_4_is_usage():
    assert de.kind_of("tw_failed", 4, None, "pytest") == "usage"


@pytest.mark.parametrize("cmd", ["pytest", "py.test"])
def test_pytest_exit_5_no_tests_collected_is_usage(cmd):
    assert de.kind_of("tw_failed", 5, None, cmd) == "usage"
    assert de.kind_of("tw_failed", "5", None, cmd) == "usage"


def test_pytest_test_failures_stay_nonzero_exit():
    assert de.kind_of("tw_failed", 1, None, "pytest") == "other_nonzero"
    assert de.kind_of("tw_failed", 2, None, "pytest") == "other_nonzero"


def test_exit_5_from_another_command_stays_nonzero_exit():
    assert de.kind_of("tw_failed", 5, None, "make") == "other_nonzero"
    assert de.kind_of("tw_failed", 5, None, None) == "other_nonzero"


def test_the_warning_label_for_pytest_exit_5_says_usage():
    from agent_coord.client.tw.protocol import error_lines

    lines = error_lines({"kind": de.kind_of("tw_failed", 5, None, "pytest"), "cmd": "pytest",
                         "card": 1597, "count": 2, "n": 8, "span_s": 60})
    assert lines and lines[0].startswith("pytest usage error: 2 of your last 8 runs on card 1597")
