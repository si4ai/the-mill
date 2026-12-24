"""Run pytest for the tests `rco tests` selects between two commits.

Fall back to the full suite when rco errors, returns an unknown select
value, or returns an empty test list for a source change. A docs-only
change (select "none") runs no tests. Writes the decision and the
selected list to the job summary when GITHUB_STEP_SUMMARY is set.

The fold into main runs the full suite in a separate job; this runner
is for card pull requests.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Callable

# Reuse the event-to-range helper already used by the path-select job.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ci.test_select import ZERO_SHA, range_from_env  # noqa: E402  # import after sys.path insert

SOURCE_SUFFIXES = (".py", ".pyi", ".c", ".h", ".go", ".rs", ".js", ".ts", ".tsx")


def is_source_path(path: str) -> bool:
    """A code or test path, not documentation."""
    lower = path.replace("\\", "/").casefold()
    if lower.startswith("docs/") or lower.startswith("doc/"):
        return False
    if lower.endswith((".md", ".rst", ".adoc", ".txt")) and "/tests/" not in f"/{lower}":
        return False
    if lower in {"readme.md", "changelog.md", "license", "license.md"}:
        return False
    return True


def decide(report: dict) -> tuple[str, list[str], str]:
    """Return (mode, tests, reason). mode is none, tests, or all."""
    select = report.get("select")
    tests = [str(t) for t in (report.get("tests") or []) if t]
    changed = [str(p) for p in (report.get("changed") or [])]
    docs = set(str(p) for p in (report.get("docs") or []))
    if select not in {"all", "tests", "none"}:
        return "all", [], "rco tests returned an unknown select value %r; running every test" % (select,)
    if select == "all":
        reasons = report.get("reasons") or []
        extra = ("; " + "; ".join(str(r) for r in reasons)) if reasons else ""
        return "all", [], "rco tests selected every test" + extra
    if select == "none" or not tests:
        source = [p for p in changed if p not in docs and is_source_path(p)]
        if source:
            return (
                "all",
                [],
                "rco tests returned no tests for a source change (%s); running every test"
                % ", ".join(source),
            )
        return "none", [], "rco tests selected no tests (docs or ignored changes)"
    return "tests", tests, "rco tests selected %d test file(s)" % len(tests)


def load_report(base: str, head: str, repo: Path) -> tuple[dict | None, str]:
    """Run `rco tests` in the tree under test. On error return (None, reason)."""
    # rco itself is on PYTHONPATH when CI checks out a pin (or is installed).
    # This tree has no src/ package layout, so do not prepend one.
    proc = subprocess.run(
        [sys.executable, "-m", "rco", "tests", base, head, "--format", "json", "--repo", str(repo)],
        cwd=repo,
        env=os.environ.copy(),
        check=False,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip() or "exit %d" % proc.returncode
        return None, "rco tests failed (%s); running every test" % err.splitlines()[-1]
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        return None, "rco tests wrote invalid json (%s); running every test" % exc
    if not isinstance(data, dict):
        return None, "rco tests returned a non-object; running every test"
    return data, ""


def write_summary(mode: str, tests: list[str], reason: str, dest: str) -> None:
    lines = ["# pytest selection", "", reason, "", "mode: `%s`" % mode, ""]
    if mode == "tests":
        lines += ["## Selected tests", ""]
        lines += ["- `%s`" % t for t in tests] or ["- none"]
    elif mode == "all":
        lines += ["Running the full suite.", ""]
    else:
        lines += ["Running no tests.", ""]
    text = "\n".join(lines) + "\n"
    print(text, end="")
    if dest:
        with open(dest, "a", encoding="utf-8", newline="\n") as handle:
            handle.write(text)


PYTEST_NO_TESTS_COLLECTED = 5


def _filter_selected_args(pytest_args: list[str], full_target: str = "tests") -> list[str]:
    """Drop a bare fallback target directory (e.g. 'tests') when running selected files."""
    target_norm = full_target.rstrip("/\\")
    out: list[str] = []
    skip_next = False
    for arg in pytest_args:
        if skip_next:
            out.append(arg)
            skip_next = False
            continue
        if arg in {"-m", "-k", "-c", "-n", "--dist", "--rootdir", "--basetemp", "--junitxml"}:
            out.append(arg)
            skip_next = True
            continue
        if arg.rstrip("/\\") == target_norm:
            continue
        out.append(arg)
    return out


def _has_positional_target(pytest_args: list[str]) -> bool:
    """Return True if pytest_args already contains a positional path target."""
    skip_next = False
    for arg in pytest_args:
        if skip_next:
            skip_next = False
            continue
        if arg in {"-m", "-k", "-c", "-n", "--dist", "--rootdir", "--basetemp", "--junitxml"}:
            skip_next = True
            continue
        if not arg.startswith("-"):
            return True
    return False


def _has_marker_filter(pytest_args: list[str]) -> bool:
    return any(a == "-m" or a.startswith("-m") for a in pytest_args)


def run_pytest(mode: str, tests: list[str], pytest_args: list[str], cwd: Path) -> int:
    if mode == "none":
        print("run_selected_tests: path=none (0 files)", flush=True)
        return 0
    cmd = [sys.executable, "-m", "pytest"]
    if mode == "tests":
        filtered = _filter_selected_args(pytest_args)
        cmd.extend(tests)
        cmd.extend(filtered)
        print(
            "run_selected_tests: path=selected (%d file(s))" % len(tests),
            flush=True,
        )
    else:
        full_args = list(pytest_args)
        if not _has_positional_target(full_args):
            full_args = ["tests", *full_args]
        cmd.extend(full_args)
        print("run_selected_tests: path=full-suite", flush=True)
    print("+", " ".join(cmd), flush=True)
    proc = subprocess.run(cmd, cwd=cwd, check=False)
    if mode == "tests" and proc.returncode == PYTEST_NO_TESTS_COLLECTED and _has_marker_filter(pytest_args):
        print(
            "run_selected_tests: 0 selected tests matched marker filter; treating pytest exit 5 as success",
            flush=True,
        )
        return 0
    return proc.returncode


def run(
    base: str,
    head: str,
    repo: Path,
    pytest_args: list[str],
    *,
    loader: Callable[[str, str, Path], tuple[dict | None, str]] = load_report,
) -> int:
    if base == ZERO_SHA:
        mode, tests, reason = "all", [], "first push of a branch; running every test"
    else:
        report, error = loader(base, head, repo)
        if report is None:
            mode, tests, reason = "all", [], error
        else:
            mode, tests, reason = decide(report)
    write_summary(mode, tests, reason, os.environ.get("GITHUB_STEP_SUMMARY", ""))
    return run_pytest(mode, tests, pytest_args, repo)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="run pytest for the tests rco tests selects")
    parser.add_argument("--base")
    parser.add_argument("--head")
    parser.add_argument("--from-env", action="store_true")
    parser.add_argument("--repo", default=".")
    parser.add_argument("pytest_args", nargs="*", help="extra args passed to pytest")
    args = parser.parse_args(argv)
    if args.from_env:
        pair = range_from_env()
        if pair is None:
            print("run_selected_tests: no commit range for this event; running every test")
            write_summary(
                "all",
                [],
                "no commit range for this event; running every test",
                os.environ.get("GITHUB_STEP_SUMMARY", ""),
            )
            return run_pytest("all", [], args.pytest_args, Path(args.repo))
        base, head = pair
    else:
        if not args.base or not args.head:
            parser.error("pass --base and --head, or --from-env")
        base, head = args.base, args.head
    if not base or not head:
        print("run_selected_tests: base and head sha are required", file=sys.stderr)
        return 2
    return run(base, head, Path(args.repo), args.pytest_args)


if __name__ == "__main__":
    sys.exit(main())
