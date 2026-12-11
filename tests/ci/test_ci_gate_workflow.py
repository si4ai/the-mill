"""ci_gate decides in one pass and publishes the required check."""
from __future__ import annotations

import sys
import urllib.error
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import ci.ci_gate as gate  # noqa: E402  # import after sys.path insert
from ci.ci_gate import (  # noqa: E402  # import after sys.path insert
    EXPECTED,
    MAIN_EXPECTED_JOBS,
    SETTLE_SLEEP_S,
    SETTLE_TRIES,
    SIGNAL_JOBS,
    evaluate,
    evaluate_once,
    lagging_unfinished,
    pending,
    targets_main,
)

WF = ROOT / ".github" / "workflows"


def _workflow(name: str) -> str:
    return (WF / name).read_text(encoding="utf-8")


def test_no_workflow_holds_a_runner_to_wait_for_jobs():
    """A polling ci_gate job holds a runner until the tests it waits for
    finish. When many of those jobs are in flight they starve the test
    jobs (org concurrent-job limit). The gate must decide in one pass
    and exit, from a short final job in each watched workflow."""
    for name in ("ci_gate.yml", "ci.yml", "pr_text.yml", "codeql.yml", "rco.yml", "validator.yml"):
        text = _workflow(name)
        assert "ci/ci_gate.py --wait" not in text
        if name == "ci_gate.yml":
            assert "timeout-minutes: 60" not in text
            data = yaml.safe_load(text)
            on = data.get("on", data.get(True))
            assert "pull_request" not in on and "merge_group" not in on and "push" not in on
            assert "workflow_dispatch" in on


def test_each_watched_workflow_has_a_final_signal_job():
    needed = {
        "ci.yml": [
            "select",
            "reuse",
            "build_pack",
            "check_pack",
            "hidden_code_report",
            "mill_cli_smoke",
            "pytest_no_sql_run",
            "pytest_sql_run",
            "pytest_sql",
            "pytest_no_sql",
            "precheck",
            "pytest_full_no_sql",
            "pytest_full_sql",
            "pytest_windows",
        ],
        "pr_text.yml": ["pr_text"],
        "codeql.yml": ["analyze"],
        "rco.yml": ["rco"],
        "validator.yml": ["validator_pass"],
    }
    for name, expect in needed.items():
        data = yaml.safe_load(_workflow(name))
        job = data["jobs"]["ci_gate_signal"]
        assert job["if"].replace(" ", "").startswith("always()")
        got = job["needs"] if isinstance(job["needs"], list) else [job["needs"]]
        assert set(got) == set(expect)
        assert int(job["timeout-minutes"]) <= 5
        assert job["permissions"]["checks"] == "write"
        assert job["permissions"]["actions"] == "read"
        blob = yaml.dump(job)
        assert "ci/ci_gate.py --once --publish-check" in blob


def test_evaluate_treats_skipped_and_success_as_ok():
    ok, bad, _ = evaluate(
        [
            {"name": "pytest_sql", "conclusion": "success"},
            {"name": "pr_text", "conclusion": "skipped"},
            {"name": "analyze", "conclusion": "success"},
        ]
    )
    assert ok and bad == []


def test_evaluate_fails_on_failure_or_cancelled():
    ok, bad, _ = evaluate(
        [
            {"name": "pytest_sql", "conclusion": "failure"},
            {"name": "analyze", "conclusion": "cancelled"},
        ]
    )
    assert not ok
    assert "pytest_sql=failure" in bad
    assert "analyze=cancelled" in bad


def test_pending_waits_for_every_expected_workflow():
    runs = [{"name": "ci", "status": "completed"}]
    assert "missing workflow pr_text" in pending("pull_request", runs, [])
    assert "missing workflow codeql" in pending("pull_request", runs, [])


def test_pending_push_and_merge_group_do_not_wait_for_pr_text():
    runs = [{"name": n, "status": "completed"} for n in ("ci", "codeql", "rco", "validator")]
    assert pending("push", runs, []) == []
    assert pending("merge_group", runs, []) == []
    assert "missing workflow pr_text" in pending("pull_request", runs, [])


def test_pending_push_and_merge_group_still_wait_for_core_workflows():
    assert "missing workflow ci" in pending("push", [], [])
    assert "missing workflow codeql" in pending("merge_group", [], [])


def _http(code, headers=None, body=""):
    exc = urllib.error.HTTPError("u", code, "Forbidden", headers or {}, None)
    exc.gate_body = body
    return exc


def _once(collector, publisher=None, event="pull_request", sleep=None, **kw):
    return evaluate_once(
        "si4ai/the-mill",
        "abc",
        "token",
        event,
        collector=collector,
        publisher=publisher,
        sleep=sleep or (lambda _n: pytest.fail("evaluate_once must not wait")),
        **kw,
    )


def test_once_exits_zero_without_sleeping_when_jobs_are_pending():
    expected_runs = [{"name": n, "status": "in_progress", "id": i} for i, n in enumerate(EXPECTED, 1)]
    published = []

    def collector(repo, sha, token):
        return expected_runs, []

    rc = _once(collector, publisher=lambda *a, **k: published.append(a))
    assert rc == 0
    assert published[0][0] == "in_progress"


def test_once_fails_at_once_on_a_red_job_even_if_others_are_pending():
    runs = [{"name": "ci", "status": "completed", "id": 1},
            {"name": "codeql", "status": "in_progress", "id": 2}]
    jobs = [{"name": "pytest_sql", "conclusion": "failure", "status": "completed"}]
    published = []

    def collector(repo, sha, token):
        return runs, jobs

    rc = _once(collector, publisher=lambda *a, **k: published.append(a))
    assert rc == 1
    assert published[0][0] == "completed"
    assert published[0][1] == "failure"


def test_once_succeeds_when_every_expected_workflow_is_green():
    runs = [{"name": n, "status": "completed", "id": i} for i, n in enumerate(EXPECTED, 1)]
    jobs = [{"name": "pytest_sql", "conclusion": "success", "status": "completed"},
            {"name": "pr_text / event", "conclusion": "skipped", "status": "completed"}]
    published = []

    def collector(repo, sha, token):
        return runs, jobs

    rc = _once(collector, publisher=lambda *a, **k: published.append(a))
    assert rc == 0
    assert published[0][0] == "completed"
    assert published[0][1] == "success"


def test_once_fails_red_on_a_rate_limit_and_does_not_wait(capsys):
    limited = _http(403, {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1796397500"}, "API rate limit exceeded")
    seen = []
    published = []

    def collector(repo, sha, token):
        seen.append(1)
        raise limited

    rc = _once(collector, publisher=lambda *a, **k: published.append(a))
    assert rc == 1
    assert len(seen) == 1
    out = capsys.readouterr().out
    assert "GitHub API rate limit exceeded" in out
    assert published[0][0] == "completed"
    assert published[0][1] == "failure"


def test_pending_and_evaluate_ignore_the_signal_job():
    """The signal job is in_progress in the workflow that just called
    the gate. Waiting for itself would never finish."""
    assert "ci_gate_signal" in SIGNAL_JOBS
    runs = [{"name": n, "status": "completed"} for n in EXPECTED]
    jobs = [
        {"name": "pytest_sql", "status": "completed", "conclusion": "success"},
        {"name": "ci_gate_signal", "status": "in_progress", "conclusion": ""},
    ]
    assert pending("pull_request", runs, jobs) == []
    ok, bad, _ = evaluate(jobs)
    assert ok and bad == []
    ok, bad, _ = evaluate([{"name": "ci_gate_signal", "conclusion": "failure", "status": "completed"}])
    assert ok and bad == []


def test_pending_and_evaluate_ignore_the_published_ci_gate_check():
    """A prior signal publishes a check named ci_gate. That name must
    not fail or block a later signal on the same sha."""
    runs = [{"name": n, "status": "completed"} for n in EXPECTED]
    jobs = [
        {"name": "pytest_sql", "status": "completed", "conclusion": "success"},
        {"name": "ci_gate", "status": "completed", "conclusion": "failure"},
    ]
    assert pending("pull_request", runs, jobs) == []
    ok, bad, _ = evaluate(jobs)
    assert ok and bad == []
    jobs_ip = [
        {"name": "pytest_sql", "status": "completed", "conclusion": "success"},
        {"name": "ci_gate", "status": "in_progress", "conclusion": ""},
    ]
    assert pending("pull_request", runs, jobs_ip) == []


def test_a_permission_403_is_not_a_rate_limit():
    denied = _http(403, {"x-ratelimit-remaining": "4990"}, '{"message": "Resource not accessible by integration"}')
    assert not gate.rate_limited(denied)


def test_pacific_hms_uses_the_us_dst_rule():
    # 2nd sunday of March 2026 is the 8th; DST starts at 10:00 UTC
    start = 1772964000  # 2026-03-08 10:00:00 UTC
    assert gate.pacific_hms(start - 1) == "01:59:59"
    assert gate.pacific_hms(start) == "03:00:00"
    # 1st sunday of November 2026 is the 1st; DST ends at 09:00 UTC
    end = 1793523600  # 2026-11-01 09:00:00 UTC
    assert gate.pacific_hms(end - 1) == "01:59:59"
    assert gate.pacific_hms(end) == "01:00:00"

def test_pending_does_not_wait_on_a_run_whose_only_open_job_is_the_signal():
    """The caller workflow stays in_progress until the signal job exits.
    That must not leave the required check in_progress after every
    real job is done."""
    runs = [
        {"name": "ci", "status": "in_progress"},
        {"name": "pr_text", "status": "completed"},
        {"name": "codeql", "status": "completed"},
        {"name": "rco", "status": "completed"},
        {"name": "validator", "status": "completed"},
    ]
    jobs = [
        {"name": "pytest_sql", "status": "completed", "conclusion": "success", "workflow": "ci"},
        {"name": "check_pack", "status": "completed", "conclusion": "success", "workflow": "ci"},
        {"name": "ci_gate_signal", "status": "in_progress", "conclusion": "", "workflow": "ci"},
        {"name": "pr_text / event", "status": "completed", "conclusion": "success", "workflow": "pr_text"},
        {"name": "analyze / analyze (python)", "status": "completed", "conclusion": "success", "workflow": "codeql"},
    ]
    assert pending("pull_request", runs, jobs) == []


def test_once_succeeds_when_the_caller_workflow_is_still_in_progress():
    runs = [
        {"name": "ci", "status": "in_progress", "id": 1},
        {"name": "pr_text", "status": "completed", "id": 2},
        {"name": "codeql", "status": "completed", "id": 3},
        {"name": "rco", "status": "completed", "id": 4},
        {"name": "validator", "status": "completed", "id": 5},
    ]
    jobs = [
        {"name": "pytest_sql", "status": "completed", "conclusion": "success", "workflow": "ci"},
        {"name": "ci_gate_signal", "status": "in_progress", "conclusion": "", "workflow": "ci"},
        {"name": "pr_text / event", "status": "completed", "conclusion": "success", "workflow": "pr_text"},
        {"name": "analyze", "status": "completed", "conclusion": "success", "workflow": "codeql"},
    ]
    published = []

    def collector(repo, sha, token):
        return runs, jobs

    rc = _once(collector, publisher=lambda *a, **k: published.append(a))
    assert rc == 0
    assert published[0][0] == "completed"
    assert published[0][1] == "success"


def test_publish_updates_an_open_check_instead_of_creating_another():
    patched = []
    posted = []

    def lister(repo, sha, token):
        return [{"id": 99, "name": "ci_gate", "status": "in_progress"}]

    gate.publish_check_run(
        "si4ai/the-mill",
        "abc",
        "token",
        "completed",
        "success",
        "ci_gate ok",
        lister=lister,
        poster=lambda *a, **k: posted.append(a),
        patcher=lambda *a, **k: patched.append(a),
    )
    assert posted == []
    assert len(patched) == 1
    assert patched[0][0].endswith("/check-runs/99")
    assert patched[0][2]["status"] == "completed"
    assert patched[0][2]["conclusion"] == "success"


def test_publish_posts_a_new_check_when_the_only_existing_one_is_completed():
    """A prior failed poller leaves a completed ci_gate check. Patching
    that check is forbidden (HTTP 403); the one-shot must post a new
    success so the latest check with this name can go green."""
    patched = []
    posted = []

    def lister(repo, sha, token):
        return [{"id": 99, "name": "ci_gate", "status": "completed", "conclusion": "failure"}]

    gate.publish_check_run(
        "si4ai/the-mill",
        "abc",
        "token",
        "completed",
        "success",
        "ci_gate ok",
        lister=lister,
        poster=lambda *a, **k: posted.append(a),
        patcher=lambda *a, **k: patched.append(a),
    )
    assert patched == []
    assert len(posted) == 1
    assert posted[0][0].endswith("/check-runs")
    assert posted[0][2]["status"] == "completed"
    assert posted[0][2]["conclusion"] == "success"


def _api_with(monkeypatch, runs, jobs_by_run):
    """collect() over a fake API: list_runs gives runs, list_jobs each run's jobs."""
    monkeypatch.setattr(gate, "list_runs", lambda repo, sha, token: [dict(r) for r in runs])
    monkeypatch.setattr(gate, "list_jobs", lambda repo, run_id, token: [dict(j) for j in jobs_by_run[run_id]])


def _green_runs(extra):
    runs = [{"id": i, "name": n, "event": "pull_request", "status": "completed",
             "created_at": "2026-12-04T22:00:00Z"} for i, n in enumerate(EXPECTED, 1) if n != "pr_text"]
    jobs = {r["id"]: [{"name": f"{r['name']}_job", "conclusion": "success", "status": "completed"}] for r in runs}
    for run, conclusion in extra:
        runs.append(run)
        jobs[run["id"]] = [{"name": "pr_text / event", "conclusion": conclusion, "status": "completed"}]
    return runs, jobs


def test_latest_runs_keeps_the_newest_run_per_workflow_and_event():
    old = {"id": 7, "name": "pr_text", "event": "pull_request", "created_at": "2026-12-04T22:00:00Z"}
    new = {"id": 9, "name": "pr_text", "event": "pull_request", "created_at": "2026-12-04T22:01:00Z"}
    ci = {"id": 8, "name": "ci", "event": "pull_request", "created_at": "2026-12-04T22:00:00Z"}
    push = {"id": 5, "name": "ci", "event": "push", "created_at": "2026-12-04T21:59:00Z"}
    assert gate.latest_runs([old, ci, new, push]) == [ci, new, push]


def test_once_passes_when_a_cancelled_run_was_superseded_by_a_green_one(monkeypatch):
    """A title or body edit cancels pr_text in flight and starts another: the newer run decides."""
    old = {"id": 70, "name": "pr_text", "event": "pull_request", "status": "completed",
           "created_at": "2026-12-04T22:00:00Z"}
    new = {"id": 71, "name": "pr_text", "event": "pull_request", "status": "completed",
           "created_at": "2026-12-04T22:01:00Z"}
    runs, jobs = _green_runs([(old, "cancelled"), (new, "success")])
    _api_with(monkeypatch, runs, jobs)
    published = []
    rc = _once(gate.collect, publisher=lambda *a, **k: published.append(a))
    assert rc == 0
    assert published[-1][:2] == ("completed", "success")


def test_once_fails_when_the_newest_run_was_cancelled(monkeypatch):
    old = {"id": 70, "name": "pr_text", "event": "pull_request", "status": "completed",
           "created_at": "2026-12-04T22:00:00Z"}
    new = {"id": 71, "name": "pr_text", "event": "pull_request", "status": "completed",
           "created_at": "2026-12-04T22:01:00Z"}
    runs, jobs = _green_runs([(old, "success"), (new, "cancelled")])
    _api_with(monkeypatch, runs, jobs)
    published = []
    rc = _once(gate.collect, publisher=lambda *a, **k: published.append(a))
    assert rc == 1
    assert published[-1][:2] == ("completed", "failure")
    assert "pr_text / event=cancelled" in published[-1][2]


def test_windows_blocks_only_on_merges_into_main():
    assert MAIN_EXPECTED_JOBS == ("pytest_windows",)
    ok, bad, _ = evaluate(
        [
            {"name": "pytest_sql", "conclusion": "success"},
            {"name": "pytest_windows", "conclusion": "skipped"},
        ],
        into_main=False,
    )
    assert ok and bad == []
    ok, bad, _ = evaluate(
        [
            {"name": "pytest_sql", "conclusion": "success"},
            {"name": "pytest_windows", "conclusion": "failure"},
        ],
        into_main=True,
    )
    assert not ok and "pytest_windows=failure" in bad
    ok, bad, _ = evaluate(
        [
            {"name": "pytest_sql", "conclusion": "success"},
            {"name": "pytest_windows", "conclusion": "skipped"},
        ],
        into_main=True,
    )
    assert not ok and "pytest_windows=skipped" in bad
    ok, bad, _ = evaluate(
        [
            {"name": "pytest_sql", "conclusion": "success"},
        ],
        into_main=True,
    )
    assert not ok and "pytest_windows=missing" in bad
    ok, bad, _ = evaluate(
        [
            {"name": "pytest_sql", "conclusion": "success"},
            {"name": "pytest_windows", "conclusion": "success"},
        ],
        into_main=True,
    )
    assert ok and bad == []


def test_targets_main_reads_base_ref_from_env(monkeypatch):
    monkeypatch.setenv("EVENT_NAME", "pull_request")
    monkeypatch.setenv("PR_BASE_REF", "main")
    assert targets_main() is True
    monkeypatch.setenv("PR_BASE_REF", "release/0.8.20")
    assert targets_main() is False
    monkeypatch.setenv("EVENT_NAME", "merge_group")
    monkeypatch.setenv("MQ_BASE_REF", "refs/heads/main")
    assert targets_main() is True
    monkeypatch.setenv("EVENT_NAME", "push")
    assert targets_main() is False


def test_pending_waits_for_missing_windows_on_main():
    runs = [{"name": n, "status": "completed"} for n in ("ci", "codeql", "validator")]
    jobs = [{"name": "pytest_sql", "status": "completed", "conclusion": "success"}]
    assert "job pytest_windows=missing" in pending("merge_group", runs, jobs, into_main=True)
    assert pending("merge_group", runs, jobs, into_main=False) == []


def test_the_gate_reads_only_its_own_event_wave(monkeypatch):
    """One sha, two waves: an older merge group wave of ci that went red and
    the pull request wave that is green. The pull request gate must not read
    the merge group wave (RCO #294: the same read mixed waves and published a
    stale conclusion)."""
    pr_text = {"id": 80, "name": "pr_text", "event": "pull_request", "status": "completed",
               "created_at": "2026-12-04T22:00:00Z"}
    runs, jobs = _green_runs([(pr_text, "success")])
    stale = {"id": 90, "name": "ci", "event": "merge_group", "status": "completed",
             "created_at": "2026-12-04T21:00:00Z"}
    runs.append(stale)
    jobs[90] = [{"name": "pytest_sql", "conclusion": "failure", "status": "completed"}]
    _api_with(monkeypatch, runs, jobs)
    published = []
    rc = _once(None, publisher=lambda *a, **k: published.append(a))
    assert rc == 0
    assert published[-1][:2] == ("completed", "success")
    got_runs, got_jobs = gate.collect("o/r", "sha", "t", event="pull_request")
    assert {r["event"] for r in got_runs} == {"pull_request"}
    ok, bad, _ = evaluate(gate.collect("o/r", "sha", "t")[1])
    assert not ok and "pytest_sql=failure" in bad


def _merge_group_last_signal_jobs(pytest_no_sql_status, pytest_no_sql_conclusion):
    runs = [
        {"name": "ci", "status": "in_progress", "id": 1},
        {"name": "codeql", "status": "completed", "id": 2},
        {"name": "validator", "status": "completed", "id": 3},
    ]
    jobs = [
        {"name": "pytest_no_sql", "status": pytest_no_sql_status,
         "conclusion": pytest_no_sql_conclusion, "workflow": "ci"},
        {"name": "pytest_sql", "status": "completed", "conclusion": "success", "workflow": "ci"},
        {"name": "ci_gate_signal", "status": "in_progress", "conclusion": "", "workflow": "ci"},
        {"name": "analyze / analyze (python)", "status": "completed",
         "conclusion": "success", "workflow": "codeql"},
        {"name": "validator_pass", "status": "completed", "conclusion": "skipped",
         "workflow": "validator"},
    ]
    return runs, jobs


def test_pending_treats_a_job_with_a_conclusion_as_finished():
    """The jobs API can leave status=in_progress after conclusion is set."""
    runs, jobs = _merge_group_last_signal_jobs("in_progress", "success")
    assert pending("merge_group", runs, jobs) == []


def test_the_last_signal_completes_the_check_after_a_just_finished_job_settles():
    """Reproduce the #587 merge-queue stall.

    On the #587 merge_group head 71c053af, pytest_no_sql completed at
    05:45:05Z and ci_gate_signal started at 05:45:06Z (needs already
    green). The last signal still printed
    'waiting: run ci=in_progress; job pytest_no_sql=in_progress' at
    05:45:09Z, published that as the required check, and exited. No
    later signal ran, so ci_gate stayed in_progress after every
    workflow had succeeded.
    """
    published = []
    seen = []
    slept = []

    def collector(repo, sha, token):
        seen.append(1)
        if len(seen) == 1:
            return _merge_group_last_signal_jobs("in_progress", "")
        return _merge_group_last_signal_jobs("completed", "success")

    rc = evaluate_once(
        "si4ai/the-mill",
        "71c053af",
        "token",
        "merge_group",
        collector=collector,
        publisher=lambda *a, **k: published.append(a),
        sleep=slept.append,
    )
    assert rc == 0
    assert len(seen) == 2
    assert slept == [SETTLE_SLEEP_S]
    assert published == [("completed", "success", "ci_gate ok")]


def test_the_last_signal_gives_up_after_bounded_settle_tries():
    published = []
    seen = []
    slept = []

    def collector(repo, sha, token):
        seen.append(1)
        return _merge_group_last_signal_jobs("in_progress", "")

    rc = evaluate_once(
        "si4ai/the-mill",
        "71c053af",
        "token",
        "merge_group",
        collector=collector,
        publisher=lambda *a, **k: published.append(a),
        sleep=slept.append,
    )
    assert rc == 0
    assert len(seen) == SETTLE_TRIES + 1
    assert slept == [SETTLE_SLEEP_S] * SETTLE_TRIES
    assert published[0][0] == "in_progress"
    assert "job pytest_no_sql=in_progress" in published[0][2]


def test_once_does_not_sleep_while_other_jobs_are_still_running():
    assert not lagging_unfinished(
        ["run ci=in_progress", "run codeql=in_progress",
         "job hidden_code_report=in_progress", "job select=in_progress",
         "job build_pack=in_progress", "job analyze / analyze (python)=in_progress",
         "job analyze / analyze (actions)=in_progress"]
    )
