"""ci/gate.toml with the shared si4ai/.github tools/gate_plan.py (card 1485).

The shared core plans the jobs and ci_gate judges them with the shared
planner at SHARED_PIN (tests/shared_github.py), reading this repo's ci/gate.toml.
"""
from __future__ import annotations

import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from tests import shared_gate as gp  # noqa: E402  # import after sys.path insert
from tests.shared_github import SHARED_PIN  # noqa: E402  # import after sys.path insert

CI = ROOT / ".github" / "workflows" / "ci.yml"
ALWAYS = sorted(gp.ALWAYS)
PR = {"EVENT_NAME": "pull_request", "PR_BASE_REF": "release/0.8.21", "PR_HEAD_REF": "card/x"}


def _load(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _on(workflow: dict) -> dict:
    return workflow.get("on", workflow.get(True))


def _jobs() -> dict:
    return _load(CI)["jobs"]


def _needs(planned, override=None):
    n = {j: {"result": "success" if j == "core" or j in planned else "skipped"} for j in _jobs()["ci_gate"]["needs"]}
    n.update(override or {})
    return n


def test_docs_only_card_pull_request_plans_the_always_on_jobs_and_text_checks():
    assert gp.plan({}, PR) == sorted(ALWAYS + ["analyze", "rco", "pytest_windows"])
    # PR title and body edits are checked by the separate pr_text workflow only.
    assert "edited" in _on(_load(CI.parent / "pr_text.yml"))["pull_request"]["types"]
    assert "edited" not in _on(_load(CI))["pull_request"]["types"]
    assert "pr_text" not in _jobs()


def test_shared_core_scans_hidden_code_and_hygiene_on_every_event():
    for env in (
        PR,
        dict(PR, PR_BASE_REF="main", PR_HEAD_REF="release/0.8.21"),
        {"EVENT_NAME": "merge_group", "MQ_BASE_REF": "refs/heads/release/0.8.21"},
        {"EVENT_NAME": "push", "PUSH_REF": "refs/heads/main"},
        {"EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/heads/main"},
    ):
        got = gp.plan({}, env)
        assert "hidden_code" in got and "hygiene" in got, env
    jobs = _jobs()
    assert "hidden_code_report" not in jobs
    assert jobs["core"]["uses"] == f"si4ai/.github/.github/workflows/ci-core.yml@{SHARED_PIN}"


def test_selected_suites_follow_the_select_flags():
    got = gp.plan({}, PR)
    jobs = _jobs()
    for name in ("pytest_no_sql_run", "pytest_sql_run"):
        assert name in got
        assert "mill_select" in jobs[name]["needs"]
        assert f"needs.mill_select.outputs.{name} == 'true'" in jobs[name]["if"]


def test_fold_into_main_adds_windows_validator_and_the_full_suites():
    fold = dict(PR, PR_BASE_REF="main", PR_HEAD_REF="release/0.8.21")
    got = gp.plan({}, fold)
    for job in ("pytest_windows", "mill_windows", "validator", "validator_pass", "pytest_full_no_sql", "pytest_full_sql"):
        assert job in got, job
    assert "pytest_macos" not in got
    card_onto_main = gp.plan({}, dict(PR, PR_BASE_REF="main"))
    assert "pytest_windows" in card_onto_main and "mill_windows" in card_onto_main
    assert "validator_pass" in card_onto_main
    assert "pytest_macos" not in card_onto_main
    assert "pytest_full_no_sql" not in card_onto_main


def test_merge_queue_plan_has_no_pr_text_or_rco_and_validator_only_into_main():
    release = gp.plan({}, {"EVENT_NAME": "merge_group", "MQ_BASE_REF": "refs/heads/release/0.8.21"})
    assert release == sorted(ALWAYS + ["analyze", "pytest_windows"])
    main = gp.plan({}, {"EVENT_NAME": "merge_group", "MQ_BASE_REF": "refs/heads/main"})
    assert main == sorted(ALWAYS + ["analyze", "pytest_windows", "mill_windows", "validator", "validator_pass"])


def test_push_to_main_and_tag_run_plans():
    push = gp.plan({}, {"EVENT_NAME": "push", "PUSH_REF": "refs/heads/main"})
    assert push == sorted(ALWAYS + ["analyze", "pytest_windows", "mill_windows", "rco", "validator", "validator_pass"])
    tag = gp.plan({}, {"EVENT_NAME": "push", "PUSH_REF": "refs/tags/v0.8.22"})
    assert tag == sorted(ALWAYS + ["analyze", "rco", "pytest", "pack", "pytest_full_no_sql", "pytest_full_sql", "pytest_windows", "mill_windows"])
    manual = gp.plan({}, {"EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/heads/main"})
    assert manual == sorted(ALWAYS + ["pytest", "pack", "codeql_python", "codeql_actions", "pytest_full_no_sql", "pytest_full_sql"])


def test_green_only_when_results_match_the_plan():
    planned = [j for j in gp.plan({}, PR) if j != "pytest_sql_run"]
    judge = gp._shared.judge_caller
    assert judge(_needs(planned), planned, "true") == []
    assert judge(_needs(planned, {"pytest_no_sql_run": {"result": "failure"}}), planned, "true")
    assert judge(_needs(planned, {"pytest_no_sql_run": {"result": "cancelled"}}), planned, "true")
    assert judge(_needs(planned, {"pytest_no_sql_run": {"result": "skipped"}}), planned, "true")
    assert judge(_needs(planned, {"pytest_sql_run": {"result": "success"}}), planned, "true")
    assert judge(_needs(planned), planned, "false")


def test_crashed_select_is_red_not_green_with_skips():
    needs = {j: {"result": "skipped"} for j in _needs([])}
    needs["core"] = {"result": "failure"}
    assert gp._shared.judge_caller(needs, None, "false")


def test_a_planned_job_the_gate_does_not_need_is_red():
    planned = gp.plan({}, PR)
    needs = _needs(planned)
    del needs["rco"]
    assert any("rco" in p for p in gp._shared.judge_caller(needs, planned, "true"))


def test_ci_gate_needs_every_job_and_new_jobs_run_only_when_planned():
    jobs = _jobs()
    gate = jobs["ci_gate"]
    assert gate["if"] == "always()"
    assert set(gate["needs"]) == set(jobs) - {"ci_gate"}
    for name in set(jobs) - {"core", "ci_gate"}:
        assert "core" in jobs[name]["needs"], name
        assert "needs.core.outputs.pre_ci_ok == 'true'" in jobs[name]["if"], name
        if name != "protocol_conformance":
            assert f"contains(fromJSON(needs.core.outputs.plan || '[]'), '{name}')" in jobs[name]["if"], name


def test_the_always_on_jobs_keep_the_required_check_names_on_main():
    jobs = _jobs()
    for name in ("build_pack", "check_pack", "mill_cli_smoke", "pytest_sql", "pytest_no_sql", "analyze"):
        assert name in jobs, name
    # main still requires the check named pytest_windows; the full mill Windows suite keeps that name.
    assert jobs["mill_windows"]["name"] == "pytest_windows"
    # a job that uses a reusable workflow keeps its id
    assert jobs["analyze"]["uses"].startswith("si4ai/.github/.github/workflows/codeql.yml@")


def test_no_workflow_publishes_ci_gate_from_the_jobs_api():
    assert not (ROOT / "ci" / "ci_gate.py").exists()
    for p in (ROOT / ".github" / "workflows").glob("*.yml"):
        text = "\n".join(ln for ln in p.read_text(encoding="utf-8").splitlines() if not ln.lstrip().startswith("#"))
        assert "ci_gate.py" not in text and "ci_gate_signal" not in text and "checks: write" not in text, p.name


def test_macos_is_dropped_from_the_plan():
    """macOS and Linux ARM64 run in the separate daily non-blocking workflow."""
    jobs = _jobs()
    assert "pytest_macos" not in jobs and "pytest_linux_arm64" not in jobs
    daily = _load(CI.parent / "pytest-os.yml")
    expected = {"contents": "read", "actions": "read", "checks": "read", "pull-requests": "read"}
    assert daily["permissions"] == expected
    job = daily["jobs"]["pytest_os"]
    assert job["permissions"] == expected
    assert job["uses"] == f"si4ai/.github/.github/workflows/pytest_os.yml@{SHARED_PIN}"
    assert job["with"]["daily_os_check"] is True
    assert "if" not in job and "needs" not in job
    assert "pytest_os" not in jobs["ci_gate"]["needs"]
    assert not (CI.parent / "macos-check.yml").exists()
    for env in (
        PR,
        dict(PR, PR_BASE_REF="main"),
        {"EVENT_NAME": "merge_group", "MQ_BASE_REF": "refs/heads/main"},
        {"EVENT_NAME": "push", "PUSH_REF": "refs/heads/main"},
        {"EVENT_NAME": "push", "PUSH_REF": "refs/tags/v0.8.22"},
    ):
        got = gp.plan({}, env)
        assert "pytest_macos" not in got and "pytest_linux_arm64" not in got


def test_actionlint_runs_on_every_event():
    assert "actionlint" in ALWAYS
    assert "core" in _jobs()["ci_gate"]["needs"]
