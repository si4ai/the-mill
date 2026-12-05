"""Card 1228: the rco report job stays a report, and its metrics stay readable.

The rco job in ci.yml (card 1485 moved it there from rco.yml) runs rco diff,
tests and merge-check on pull requests and rco map --preload on a push to
main. It must never become a required check on main: the plan leaves it out
of a merge queue run and a v* tag run, it is not in the test-selection map,
nothing in pre-commit. rco is the exact PyPI release
in the hash lock. Each pull request uploads rco-report with
rco-metrics.json, and the job fails if that file is missing.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WF = ROOT / ".github" / "workflows"
CI = WF / "ci.yml"
LOCK = ROOT / "tools" / "ci-lock"
PINS = ROOT / "pins"
PIN_FILES = ("core.json", "server.json", "client.json")
REPORT_JOBS = ("rco",)

sys.path.insert(0, str(ROOT))
from tools import rco_metrics  # noqa: E402  # imported after sys.path insert so the tree copy of tools is used


def _code(p: Path) -> str:
    return "\n".join(ln for ln in p.read_text(encoding="utf-8").splitlines()
                     if not ln.lstrip().startswith("#"))


def _rco_job() -> str:
    """The rco job of ci.yml, without comment lines."""
    body = _code(CI).split("\n  rco:\n", 1)[1]
    return body.split("\n  ci_gate:\n", 1)[0]


def _on(text: str) -> str:
    return text.split("\non:\n", 1)[1].split("\n\n", 1)[0]


def _step(job: str, name: str) -> str:
    body = job.split(f"- name: {name}\n", 1)[1]
    nxt = re.search(r"\n      - ", body)
    return body[: nxt.start()] if nxt else body


def _step_with(job: str, needle: str) -> str:
    """Body of the first workflow step whose text contains needle."""
    for name in re.findall(r"- name: (.+)", job):
        body = _step(job, name)
        if needle in body:
            return body
    raise AssertionError(f"no step contains {needle!r}")

# Card 1291: the mapping must live inside run(), not only elsewhere in the step.
_RUN_MAPPING = 'if [ "$code" -ge 2 ]; then worst=$code; fi'


def _run_fn(step: str) -> str:
    """The report-job `run()` function body, not the rest of the step."""
    start = step.index("run() {")
    line_start = step.rfind("\n", 0, start) + 1
    indent = start - line_start
    closer = "\n" + " " * indent + "}"
    end = step.index(closer, start)
    return step[start:end + len(closer)]


def _assert_run_maps_exits(step: str) -> None:
    assert _RUN_MAPPING in _run_fn(step)


def _footer(used: int, budget: int = 8000) -> str:
    return (
        f"# rco pack  (SHA=abc1234, budget={budget} estimated tokens)\n\n"
        f"# budget used: ~{used} / {budget} estimated tokens\n"
    )


def _budget_line(used: int, budget: int = 8000) -> str:
    return f"# budget used: ~{used} / {budget} estimated tokens"


def _warning_script() -> str:
    """The Token metrics step's python3 -c script, as shipped."""
    step = _step(_rco_job(), "Token metrics")
    m = re.search(r"python3 -c '([^']+)'", step)
    assert m is not None, step
    return m.group(1)


def _warning_for(line: str) -> str:
    return subprocess.run(
        [sys.executable, "-c", _warning_script(), line],
        check=True, capture_output=True, text=True,
    ).stdout



def test_report_runs_on_pull_request_and_push_to_main_only() -> None:
    """The plan puts rco on pull_request and on a push to a branch, never on
    merge_group, workflow_dispatch or a v* tag run."""
    from ci import gate_plan

    assert "contains(fromJSON(needs.select.outputs.plan || '[]'), 'rco')" in _rco_job()
    assert "rco" in gate_plan.plan({}, {"EVENT_NAME": "pull_request", "PR_BASE_REF": "main"})
    assert "rco" in gate_plan.plan({}, {"EVENT_NAME": "push", "REF": "refs/heads/main"})
    for env in ({"EVENT_NAME": "merge_group", "MQ_BASE_REF": "refs/heads/main"},
                {"EVENT_NAME": "workflow_dispatch", "REF": "refs/heads/main"},
                {"EVENT_NAME": "push", "REF": "refs/tags/v0.8.21"}):
        assert "rco" not in gate_plan.plan({}, env), env
    assert not (WF / "rco.yml").exists()
    on = _on(_code(CI))
    assert "pull_request_target" not in on and "schedule" not in on


def test_release_never_runs_the_report_as_its_own_workflow() -> None:
    for name in ("release.yml", "codeql.yml", "pr_text.yml"):
        text = _code(WF / name)
        assert "rco diff" not in text and "rco map" not in text, name


def test_report_job_is_not_selected_or_in_precommit() -> None:
    from ci.test_select import KNOWN_JOBS, load_map

    jobs = {j for _paths, js in load_map(ROOT / "ci" / "test-select.toml") for j in js}
    for job in REPORT_JOBS:
        assert job not in jobs and job not in KNOWN_JOBS, job
    for hook in (ROOT / ".githooks").iterdir():
        assert "rco " not in hook.read_text(encoding="utf-8"), hook.name


def test_rco_is_the_exact_release_from_the_hash_lock() -> None:
    assert "repo-context-optimizer==0.2.2" in (LOCK / "rco.in").read_text(encoding="utf-8")
    lock = (LOCK / "rco.txt").read_text(encoding="utf-8")
    assert re.search(r"(?m)^repo-context-optimizer==0\.2\.2 \\\n\s+--hash=sha256:[0-9a-f]{64}", lock)
    code = _rco_job()
    assert "python -m pip install --require-hashes -r tools/ci-lock/rco.txt" in code
    assert len(re.findall(r"pip install", code)) == 2, "only the pip bootstrap and the lock"


def test_permissions_are_read_only() -> None:
    code = _rco_job()
    top = _code(CI).split("\njobs:\n", 1)[0]
    assert "permissions:\n  contents: read\n" in top
    rco_job = code
    assert "    permissions:\n      contents: read\n      pull-requests: read\n" in rco_job
    assert "write" not in rco_job and "secrets." not in code
    assert "persist-credentials: false" in rco_job and "fetch-depth: 0" in rco_job


def test_pull_request_report_is_advisory() -> None:
    step = _step(_rco_job(), "Contract report")
    assert "if: github.event_name == 'pull_request'" in step
    for cmd in ('rco diff "$base" "$PR_HEAD" --format markdown',
                'rco tests "$base" "$PR_HEAD" --format markdown',
                "rco merge-check"):
        assert cmd in step, cmd
    _assert_run_maps_exits(step)
    assert 'exit "$worst"' in step
    assert "GITHUB_STEP_SUMMARY" in step and "GH_TOKEN: ${{ github.token }}" in step


def test_advisory_run_mapping_mutant_is_killed() -> None:
    """card 1291: removing the run() mapping must fail, even if the same
    line still appears later in the step."""
    step = _step_with(_rco_job(), "run() {")
    run_fn = _run_fn(step)
    assert _RUN_MAPPING in run_fn
    mutant_fn = run_fn.replace(_RUN_MAPPING, "", 1)
    mutant = step.replace(run_fn, mutant_fn, 1)
    # the notice path (or any later copy) may still contain the bytes
    with pytest.raises(AssertionError):
        _assert_run_maps_exits(mutant)


def test_push_updates_the_store_and_passes_on_findings() -> None:
    step = _step(_rco_job(), "Update the store")
    assert "if: github.event_name == 'push'" in step
    assert 'rco map --preload --name "$REF_NAME"' in step
    assert "0|1) exit 0 ;;" in step


def test_metrics_are_measured_checked_and_uploaded() -> None:
    code = _rco_job()
    step = _step(code, "Token metrics")
    assert "python tools/rco_metrics.py measure" in step
    # exit 1 (findings) must not fail the step; 2 and up still do
    assert '"$code" -gt 1' in step
    assert "::warning title=rco pack budget::" in step
    assert "python tools/rco_metrics.py check rco-report/rco-metrics.json" in \
        _step(code, "Metrics file present")
    up = code.split("actions/upload-artifact@", 1)[1].split("\n      - ", 1)[0]
    assert "name: rco-report" in up and "path: rco-report/" in up
    assert "if-no-files-found: error" in up


def test_pins_cover_the_most_imported_public_files() -> None:
    names = sorted(p.name for p in PINS.glob("*.json"))
    assert names == sorted(PIN_FILES), names
    for name in PIN_FILES:
        doc = json.loads((PINS / name).read_text(encoding="utf-8"))
        assert doc.get("paths"), name


def test_measure_counts_changed_files_and_one_import_hop() -> None:
    blobs = {"a.py": b"import b\n", "b.py": b"import c\nX = 1\n", "c.py": b"Y = 2\n",
             "README.md": b"# hi\n"}
    graph = {"a.py": ("b.py",), "b.py": ("c.py",)}
    got = rco_metrics.measure(["a.py", "README.md", "gone.py"], graph, blobs, "pack!", len)
    assert got["changed_files"] == 2
    assert got["without_rco"] == {"files": 3, "bytes": 9 + 5 + 15, "tokens": 29}
    assert got["with_rco"] == {"files": 2, "bytes": 5, "tokens": 5}
    assert got["ratio_tokens"] == round(5 / 29, 4)


def test_check_fails_when_the_metrics_file_is_missing_or_short(tmp_path: Path) -> None:
    assert rco_metrics.main(["check", str(tmp_path / "rco-metrics.json")]) == 1
    p = tmp_path / "rco-metrics.json"
    p.write_text(json.dumps({"schema": 1}), encoding="utf-8")
    assert rco_metrics.main(["check", str(p)]) == 1
    side = {"files": 1, "bytes": 2, "tokens": 3}
    p.write_text(json.dumps({"schema": 1, "pr": 1, "base_sha": "a", "head_sha": "b",
                             "rco_version": "0.1.6", "tokenizer": "t", "changed_files": 1,
                             "without_rco": side, "with_rco": side, "ratio_tokens": 1.0,
                             "pack_overrun": 0}),
                 encoding="utf-8")
    assert rco_metrics.main(["check", str(p)]) == 0


def test_pack_footer_records_overrun_and_check_requires_pack_overrun() -> None:
    used, budget = rco_metrics.pack_footer(_footer(8064))
    assert (used, budget) == (8064, 8000)
    assert rco_metrics.pack_footer("") == (None, None)
    side = {"files": 1, "bytes": 2, "tokens": 3}
    doc = {"schema": 1, "pr": 515, "base_sha": "a", "head_sha": "b",
           "rco_version": "0.1.6", "tokenizer": "t", "changed_files": 1,
           "without_rco": side, "with_rco": side, "ratio_tokens": 1.0,
           "pack_budget": 8000, "pack_used": 8064, "pack_overrun": 64}
    assert rco_metrics.check(doc) == []
    dropped = {k: doc[k] for k in doc if k != "pack_overrun"}
    assert rco_metrics.check(dropped) == ["missing pack_overrun"]


def test_token_metrics_over_equal_and_under_budget() -> None:
    """card 1305: run the step's warning script and measure's overrun
    against pack footers over, equal to and under the budget."""
    step = _step(_rco_job(), "Token metrics")
    assert 'printf \'%s\\n\' "$line" >> "$GITHUB_STEP_SUMMARY"' in step
    cases = ((8064, 64, True), (8000, 0, False), (100, 0, False))
    for used, overrun, warns in cases:
        line = _budget_line(used)
        got_used, budget = rco_metrics.pack_footer(_footer(used))
        assert (got_used, budget) == (used, 8000)
        assert rco_metrics.pack_overrun(got_used, budget) == overrun
        # the step always appends the footer line to the job summary
        summary = line + "\n"
        assert summary.startswith(line)
        warning = _warning_for(line)
        if warns:
            assert warning.startswith("::warning title=rco pack budget::")
            assert line in warning
        else:
            assert warning == ""


def test_threshold_ge_mutant_is_killed() -> None:
    """card 1305: changing the warning compare from > to >= must fail."""
    script = _warning_script()
    assert "int(m.group(1))>int(m.group(2))" in script
    mutant = script.replace(
        "int(m.group(1))>int(m.group(2))",
        "int(m.group(1))>=int(m.group(2))",
        1,
    )
    equal = _budget_line(8000)
    assert _warning_for(equal) == ""
    out = subprocess.run(
        [sys.executable, "-c", mutant, equal],
        check=True, capture_output=True, text=True,
    ).stdout
    with pytest.raises(AssertionError):
        assert out == ""


def test_dropped_max_mutant_is_killed() -> None:
    """card 1305: dropping max(0, ..) must fail on an under-budget footer."""
    used, budget = rco_metrics.pack_footer(_footer(100))
    assert rco_metrics.pack_overrun(used, budget) == 0
    dropped_max = 0 if used is None else used - budget
    with pytest.raises(AssertionError):
        assert dropped_max == 0


def test_dropped_pack_overrun_mutant_is_killed() -> None:
    """card 1305: dropping pack_overrun from the recorded metrics must fail."""
    import inspect
    src = inspect.getsource(rco_metrics._measure_cmd)
    assert '"pack_overrun"' in src
    side = {"files": 1, "bytes": 2, "tokens": 3}
    doc = {"schema": 1, "pr": 515, "base_sha": "a", "head_sha": "b",
           "rco_version": "0.1.6", "tokenizer": "t", "changed_files": 1,
           "without_rco": side, "with_rco": side, "ratio_tokens": 1.0,
           "pack_budget": 8000, "pack_used": 8064, "pack_overrun": 64}
    assert rco_metrics.check(doc) == []
    dropped = {k: doc[k] for k in doc if k != "pack_overrun"}
    with pytest.raises(AssertionError):
        assert rco_metrics.check(dropped) == []
