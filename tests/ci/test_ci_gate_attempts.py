"""Card 1520: ci_gate reads every attempt of a job; the rule lives in si4ai/.github.

The decision table (newer failure, cancelled, skipped, success) is tested there,
next to tools/ci_gate_jobs.py. Here: the gate asks for every attempt, uses the
shared rule, and the #633 case (pass, then a cancelled rerun) goes green."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import ci.ci_gate as gate  # noqa: E402  # import after sys.path insert
from tests.shared_github import shared_tools  # noqa: E402  # import after sys.path insert

shared_tools()


def row(jid, attempt, conclusion, done, name="pytest_windows"):
    return {"id": jid, "name": name, "run_attempt": attempt, "conclusion": conclusion or None,
            "status": "completed" if conclusion else "in_progress", "completed_at": done}


def run_gate(monkeypatch, rows, into_main=True):
    seen = []

    def api(url, token):
        seen.append(url)
        return {"total_count": len(rows), "jobs": rows}

    monkeypatch.setattr(gate, "_api", api)
    jobs = gate.list_jobs("o/r", 7, "t")
    assert "filter=all" in seen[0] and len(seen) == 1
    return gate.evaluate(jobs, into_main=into_main)


def test_a_pass_then_a_cancelled_rerun_stays_green(monkeypatch):
    """The #633 case: windows passed in attempt 1, attempt 2 was cancelled."""
    ok, bad, results = run_gate(monkeypatch, [row(1, 1, "success", "a"), row(2, 2, "cancelled", "b")])
    assert ok and bad == [] and results["pytest_windows"] == "success"


def test_a_pass_then_a_failed_rerun_is_red(monkeypatch):
    ok, bad, _ = run_gate(monkeypatch, [row(1, 1, "success", "a"), row(2, 2, "failure", "b")])
    assert not ok and bad == ["pytest_windows=failure"]


def test_a_cancelled_job_with_no_pass_is_still_red(monkeypatch):
    ok, bad, _ = run_gate(monkeypatch, [row(1, 1, "cancelled", "a")], into_main=False)
    assert not ok and bad == ["pytest_windows=cancelled"]


def test_a_running_rerun_keeps_the_gate_waiting(monkeypatch):
    seen = {}
    monkeypatch.setattr(gate, "_api", lambda url, token: {"total_count": 2, "jobs": [row(1, 1, "success", "a"), row(2, 2, "", "")]})
    jobs = gate.list_jobs("o/r", 7, "t")
    seen["p"] = gate.pending("pull_request", [], jobs)
    assert "job pytest_windows=in_progress" in seen["p"]


def test_the_gate_fails_closed_without_the_shared_tools(monkeypatch, tmp_path):
    monkeypatch.setattr(gate, "Path", lambda *_a, **_k: tmp_path / "ci" / "ci_gate.py")
    try:
        gate.shared_jobs_module()
    except RuntimeError as exc:
        assert "failing closed" in str(exc)
    else:
        raise AssertionError("expected a RuntimeError")
