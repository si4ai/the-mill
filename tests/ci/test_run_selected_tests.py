"""ci/run_selected_tests.py: rco tests picks the pytest subset."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from ci.run_selected_tests import decide, run  # noqa: E402  # import after sys.path insert


def test_docs_only_runs_nothing():
    mode, tests, reason = decide(
        {"select": "none", "tests": [], "changed": ["README.md"], "docs": ["README.md"]}
    )
    assert mode == "none" and tests == []
    assert "no tests" in reason


def test_source_change_with_empty_list_falls_back_to_all():
    mode, tests, reason = decide(
        {"select": "none", "tests": [], "changed": ["src/rco/cli.py"], "docs": []}
    )
    assert mode == "all" and tests == []
    assert "source change" in reason


def test_unknown_or_missing_select_falls_back_to_all():
    mode, _, reason = decide({"select": "maybe", "tests": ["tests/test_a.py"]})
    assert mode == "all" and "unknown select" in reason
    mode, _, reason = decide({"tests": ["tests/test_a.py"]})
    assert mode == "all"


def test_named_tests_are_a_subset():
    mode, tests, reason = decide(
        {
            "select": "tests",
            "tests": ["tests/test_cli.py"],
            "changed": ["src/rco/cli.py"],
        }
    )
    assert mode == "tests" and tests == ["tests/test_cli.py"]
    assert "1 test file" in reason


def test_run_all_from_infra_reason():
    mode, tests, reason = decide(
        {
            "select": "all",
            "tests": [],
            "reasons": ["pyproject.toml: test config or infra, so every test may see it"],
            "changed": ["pyproject.toml"],
        }
    )
    assert mode == "all" and tests == []
    assert "every test" in reason
    assert "pyproject.toml" in reason


def test_planted_failure_in_one_module_is_caught_by_the_subset(tmp_path):
    """A one-module change runs a subset and still catches a planted failure."""
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_target.py").write_text(
        "def test_planted_failure():\n    assert False, 'planted'\n",
        encoding="utf-8",
    )
    (tests / "test_other.py").write_text(
        "def test_other_also_fails():\n    assert False, 'should not run'\n",
        encoding="utf-8",
    )
    report = {
        "select": "tests",
        "tests": ["tests/test_target.py"],
        "changed": ["src/target.py"],
        "docs": [],
    }

    def loader(_base, _head, _repo):
        return report, ""

    # The subset must run, fail on the planted assertion, and not collect the other file.
    collect = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "tests/test_target.py"],
        cwd=tmp_path,
        check=False,
        capture_output=True,
        text=True,
    )
    assert collect.returncode == 0, collect.stdout + collect.stderr
    assert "test_target.py" in collect.stdout
    assert "test_other.py" not in collect.stdout

    rc = run("aa", "bb", tmp_path, ["-q"], loader=loader)
    assert rc == 1


def test_loader_error_falls_back_and_runs_pytest(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_ok.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")

    def loader(_base, _head, _repo):
        return None, "rco tests failed (boom); running every test"

    rc = run("aa", "bb", tmp_path, ["-q"], loader=loader)
    assert rc == 0


def test_real_github_step_summary_is_left_untouched(tmp_path, outer_github_step_summary):
    """run() must not append fixture blocks to the outer CI summary file."""
    assert "GITHUB_STEP_SUMMARY" not in os.environ
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_ok.py").write_text(
        "def test_ok():\n    assert True\n", encoding="utf-8"
    )

    def loader(_base, _head, _repo):
        return None, "rco tests failed (boom); running every test"

    rc = run("aa", "bb", tmp_path, ["-q"], loader=loader)
    assert rc == 0
    assert outer_github_step_summary.read_text(encoding="utf-8") == "OUTER\n"


def test_selected_mode_drops_trailing_tests_arg_and_logs_path(tmp_path, capsys):
    """Card 1624: selected mode must not collect unselected files even if 'tests' is passed."""
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_selected.py").write_text("def test_pass():\n    assert True\n", encoding="utf-8")
    (tests / "test_unselected.py").write_text(
        "def test_boom():\n    assert False, 'must not be collected'\n",
        encoding="utf-8",
    )
    report = {
        "select": "tests",
        "tests": ["tests/test_selected.py"],
        "changed": ["agent_coord/x.py"],
        "docs": [],
    }

    rc = run("aa", "bb", tmp_path, ["tests", "-q"], loader=lambda *_: (report, ""))
    out = capsys.readouterr().out
    assert rc == 0
    assert "path=selected (1 file(s))" in out


def test_full_suite_fallback_adds_tests_path_and_logs(tmp_path, capsys):
    """Card 1624: full-suite fallback runs tests/ when no positional target is given."""
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_only.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    report = {"select": "all", "tests": [], "reasons": ["ci config"], "changed": ["pyproject.toml"]}

    rc = run("aa", "bb", tmp_path, ["-q"], loader=lambda *_: (report, ""))
    out = capsys.readouterr().out
    assert rc == 0
    assert "path=full-suite" in out


def test_selected_mode_marker_filter_zero_collected_returns_zero(tmp_path, capsys):
    """Card 1624: when -m filters out all selected tests, pytest exit 5 is treated as success."""
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_plain.py").write_text("def test_plain():\n    assert True\n", encoding="utf-8")
    report = {
        "select": "tests",
        "tests": ["tests/test_plain.py"],
        "changed": ["agent_coord/x.py"],
        "docs": [],
    }

    rc = run("aa", "bb", tmp_path, ["-m", "sql", "-q"], loader=lambda *_: (report, ""))
    out = capsys.readouterr().out
    assert rc == 0
    assert "treating pytest exit 5 as success" in out
