"""Card 1520: ci.yml delegates reuse to the shared si4ai/.github ci-core.yml; it keeps no copy."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from tests.shared_github import SHARED_PIN  # noqa: E402  # import after sys.path insert

WF = ROOT / ".github" / "workflows"
JOBS = yaml.safe_load((WF / "ci.yml").read_text(encoding="utf-8"))["jobs"]
SELECTED = ("pytest_no_sql_run", "pytest_sql_run")


def test_no_local_copy_of_the_skip_logic():
    assert not (ROOT / "ci" / "reuse_pass.py").exists()


def test_core_owns_reuse_at_the_pin_read_only():
    import tomllib

    assert "reuse" not in JOBS
    core = JOBS["core"]
    assert core["uses"] == f"si4ai/.github/.github/workflows/ci-core.yml@{SHARED_PIN}"
    for permission in ("contents", "actions", "checks", "pull-requests"):
        assert core["permissions"][permission] == "read"
    cfg = tomllib.loads((ROOT / "ci" / "gate.toml").read_text(encoding="utf-8"))
    assert "reuse" in cfg["always"]


def test_selected_linux_jobs_run_whenever_mill_select_selects_them():
    # The caller gate has no reuse exception: a selected mill suite must succeed.
    for name in SELECTED:
        job = JOBS[name]
        assert job["needs"] == ["core", "mill_select", "build_pack"]
        assert f"needs.mill_select.outputs.{name} == 'true'" in job["if"]
        assert "reuse" not in job["if"]
    for name in ("mill_windows", "pytest_full_no_sql", "pytest_full_sql", "precheck"):
        assert "reuse" not in str(JOBS[name].get("needs")) + str(JOBS[name].get("if")), name


@pytest.mark.skipif(sys.platform == "win32", reason="workflow wrapper runs in bash")
@pytest.mark.parametrize("wrapper", ["pytest_sql", "pytest_no_sql"])
@pytest.mark.parametrize(
    ("select", "selected", "run", "green"),
    [
        ("success", "true", "success", True),
        ("success", "false", "skipped", True),
        ("success", "true", "skipped", False),
        ("success", "true", "failure", False),
        ("failure", "", "skipped", False),
        ("skipped", "false", "skipped", False),
    ],
)
def test_the_required_wrappers_fail_closed(wrapper, select, selected, run, green):
    job = JOBS[wrapper]
    assert job["needs"] == ["core", "mill_select", wrapper + "_run"]
    step = job["steps"][0]
    env = dict(os.environ, SELECT_RESULT=select, SELECTED=selected, RUN_RESULT=run)
    proc = subprocess.run(["bash", "-e", "-c", step["run"]], env=env, capture_output=True, text=True)
    assert (proc.returncode == 0) is green, proc.stderr


def test_ci_gate_judges_with_the_shared_tools_and_the_core_result():
    job = JOBS["ci_gate"]
    assert "core" in job["needs"]
    co = [s for s in job["steps"] if s.get("with", {}).get("repository") == "si4ai/.github"]
    assert len(co) == 1 and co[0]["with"]["ref"] == SHARED_PIN
    judge = next(s for s in job["steps"] if s.get("name") == "judge caller gate")
    assert judge["run"] == "python3 ci/protocol_gate.py --caller"
    wrapper = (ROOT / "ci" / "protocol_gate.py").read_text(encoding="utf-8")
    assert "gate_plan.py" in wrapper and '"judge", "--caller"' in wrapper
    assert judge["env"]["CORE_OK"] == "$" + "{{ needs.core.outputs.core_ok }}"
