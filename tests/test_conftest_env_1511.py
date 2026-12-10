# -*- coding: utf-8 -*-
"""Card 1511: a test never inherits the live desk's session variables."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

NAMES = ("MILL_SOCK", "MILL_SESSION", "MILL_TW_WATCH")
_INNER = "MILL_ENV_1511_INNER"


@pytest.mark.skipif(not os.environ.get(_INNER), reason="runs only inside the outer test's pytest")
def test_inner_sees_no_live_desk_variable() -> None:
    assert [n for n in NAMES if n in os.environ] == []


def test_a_run_started_under_a_connect_sees_none_of_them() -> None:
    env = dict(os.environ)
    env.update({n: "/live/desk/%s" % n.lower() for n in NAMES})
    env[_INNER] = "1"
    here = Path(__file__).resolve()
    proc = subprocess.run(
        [
            sys.executable, "-m", "pytest", "-p", "no:cacheprovider",
            "%s::test_inner_sees_no_live_desk_variable" % here,
        ],
        env=env,
        cwd=str(here.parents[1]),
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stdout[-800:] + proc.stderr[-800:]
    assert "1 passed" in proc.stdout, proc.stdout[-800:]
