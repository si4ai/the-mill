"""ci/gate.toml with the shared si4ai/.github tools/gate_plan.py (card 1485).

select plans the jobs and ci_gate judges them with the shared planner at
SHARED_PIN (tests/shared_github.py), reading this repo's ci/gate.toml.
"""
from __future__ import annotations

import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from tests import shared_gate as gp  # noqa: E402  # import after sys.path insert

CI = ROOT / ".github" / "workflows" / "ci.yml"
ALWAYS = sorted(gp.ALWAYS)
PR = {"EVENT_NAME": "pull_request", "PR_BASE_REF": "release/0.8.21", "PR_HEAD_REF": "card/x"}


def _jobs() -> dict:
    return yaml.safe_load(CI.read_text(encoding="utf-8"))["jobs"]


def _needs(planned, override=None):
    n = {j: {"result": "success" if j == "select" or j in planned else "skipped"} for j in _jobs()["ci_gate"]["needs"]}
    n.update(override or {})
    return n


def test_docs_only_card_pull_request_plans_the_always_on_jobs_and_text_checks():
    assert gp.plan({}, PR) == sorted(ALWAYS + ["analyze", "pr_text", "rco", "hidden_code_report"])


def test_hidden_code_report_runs_once_per_pull_request():
    # planned on every pull request (docs-only and the fold into main), and
    # not again on the merge queue, a push to main, a tag, or a manual run
    assert "hidden_code_report" not in ALWAYS
    assert "hidden_code_report" in gp.plan({}, PR)
    assert "hidden_code_report" in gp.plan({}, dict(PR, PR_BASE_REF="main", PR_HEAD_REF="release/0.8.21"))
    for env in (
        {"EVENT_NAME": "merge_group", "MQ_BASE_REF": "refs/heads/release/0.8.21"},
        {"EVENT_NAME": "merge_group", "MQ_BASE_REF": "refs/heads/main"},
        {"EVENT_NAME": "push", "PUSH_REF": "refs/heads/main"},
        {"EVENT_NAME": "push", "PUSH_REF": "refs/tags/v0.8.22"},
        {"EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/heads/main"},
    ):
        assert "hidden_code_report" not in gp.plan({}, env), env
    job = _jobs()["hidden_code_report"]
    assert job["needs"] == "select"
    assert job["if"] == "contains(fromJSON(needs.select.outputs.plan || '[]'), 'hidden_code_report')"


def test_selected_suites_follow_the_select_flags():
    got = gp.plan({"pytest_no_sql_run": "true", "pytest_sql_run": "false"}, PR)
    assert "pytest_no_sql_run" in got and "pytest_sql_run" not in got


def test_fold_into_main_adds_windows_validator_and_the_full_suites():
    fold = dict(PR, PR_BASE_REF="main", PR_HEAD_REF="release/0.8.21")
    got = gp.plan({}, fold)
    for job in ("pytest_windows", "validator_pass", "pytest_full_no_sql", "pytest_full_sql"):
        assert job in got, job
    # pytest_macos is dropped from the plan until hosted macos runners are reliable.
    assert "pytest_macos" not in got
    card_onto_main = gp.plan({}, dict(PR, PR_BASE_REF="main"))
    assert "pytest_windows" in card_onto_main and "validator_pass" in card_onto_main
    assert "pytest_macos" not in card_onto_main
    assert "pytest_full_no_sql" not in card_onto_main


def test_merge_queue_plan_has_no_pr_text_or_rco_and_validator_only_into_main():
    release = gp.plan({}, {"EVENT_NAME": "merge_group", "MQ_BASE_REF": "refs/heads/release/0.8.21"})
    assert release == sorted(ALWAYS + ["analyze"])
    main = gp.plan({}, {"EVENT_NAME": "merge_group", "MQ_BASE_REF": "refs/heads/main"})
    assert main == sorted(ALWAYS + ["analyze", "pytest_windows", "validator_pass"])


def test_push_to_main_and_tag_run_plans():
    # A push to main is a merge into main: Windows and the Validator pass
    # are planned there too (shared into_main rule).
    push = gp.plan({}, {"EVENT_NAME": "push", "PUSH_REF": "refs/heads/main"})
    assert push == sorted(ALWAYS + ["analyze", "pytest_windows", "rco", "validator_pass"])
    # A v* tag (release.yml calls ci.yml) reruns both full suites before publish.
    tag = gp.plan({}, {"EVENT_NAME": "push", "PUSH_REF": "refs/tags/v0.8.22"})
    assert tag == sorted(ALWAYS + ["analyze", "rco", "pytest_full_no_sql", "pytest_full_sql", "pytest_windows"])
    manual = gp.plan({}, {"EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/heads/main"})
    assert manual == sorted(ALWAYS + ["pytest_full_no_sql", "pytest_full_sql"])


def test_green_only_when_results_match_the_plan():
    planned = gp.plan({"pytest_no_sql_run": "true"}, PR)
    assert gp.judge(_needs(planned), planned) == []
    assert gp.judge(_needs(planned, {"pytest_no_sql_run": {"result": "failure"}}), planned)
    assert gp.judge(_needs(planned, {"pytest_no_sql_run": {"result": "cancelled"}}), planned)
    assert gp.judge(_needs(planned, {"pytest_no_sql_run": {"result": "skipped"}}), planned)
    assert gp.judge(_needs(planned, {"pytest_windows": {"result": "success"}}), planned)


def test_crashed_select_is_red_not_green_with_skips():
    needs = {j: {"result": "skipped"} for j in _needs([])}
    needs["select"] = {"result": "failure"}
    assert gp.judge(needs, None)


def test_a_planned_job_the_gate_does_not_need_is_red():
    planned = gp.plan({}, PR)
    needs = _needs(planned)
    del needs["pr_text"]
    assert any("pr_text" in p for p in gp.judge(needs, planned))


def test_ci_gate_needs_every_job_and_new_jobs_run_only_when_planned():
    jobs = _jobs()
    gate = jobs["ci_gate"]
    assert gate["if"] == "always()"
    assert set(gate["needs"]) == set(jobs) - {"ci_gate"}
    for name in ("pr_text", "analyze", "validator_pass", "rco"):
        assert jobs[name]["needs"] == "select", name
        assert jobs[name]["if"] == f"contains(fromJSON(needs.select.outputs.plan || '[]'), '{name}')", name


def test_the_always_on_jobs_keep_the_required_check_names_on_main():
    jobs = _jobs()
    for name in ("build_pack", "check_pack", "mill_cli_smoke", "pytest_sql", "pytest_no_sql", "pytest_windows", "analyze"):
        assert name in jobs, name
    # a job that uses a reusable workflow keeps its id, so `analyze / analyze (python)` is unchanged
    assert jobs["analyze"]["uses"].startswith("si4ai/.github/.github/workflows/codeql.yml@")


def test_no_workflow_publishes_ci_gate_from_the_jobs_api():
    assert not (ROOT / "ci" / "ci_gate.py").exists()
    for p in (ROOT / ".github" / "workflows").glob("*.yml"):
        text = "\n".join(ln for ln in p.read_text(encoding="utf-8").splitlines() if not ln.lstrip().startswith("#"))
        assert "ci_gate.py" not in text and "ci_gate_signal" not in text and "checks: write" not in text, p.name


def test_macos_is_dropped_from_the_plan():
    """pytest_macos stays in ci.yml but is not planned on any event until hosted macos runners are reliable."""
    job = _jobs()["pytest_macos"]
    assert job["runs-on"] == "macos-latest"
    assert "tools/ci-lock/ci-macos.txt" in str(job)
    assert job["steps"][-1]["run"] == 'python -m pytest tests -m "not sql"'
    assert "pytest_macos" not in gp.plan({}, PR)
    assert "pytest_macos" not in gp.plan({}, dict(PR, PR_BASE_REF="main"))
    assert "pytest_macos" not in gp.plan({}, {"EVENT_NAME": "merge_group", "MQ_BASE_REF": "refs/heads/main"})
    assert "pytest_macos" not in gp.plan({}, {"EVENT_NAME": "push", "PUSH_REF": "refs/heads/main"})
    assert "pytest_macos" not in gp.plan({}, {"EVENT_NAME": "push", "PUSH_REF": "refs/tags/v0.8.22"})
    assert "pytest_macos" not in gp.plan({}, dict(PR, PR_BASE_REF="main", PR_HEAD_REF="release/0.8.28"))
    assert "pytest_macos" not in gp.plan({}, {"EVENT_NAME": "merge_group", "MQ_BASE_REF": "refs/heads/main", "MQ_HEAD_REF": "release/0.8.28"})


def test_actionlint_runs_on_every_event():
    assert "actionlint" in ALWAYS
    assert "actionlint" in _jobs()["ci_gate"]["needs"]
