"""Card 1520: ci.yml only calls the shared skip logic in si4ai/.github; it keeps no copy."""
from __future__ import annotations

import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from tests.shared_github import SHARED_PIN  # noqa: E402  # import after sys.path insert

WF = ROOT / ".github" / "workflows"
JOBS = yaml.safe_load((WF / "ci.yml").read_text(encoding="utf-8"))["jobs"]
SELECTED = ("pytest_no_sql_run", "pytest_sql_run")


def test_no_local_copy_of_the_skip_logic():
    assert not (ROOT / "ci" / "reuse_pass.py").exists()


def test_reuse_job_calls_the_shared_action_at_the_pin_read_only():
    job = JOBS["reuse"]
    assert job["permissions"] == {"contents": "read", "actions": "read", "checks": "read", "pull-requests": "read"}
    (step,) = job["steps"]
    assert step["uses"] == f"si4ai/.github/.github/actions/reuse-pass@{SHARED_PIN}"
    assert step["with"]["jobs"].split() == list(SELECTED)
    assert "never-base" not in step["with"], "the default never-base (main) must stand"


def test_only_the_selected_linux_jobs_can_skip_and_they_record_their_key():
    for name in SELECTED:
        job = JOBS[name]
        assert "reuse" in job["needs"]
        assert job["if"] == f"needs.select.outputs.{name} == 'true' && fromJSON(needs.reuse.outputs.passed).{name} == ''"
        keys = [s for s in job["steps"] if str(s.get("uses", "")).startswith("si4ai/.github/.github/actions/reuse-key@")]
        assert len(keys) == 1 and keys[0]["with"] == {"job": name}
        assert keys[0]["uses"].endswith(SHARED_PIN)
        names = [s.get("name") for s in job["steps"]]
        assert "${{ steps.%s.outputs.key }}" % keys[0]["id"] in names
    for name in ("pytest_windows", "pytest_full_no_sql", "pytest_full_sql", "precheck"):
        assert "reuse" not in str(JOBS[name].get("needs")) + str(JOBS[name].get("if")), name


def test_the_required_wrappers_accept_skipped_only_with_a_link():
    for wrapper, run in (("pytest_sql", "pytest_sql_run"), ("pytest_no_sql", "pytest_no_sql_run")):
        job = JOBS[wrapper]
        assert "reuse" in job["needs"]
        env = job["steps"][0]["env"]
        assert env["REUSED"].endswith(f"fromJSON(needs.reuse.outputs.passed).{run} || '' }}}}")
        script = job["steps"][0]["run"]
        assert '[ "$RUN_RESULT" = skipped ] && [ -n "$REUSED" ]' in script


def test_ci_gate_judges_with_the_shared_tools_and_the_reuse_evidence():
    """The one gate job checks out si4ai/.github at SHARED_PIN and passes the
    reuse outputs to the shared judge, which proves a reused skip again."""
    job = yaml.safe_load((WF / "ci.yml").read_text(encoding="utf-8"))["jobs"]["ci_gate"]
    assert "reuse" in job["needs"]
    co = [s for s in job["steps"] if s.get("with", {}).get("repository") == "si4ai/.github"]
    assert len(co) == 1 and co[0]["with"]["ref"] == SHARED_PIN
    judge = job["steps"][-1]
    # card 1632: ci_gate judges through ci/protocol_gate.py, which adds
    # protocol_conformance to the plan when protocol_select selected it
    # and then calls the shared judge unchanged.
    assert judge["run"] == "python3 ci/protocol_gate.py"
    wrapper = (WF.parents[1] / "ci" / "protocol_gate.py").read_text(encoding="utf-8")
    assert "gate_plan.py" in wrapper and '"judge"' in wrapper
    assert judge["env"]["REUSED"] == "${{ needs.reuse.outputs.passed }}"
    assert judge["env"]["REUSE_KEYS"] == "${{ needs.reuse.outputs.keys }}"
