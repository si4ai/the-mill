"""ci_gate waits for every job that runs (RCO #263 race guard)."""
from __future__ import annotations

import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from ci.ci_gate import SIGNAL_JOBS, pending  # noqa: E402  # import after sys.path insert

WF = ROOT / ".github" / "workflows"


def test_every_job_that_runs_is_in_the_signal_needs():
    """The signal job must run after every other job of its workflow. A
    job left out of needs can still be running when the signal publishes
    success, and then no signal is left to correct it."""
    seen = 0
    for path in sorted(WF.glob("*.yml")):
        jobs = yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"]
        if "ci_gate_signal" not in jobs:
            continue
        seen += 1
        needs = jobs["ci_gate_signal"]["needs"]
        needs = needs if isinstance(needs, list) else [needs]
        assert set(jobs) - set(SIGNAL_JOBS) - set(needs) == set(), path.name
    assert seen >= 4


def test_a_running_job_outside_the_signal_needs_keeps_the_gate_pending():
    """RCO #263: CI's signal saw its needed jobs green and published
    success while pytest_windows (not in needs) still ran."""
    runs = [
        {"name": "ci", "status": "in_progress"},
        {"name": "pr_text", "status": "completed"},
        {"name": "codeql", "status": "completed"},
    ]
    jobs = [
        {"name": "pytest_sql", "status": "completed", "conclusion": "success", "workflow": "ci"},
        {"name": "pytest_slow", "status": "in_progress", "conclusion": "", "workflow": "ci"},
        {"name": "ci_gate_signal", "status": "in_progress", "conclusion": "", "workflow": "ci"},
    ]
    assert "job pytest_slow=in_progress" in pending("merge_group", runs, jobs)
