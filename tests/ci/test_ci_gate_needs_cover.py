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


def _triggers() -> dict[str, set[str]]:
    """Workflow name -> events it runs on, for workflows with a signal job."""
    out = {}
    for path in sorted(WF.glob("*.yml")):
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        if "ci_gate_signal" not in (data.get("jobs") or {}):
            continue
        on = data.get("on", data.get(True))
        events = set(on) if isinstance(on, (dict, list)) else {on}
        out[data["name"]] = events & {"pull_request", "merge_group", "push"}
    return out


def test_expected_lists_every_signal_workflow_for_each_event():
    """A workflow that has not registered a run yet must keep the gate
    pending, so the expected list per event names every workflow with a
    signal job that runs on that event."""
    from ci.ci_gate import EXPECTED_BY_EVENT

    triggers = _triggers()
    for event in ("pull_request", "merge_group", "push"):
        want = {name for name, events in triggers.items() if event in events}
        assert set(EXPECTED_BY_EVENT[event]) == want, event


def test_a_workflow_not_registered_yet_keeps_the_gate_pending():
    """rco and validator were missing from the expected list: with ci,
    pr_text and codeql green and no rco or validator run yet, the gate
    published success."""
    runs = [{"name": n, "status": "completed"} for n in ("ci", "pr_text", "codeql")]
    reasons = pending("pull_request", runs, [])
    assert "missing workflow rco" in reasons
    assert "missing workflow validator" in reasons
    mg = pending("merge_group", [{"name": n, "status": "completed"} for n in ("ci", "codeql")], [])
    assert mg == ["missing workflow validator"]
