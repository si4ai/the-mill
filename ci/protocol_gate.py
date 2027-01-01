"""ci_gate judge for the path-filtered protocol job (card 1632).

ci.yml ci_gate runs this instead of calling the shared judge directly:

    python3 ci/protocol_gate.py

The shared judge (si4ai/.github tools/gate_plan.py, checked out at the
workflow pin under .si4ai-github/tools) is red unless every planned job
is success and every job not in the plan is skipped. protocol_select is
planned on every event (ci/gate.toml always). protocol_conformance runs
only when protocol_select outputs selected=true, so this wrapper adds
protocol_conformance to the plan only in that case, then runs the shared
judge unchanged:

- protocol_select selected=false and protocol_conformance skipped: green.
- protocol_select selected=true and protocol_conformance success: green.
- protocol_conformance failure or cancellation: red.
- protocol_conformance skipped while selected, or run while not
  selected: red.
- protocol_select not success: red (the shared judge sees it).

ci.yml ci_gate runs `python3 ci/protocol_gate.py --caller`, which also
applies mill_select and calls the shared `judge --caller`.

Reads NEEDS and PLAN as the shared judge does. Exit 2 when NEEDS is not
JSON or the shared judge is missing. The pytest jobs move the shared
tools to .si4ai-tools/, so the tests find the judge there too.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

PROTOCOL_JOB = "protocol_conformance"
SELECT_JOB = "protocol_select"
SHARED_JUDGES = (
    Path(".si4ai-github") / "tools" / "gate_plan.py",
    Path(".si4ai-tools") / "gate_plan.py",
)


def shared_judge() -> Path | None:
    for path in SHARED_JUDGES:
        if path.is_file():
            return path
    return None


def selected(needs: dict) -> bool:
    """protocol_select reported that a protocol path changed."""
    info = needs.get(SELECT_JOB) or {}
    outputs = info.get("outputs") or {}
    return str(outputs.get("selected", "")).strip().lower() == "true"


def plan_with_protocol(raw_plan: str, needs: dict) -> str:
    """PLAN with protocol_conformance added when protocol_select selected it.

    An empty or invalid PLAN is passed through, so the shared judge still
    reports a missing plan.
    """
    if not raw_plan or not selected(needs):
        return raw_plan
    try:
        planned = json.loads(raw_plan)
    except ValueError:
        return raw_plan
    if not isinstance(planned, list):
        return raw_plan
    if PROTOCOL_JOB not in planned:
        planned = [*planned, PROTOCOL_JOB]
    return json.dumps(planned, separators=(",", ":"))


MILL_SELECT_JOB = "mill_select"
MILL_SUITES = ("pytest_no_sql_run", "pytest_sql_run")


def caller_plan(raw_plan: str, needs: dict) -> tuple[str, list[str]]:
    """Caller plan adjusted by mill_select and protocol_select.

    mill_select preserves the mill's pull-request and merge-queue selection.
    A suite is removed from the plan only when mill_select succeeded and
    explicitly reported false. Missing or invalid selection fails closed.
    """
    adjusted = plan_with_protocol(raw_plan, needs)
    try:
        planned = json.loads(adjusted) if adjusted else None
    except ValueError:
        return adjusted, []
    if not isinstance(planned, list):
        return adjusted, []
    problems = []
    suites = [job for job in MILL_SUITES if job in planned]
    if suites:
        info = needs.get(MILL_SELECT_JOB) or {}
        outputs = info.get("outputs") or {}
        if info.get("result") != "success":
            problems.append("mill_select did not succeed")
        else:
            for job in suites:
                value = str(outputs.get(job, "")).strip().lower()
                if value == "false":
                    planned = [p for p in planned if p != job]
                elif value != "true":
                    problems.append("mill_select gave no valid selection for " + job)
    return json.dumps(planned, separators=(",", ":")), problems


def caller_main(needs: dict, judge: Path) -> int:
    adjusted, problems = caller_plan(os.environ.get("PLAN") or "", needs)
    for problem in problems:
        print("::error::" + problem)
    env = dict(os.environ)
    env["PLAN"] = adjusted
    print("protocol_select run:", "true" if selected(needs) else "false")
    rc = subprocess.run(
        [sys.executable, str(judge), "judge", "--caller"], env=env, check=False
    ).returncode
    return 1 if problems and rc == 0 else rc


def main() -> int:
    raw_needs = os.environ.get("NEEDS") or "{}"
    try:
        needs = json.loads(raw_needs)
    except ValueError:
        print("protocol_gate: NEEDS is not JSON", file=sys.stderr)
        return 2
    if not isinstance(needs, dict):
        print("protocol_gate: NEEDS is not a JSON object", file=sys.stderr)
        return 2
    judge = shared_judge()
    if judge is None:
        where = ", ".join(str(p) for p in SHARED_JUDGES)
        print("protocol_gate: shared judge missing at %s" % where, file=sys.stderr)
        return 2
    if sys.argv[1:] == ["--caller"]:
        return caller_main(needs, judge)
    env = dict(os.environ)
    env["PLAN"] = plan_with_protocol(os.environ.get("PLAN") or "", needs)
    print("protocol_select run:", "true" if selected(needs) else "false")
    return subprocess.run([sys.executable, str(judge), "judge"], env=env, check=False).returncode


if __name__ == "__main__":
    sys.exit(main())
