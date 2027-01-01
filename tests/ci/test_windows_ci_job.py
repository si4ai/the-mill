"""pytest_windows runs the full suite only on merges into main and blocks there."""
from __future__ import annotations

import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from tests import shared_gate as gate_plan  # noqa: E402  # import after sys.path insert

CI = ROOT / ".github" / "workflows" / "ci.yml"


def test_pytest_windows_job_shape():
    data = yaml.safe_load(CI.read_text(encoding="utf-8"))
    job = data["jobs"]["mill_windows"]
    assert job["runs-on"] == "windows-latest"
    # planned by the shared into_main rule (ci/gate.toml), not by a select flag
    assert job["name"] == "pytest_windows"
    assert "contains(fromJSON(needs.core.outputs.plan || '[]'), 'mill_windows')" in job["if"]
    assert "needs.core.outputs.pre_ci_ok == 'true'" in job["if"]
    assert "continue-on-error" not in job
    assert job["timeout-minutes"] == 60
    assert job["defaults"]["run"]["shell"] == "bash"
    assert job["env"]["NODE_SHA256"] == "158f7685b44de51f6c0df1d153526cbcd3e1bc739a8dfc607721cef75de9e541"
    assert job["env"]["MYSQL_SHA256"] == "b96b13299bd0e74deaf543ae77d7aea5dac57bfae24ae30902d8899912a43382"
    blob = yaml.dump(job)
    assert "python-version: '3.13'" in blob or 'python-version: "3.13"' in blob
    assert "tools/ci-lock/ci-windows.txt" in blob
    assert 'tests -m "not sql"' in blob
    assert "tests -m sql" in blob
    assert "cdn.mysql.com/Downloads/MySQL-8.4/" in blob
    assert "node-v24.21.0-win-x64.zip" in blob or "${NODE_VERSION}-win-x64.zip" in blob


def test_select_and_gate_wire_windows():
    text = CI.read_text(encoding="utf-8")
    assert "pytest_windows: ${{ steps.select.outputs.pytest_windows }}" in text
    data = yaml.safe_load(text)
    assert "pytest_windows" not in data["jobs"]
    assert "core" in data["jobs"]["ci_gate"]["needs"]
    assert "mill_windows" in data["jobs"]["ci_gate"]["needs"]
    for env, expected in (
        ({"EVENT_NAME": "pull_request", "PR_BASE_REF": "main"}, True),
        ({"EVENT_NAME": "merge_group", "MQ_BASE_REF": "refs/heads/main"}, True),
        ({"EVENT_NAME": "push", "PUSH_REF": "refs/heads/main"}, True),
        ({"EVENT_NAME": "pull_request", "PR_BASE_REF": "release/0.8.21"}, False),
        ({"EVENT_NAME": "push", "PUSH_REF": "refs/heads/release/0.8.22"}, False),
    ):
        assert ("mill_windows" in gate_plan.plan({}, env)) is expected
    # planned (so ci_gate needs it green) exactly when select says main-bound
    # planned on every merge into main whatever select says, so a wrong flag is red
    assert "pytest_windows" in gate_plan.plan({}, {"EVENT_NAME": "pull_request", "PR_BASE_REF": "main"})
    assert "pytest_windows" in gate_plan.plan({}, {"EVENT_NAME": "merge_group", "MQ_BASE_REF": "refs/heads/main"})
    assert "pytest_windows" in gate_plan.plan({}, {"EVENT_NAME": "pull_request", "PR_BASE_REF": "release/0.8.21"})
    # a push to main is a merge into main too (shared into_main rule)
    assert "pytest_windows" in gate_plan.plan({}, {"EVENT_NAME": "push", "PUSH_REF": "refs/heads/main"})
    assert "pytest_windows" in gate_plan.plan({}, {"EVENT_NAME": "push", "PUSH_REF": "refs/heads/release/0.8.22"})


def test_windows_workflow_has_no_forbidden_address():
    """The official MySQL zip version looks like an IPv4 literal; keep it split."""
    sys.path.insert(0, str(ROOT / "tools"))
    import check_pack as cp  # noqa: E402  # import after sys.path insert

    text = CI.read_text(encoding="utf-8")
    assert not cp.text_has_forbidden_address(text)
    job = __import__("yaml").safe_load(text)["jobs"]["mill_windows"]
    assert job["env"]["MYSQL_SERIES"] == "8.4"
    assert job["env"]["MYSQL_REV"] == "13.1"
    assert "mysql-${MYSQL_SERIES}.${MYSQL_REV}-winx64" in text
