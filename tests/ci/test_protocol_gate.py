"""Card 1632: the path-filtered SPIN + wake/hold protocol job and its ci_gate verdicts."""

from __future__ import annotations

import ast
import fnmatch
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from tests.shared_github import shared_tools

ROOT = Path(__file__).resolve().parents[2]
CI = ROOT / ".github" / "workflows" / "ci.yml"
JOBS = yaml.safe_load(CI.read_text(encoding="utf-8"))["jobs"]

CONFORMANCE_TESTS = (
    "tests/server/test_wake_lease_races_887_888.py",
    "tests/server/test_wake_lease_F144.py",
    "tests/server/test_unread_wake_retry_1005.py",
    "tests/server/test_wake_row_after_post.py",
    "tests/server/records/test_hold_key_1267.py",
    "tests/server/records/test_reset_releases_holds_842.py",
    "tests/server/records/test_reset_live_session_882.py",
    "tests/server/records/test_name.py",
    "tests/server/records/test_join_retire_isolation_906.py",
    "tests/server/test_sync_ack_831.py",
    "tests/client/test_retire_desk_admin_880.py",
    "tests/install/test_spin_edge_product_916.py",
    "tests/server/test_stale_sweep.py",
)


def _filter_script() -> str:
    steps = JOBS["protocol_select"]["steps"]
    run = [s["run"] for s in steps if s.get("id") == "filter"]
    assert len(run) == 1
    body = run[0].split("python3 - <<'PY'\n", 1)[1]
    return body.rsplit("PY", 1)[0]


def _patterns() -> list[str]:
    block = _filter_script().split("patterns = ", 1)[1].split("]", 1)[0] + "]"
    return ast.literal_eval(block)


def _selected(paths: list[str]) -> bool:
    pats = _patterns()
    return any(fnmatch.fnmatch(path, p) for path in paths for p in pats)


def test_protocol_select_always_runs_and_reports_run():
    job = JOBS["protocol_select"]
    assert job["needs"] == ["core"]
    assert "needs.core.outputs.pre_ci_ok == 'true'" in job["if"]
    assert "contains(fromJSON(needs.core.outputs.plan || '[]'), 'protocol_select')" in job["if"]
    assert job["outputs"]["selected"] == "${{ steps.filter.outputs.selected }}"


def test_path_filter_covers_models_wake_hold_code_tests_and_gate_files():
    for path in (
        "verify/spin/wake.pml",
        "verify/spin/holds.pml",
        "verify/spin/run.sh",
        "tools/check_spin_edges.py",
        "agent_coord/server/wake/lease_gate.py",
        "agent_coord/server/wake_lease.py",
        "agent_coord/server/records/hold.py",
        "agent_coord/server/records/stale_sweep.py",
        "agent_coord/server/score_tick.py",
        "tests/server/test_stale_sweep.py",
        "agent_coord/server/sql/sp_hold.sql",
        "agent_coord/server/sql/sp_push.sql",
        "agent_coord/server/push/fanout.py",
        "agent_coord/server/asgi/ws_endpoint.py",
        "tests/server/test_push_expire_sweep.py",
        "agent_coord/client/hold.py",
        "agent_coord/client/wake_cli.py",
        "tests/server/records/test_hold_key_1267.py",
        *CONFORMANCE_TESTS,
        ".github/workflows/ci.yml",
        "ci/gate.toml",
        "ci/protocol_gate.py",
        "tests/ci/test_protocol_gate.py",
    ):
        assert _selected([path]), path
    for path in ("README.md", "docs/dev/CHECKS-AND-TOOLS.md", "agent_coord/server/records/mail.py",
                 "agent_coord/server/score_series.py", "tests/server/test_mail_rows.py"):
        assert not _selected([path]), path


def test_every_spin_token_test_is_a_protocol_path_and_runs_in_the_job():
    token = re.compile(r"\bSPIN\s+[A-Za-z][A-Za-z0-9_]*\b")
    carriers = sorted(
        str(p.relative_to(ROOT)).replace("\\", "/")
        for p in (ROOT / "tests").rglob("test_*.py")
        if token.search(p.read_text(encoding="utf-8", errors="replace"))
    )
    assert carriers, "no product test carries a SPIN <id> token"
    runs = " ".join(str(s.get("run", "")) for s in JOBS["protocol_conformance"]["steps"])
    for path in carriers:
        assert path in CONFORMANCE_TESTS, path
        assert path in runs, path
        assert _selected([path]), path


def test_protocol_conformance_runs_only_when_selected_and_checks_spin():
    job = JOBS["protocol_conformance"]
    assert job["if"].endswith("needs.protocol_select.outputs.selected == 'true'")
    assert "needs.core.outputs.pre_ci_ok == 'true'" in job["if"]
    assert "protocol_select" in job["needs"]
    runs = [str(s.get("run", "")) for s in job["steps"]]
    assert sum("verify/spin/run.sh" in r for r in runs) == 1
    assert any("tools/check_spin_edges.py" in r for r in runs)
    assert "mysql" in job["services"]


def test_ci_gate_needs_both_protocol_jobs_and_uses_the_protocol_gate():
    gate = JOBS["ci_gate"]
    assert "protocol_select" in gate["needs"] and "protocol_conformance" in gate["needs"]
    judge = [s for s in gate["steps"] if s.get("name") == "judge caller gate"]
    assert len(judge) == 1 and judge[0]["run"] == "python3 ci/protocol_gate.py --caller"
    import tomllib
    cfg = tomllib.loads((ROOT / "ci" / "gate.toml").read_text(encoding="utf-8"))
    assert "protocol_select" in cfg["always"]
    assert "protocol_conformance" not in cfg["always"]


def test_filter_script_avoids_capitalized_python_literals():
    assert not re.search(r"\b(True|False|None)\b", _filter_script())


def _run_filter(tmp_path: Path, env: dict) -> str:
    out = tmp_path / "gh_output"
    out.write_text("", encoding="utf-8")
    full = dict(os.environ, GITHUB_OUTPUT=str(out), **env)
    proc = subprocess.run([sys.executable, "-c", _filter_script()], cwd=ROOT, env=full,
                          capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    line = [ln for ln in out.read_text(encoding="utf-8").splitlines() if ln.startswith("selected=")]
    assert len(line) == 1, out.read_text(encoding="utf-8")
    return line[0].split("=", 1)[1]


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, text=True).stdout.strip()


def _commit_changing(name: str) -> str | None:
    log = _git("log", "--format=%H", "--diff-filter=M", "-1", "HEAD", "--", name)
    return log or None


def test_filter_selects_a_protocol_change_on_push(tmp_path):
    head = _commit_changing("verify/spin/run.sh")
    if head is None:
        pytest.skip("no commit in history modifies verify/spin/run.sh")
    base = _git("rev-parse", head + "^")
    assert _run_filter(tmp_path, {"EVENT_NAME": "push", "PUSH_BEFORE": base, "PUSH_SHA": head}) == "true"


def test_filter_skips_an_unrelated_change_on_push(tmp_path):
    head = _commit_changing("LICENSE")
    if head is None:
        pytest.skip("no commit in history modifies only LICENSE")
    base = _git("rev-parse", head + "^")
    changed = _git("diff", "--name-only", base, head).splitlines()
    if _selected(changed):
        pytest.skip("that LICENSE commit also touched a protocol path")
    assert _run_filter(tmp_path, {"EVENT_NAME": "push", "PUSH_BEFORE": base, "PUSH_SHA": head}) == "false"


def test_filter_runs_the_job_when_there_is_no_usable_base(tmp_path):
    head = _git("rev-parse", "HEAD")
    assert _run_filter(tmp_path, {"EVENT_NAME": "push", "PUSH_BEFORE": "0" * 40, "PUSH_SHA": head}) == "true"
    assert _run_filter(tmp_path, {"EVENT_NAME": "workflow_dispatch"}) == "true"
    assert _run_filter(tmp_path, {"EVENT_NAME": "merge_group", "MQ_BASE": "", "MQ_HEAD": head}) == "true"


def _gate(needs: dict, plan: list[str] | None) -> int:
    shared_tools()
    env = dict(os.environ, NEEDS=json.dumps(needs), PLAN="" if plan is None else json.dumps(plan))
    proc = subprocess.run([sys.executable, "ci/protocol_gate.py"], cwd=ROOT, env=env,
                          capture_output=True, text=True)
    return proc.returncode


def _needs(run: str, conformance: str, select: str = "success") -> dict:
    return {
        "select": {"result": "success"},
        "reuse": {"result": "success"},
        "build_pack": {"result": "success"},
        "protocol_select": {"result": select, "outputs": {"selected": run}},
        "protocol_conformance": {"result": conformance},
    }


PLAN = ["reuse", "build_pack", "protocol_select"]


def test_skip_is_green_when_no_protocol_path_changed():
    assert _gate(_needs("false", "skipped"), PLAN) == 0


def test_success_is_green_when_selected():
    assert _gate(_needs("true", "success"), PLAN) == 0


@pytest.mark.parametrize("result", ["failure", "cancelled", "skipped"])
def test_selected_protocol_job_must_succeed(result):
    assert _gate(_needs("true", result), PLAN) == 1


def test_protocol_job_that_ran_unselected_is_red():
    assert _gate(_needs("false", "success"), PLAN) == 1


@pytest.mark.parametrize("select", ["failure", "cancelled"])
def test_failed_protocol_select_is_red(select):
    assert _gate(_needs("false", "skipped", select=select), PLAN) == 1


def test_missing_plan_is_red():
    assert _gate(_needs("false", "skipped"), None) == 1


def _caller_gate(selected: str = "true", suite: str = "success", core_ok: str = "true",
                 selector: str = "success", protocol: str = "false", conformance: str = "skipped") -> int:
    shared_tools()
    needs = {
        "core": {"result": "success"},
        "mill_select": {"result": selector, "outputs": {"pytest_sql_run": selected, "pytest_no_sql_run": selected}},
        "pytest_sql_run": {"result": suite},
        "pytest_no_sql_run": {"result": suite},
        "protocol_select": {"result": "success", "outputs": {"selected": protocol}},
        "protocol_conformance": {"result": conformance},
    }
    plan = ["mill_select", "pytest_sql_run", "pytest_no_sql_run", "protocol_select"]
    env = dict(os.environ, NEEDS=json.dumps(needs), PLAN=json.dumps(plan), CORE_OK=core_ok)
    proc = subprocess.run([sys.executable, "ci/protocol_gate.py", "--caller"], cwd=ROOT, env=env,
                          capture_output=True, text=True)
    return proc.returncode


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({}, 0),
        ({"selected": "false", "suite": "skipped"}, 0),
        ({"suite": "skipped"}, 1),
        ({"suite": "failure"}, 1),
        ({"suite": "cancelled"}, 1),
        ({"selected": "false", "suite": "success"}, 1),
        ({"selected": "", "suite": "skipped"}, 1),
        ({"selector": "failure", "selected": "false", "suite": "skipped"}, 1),
        ({"core_ok": "false"}, 1),
        ({"protocol": "true", "conformance": "success"}, 0),
        ({"protocol": "true", "conformance": "skipped"}, 1),
        ({"protocol": "false", "conformance": "success"}, 1),
    ],
)
def test_caller_gate_follows_mill_and_protocol_selection(kwargs, expected):
    assert _caller_gate(**kwargs) == expected


def test_path_filter_selects_sweep_only_changes():
    """Card #1735: a sweep-only change selects protocol_conformance."""
    for path in (
        "agent_coord/server/records/stale_sweep.py",
        "agent_coord/server/score_tick.py",
        "tests/server/test_stale_sweep.py",
    ):
        assert _selected([path]), f"sweep-only change to {path} must trigger protocol_conformance"
