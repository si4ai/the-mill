"""One CI workflow, one gate: plan the jobs in select, judge them in ci_gate.

plan: runs in the select job after ci/test_select.py. It turns the
path-selected flags plus fixed event rules into the list of jobs that
must run for this commit.

judge: runs in the ci_gate job (needs: every job, if: always()). It is
red unless select succeeded, every planned job is success, and every
job not in the plan is skipped. A crashed select, a cancelled job, a
failed job, or a job that ran without being planned is red.

The check named ci_gate is the job's own result. Nothing reads another
workflow's runs or the jobs API.
"""
from __future__ import annotations

import json
import os
import sys

# jobs that scan the whole pack, the commit messages or the diff, and so
# run on every event; pytest_sql and pytest_no_sql keep the required
# names on main and judge select themselves
ALWAYS = ("build_pack", "check_pack", "hidden_code_report", "mill_cli_smoke",
          "precheck", "pytest_sql", "pytest_no_sql")
# path-selected jobs whose select flag is the whole rule (pytest_windows
# is not one: it is planned on every merge into main)
FLAGGED = ("pytest_no_sql_run", "pytest_sql_run")


def _ref(ref: str) -> str:
    ref = (ref or "").strip()
    return ref[len("refs/heads/"):] if ref.startswith("refs/heads/") else ref


def plan(flags: dict[str, str], env: dict[str, str]) -> list[str]:
    on = {k for k, v in flags.items() if str(v).lower() == "true"}
    event = env.get("EVENT_NAME", "")
    tag = (env.get("REF") or "").startswith("refs/tags/")
    pr = event == "pull_request"
    mq = event == "merge_group"
    pr_base = _ref(env.get("PR_BASE_REF", ""))
    pr_head = _ref(env.get("PR_HEAD_REF", ""))
    into_main = (pr and pr_base == "main") or (mq and _ref(env.get("MQ_BASE_REF", "")) == "main")
    jobs = set(ALWAYS)
    jobs |= {j for j in FLAGGED if j in on}
    if event == "workflow_dispatch" or (pr and pr_base == "main" and pr_head.startswith("release/")):
        jobs |= {"pytest_full_no_sql", "pytest_full_sql"}
    if pr:
        jobs |= {"pr_text", "rco"}
    if pr or mq or (event == "push" and not tag):
        jobs.add("analyze")
    if event == "push" and not tag:
        jobs.add("rco")
    if into_main:
        # a fixed rule, not the select flag: Windows must run and pass on
        # every merge into main, so a wrong flag turns the gate red
        jobs |= {"validator_pass", "pytest_windows"}
    return sorted(jobs)


def judge(needs: dict, planned: list[str] | None) -> list[str]:
    """Return the reasons the gate is red; empty means green."""
    probs = []
    sel = (needs.get("select") or {}).get("result")
    if sel != "success":
        probs.append(f"select is {sel}, not success")
    if planned is None:
        probs.append("select produced no plan")
        planned = []
    for job in planned:
        if job not in needs:
            probs.append(f"{job} is planned but ci_gate does not need it")
    for job, info in sorted(needs.items()):
        if job == "select":
            continue
        got = (info or {}).get("result")
        want = "success" if job in planned else "skipped"
        if got != want:
            probs.append(f"{job} is {got}, expected {want}")
    return probs


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd == "plan":
        flags = json.loads(os.environ.get("SELECTED") or "{}")
        jobs = plan(flags, dict(os.environ))
        line = "plan=" + json.dumps(jobs, separators=(",", ":"))
        print(line)
        out = os.environ.get("GITHUB_OUTPUT", "")
        if out:
            with open(out, "a", encoding="utf-8", newline="\n") as fh:
                fh.write(line + "\n")
        return 0
    if cmd == "judge":
        needs = json.loads(os.environ.get("NEEDS") or "{}")
        raw = os.environ.get("PLAN") or ""
        try:
            planned = json.loads(raw) if raw else None
        except ValueError:
            planned = None
        probs = judge(needs, planned)
        print("plan:", raw or "(none)")
        for job, info in sorted(needs.items()):
            print(f"  {job}: {(info or {}).get('result')}")
        for p in probs:
            print("::error::" + p)
        print("ci_gate:", "RED" if probs else "GREEN")
        return 1 if probs else 0
    print("usage: gate_plan.py plan|judge", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
