#!/usr/bin/env python3
"""ci_gate: all other jobs on this sha are success or skipped.

A needed job that is failure or cancelled fails the gate. Jobs that
never run (path or event selection) show as skipped and are ok.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

# Workflows that must finish on a pull_request before the gate decides.
# pr_text does not run on push or merge_group (no pull_request event).
# release.yml is tag-only. This workflow is excluded.
EXPECTED = ("ci", "pr_text", "codeql")
SELF_WORKFLOW = "ci_gate"
OK = {"success", "skipped"}
BAD = {"failure", "cancelled", "startup_failure", "timed_out", "action_required"}


def evaluate(jobs: list[dict]) -> tuple[bool, list[str], dict[str, str]]:
    """Return (ok, bad labels, name->conclusion) for completed jobs.

    jobs is a list of {name, conclusion, status, workflow?} dicts for
    this sha, already excluding this gate. In-progress jobs are not
    ok or bad yet; the waiter treats them as not done.
    """
    results: dict[str, str] = {}
    bad: list[str] = []
    for job in jobs:
        name = job["name"]
        conclusion = (job.get("conclusion") or "").lower()
        results[name] = conclusion or (job.get("status") or "")
        if conclusion in BAD:
            bad.append(f"{name}={conclusion}")
        elif conclusion and conclusion not in OK:
            bad.append(f"{name}={conclusion}")
    return (not bad, bad, results)


def _api(url: str, token: str) -> dict | list:
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "accept": "application/vnd.github+json",
            "User-Agent": "mill-ci-gate",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp)


def list_runs(repo: str, sha: str, token: str) -> list[dict]:
    q = urllib.parse.urlencode({"head_sha": sha, "per_page": 100})
    data = _api(f"https://api.github.com/repos/{repo}/actions/runs?{q}", token)
    return list(data.get("workflow_runs") or [])


def list_jobs(repo: str, run_id: int, token: str) -> list[dict]:
    data = _api(
        f"https://api.github.com/repos/{repo}/actions/runs/{run_id}/jobs?per_page=100",
        token,
    )
    out = []
    for job in data.get("jobs") or []:
        out.append(
            {
                "name": job.get("name") or "",
                "conclusion": job.get("conclusion") or "",
                "status": job.get("status") or "",
                "workflow": "",
            }
        )
    return out


def collect(repo: str, sha: str, token: str) -> tuple[list[dict], list[dict]]:
    """Return (other_runs, other_jobs) excluding this workflow."""
    runs = []
    for run in list_runs(repo, sha, token):
        name = run.get("name") or ""
        if name == SELF_WORKFLOW:
            continue
        runs.append(run)
    jobs = []
    for run in runs:
        for job in list_jobs(repo, int(run["id"]), token):
            job["workflow"] = run.get("name") or ""
            jobs.append(job)
    return runs, jobs


def pending(event: str, runs: list[dict], jobs: list[dict]) -> list[str]:
    """Why the gate should keep waiting."""
    reasons = []
    have = {(run.get("name") or "") for run in runs}
    expected = list(EXPECTED)
    if event in ("push", "merge_group"):
        expected = [n for n in expected if n != "pr_text"]
    for name in expected:
        if name not in have:
            reasons.append(f"missing workflow {name}")
    for run in runs:
        name = run.get("name") or ""
        if name not in EXPECTED and name != SELF_WORKFLOW:
            # unexpected workflows (release, dependabot, and the like)
            # unless they are still running; then wait so we don't
            # miss a red job that started late.
            if run.get("status") not in ("completed",):
                reasons.append(f"run {name}={run.get('status')}")
            continue
        if run.get("status") not in ("completed",):
            reasons.append(f"run {name}={run.get('status')}")
    for job in jobs:
        status = (job.get("status") or "").lower()
        if status and status != "completed":
            reasons.append(f"job {job.get('name')}={status}")
    return reasons


def wait_and_evaluate(
    repo: str,
    sha: str,
    token: str,
    event: str,
    timeout: int = 3300,
    interval: int = 20,
    sleep=time.sleep,
    now=time.time,
    collector=collect,
) -> int:
    deadline = now() + timeout
    last = None
    while True:
        runs, jobs = collector(repo, sha, token)
        reasons = pending(event, runs, jobs)
        if not reasons:
            ok, bad, results = evaluate(jobs)
            print("ci_gate jobs:", json.dumps(results, sort_keys=True))
            if not ok:
                print("ci_gate failed:", ", ".join(bad))
                return 1
            print("ci_gate ok")
            return 0
        msg = "waiting: " + "; ".join(reasons)
        if msg != last:
            print(msg, flush=True)
            last = msg
        if now() >= deadline:
            print("ci_gate failed: timed out;", msg)
            return 1
        sleep(interval)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--wait", action="store_true")
    ap.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    ap.add_argument("--sha", default=os.environ.get("HEAD_SHA") or os.environ.get("GITHUB_SHA", ""))
    ap.add_argument("--event", default=os.environ.get("EVENT_NAME", "pull_request"))
    ap.add_argument("--token", default=os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN", ""))
    args = ap.parse_args(argv)
    if not args.wait:
        ap.error("pass --wait")
    if not (args.repo and args.sha and args.token):
        print("ci_gate failed: repo, sha, and token are required", file=sys.stderr)
        return 2
    return wait_and_evaluate(args.repo, args.sha, args.token, args.event)


if __name__ == "__main__":
    sys.exit(main())
