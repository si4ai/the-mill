#!/usr/bin/env python3
"""ci_gate: all other jobs on this sha are success or skipped.

A needed job that is failure or cancelled fails the gate. Jobs that
never run (path or event selection) show as skipped and are ok. A job
rerun in a later attempt counts by its newest conclusive attempt: a later
cancelled or skipped attempt does not hide an earlier success, a later
failure still overrides it (si4ai/.github tools/ci_gate_jobs.py).
The signal jobs (SIGNAL_JOBS) publish this result and are ignored so
the gate does not wait on itself.

The production entry is --once: one API pass, then exit. A red job or
a rate limit fails at once. If other workflows are still running the
process exits 0 after publishing the required check as in_progress so
it does not hold a runner.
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
from pathlib import Path

# Workflows that must finish before the gate decides, per event. A
# workflow that has not registered a run yet still keeps the gate
# pending. Taken from each workflow's on: triggers (a test checks them):
# pr_text runs on pull_request only, rco on pull_request and push,
# validator on pull_request and merge_group. release.yml is tag-only.
# This workflow is excluded.
EXPECTED_BY_EVENT = {
    "pull_request": ("ci", "pr_text", "codeql", "rco", "validator"),
    "merge_group": ("ci", "codeql", "validator"),
    "push": ("ci", "codeql", "rco"),
}
EXPECTED = EXPECTED_BY_EVENT["pull_request"]
SELF_WORKFLOW = "ci_gate"
# Final jobs that publish this gate. They are in_progress in the
# workflow that just called us; waiting for them would never finish.
SIGNAL_JOBS = ("ci_gate_signal",)
OK = {"success", "skipped"}
BAD = {"failure", "cancelled", "startup_failure", "timed_out", "action_required"}
SKIP_JOBS = frozenset(SIGNAL_JOBS + (SELF_WORKFLOW,))
# On a merge into main, these jobs must be present and successful.
# Skipped is not ok: the Windows job is required on main and skipped
# on release branches.
MAIN_EXPECTED_JOBS = ("pytest_windows",)
# When the last signal starts, the jobs API can still list a just-finished
# needed job as in_progress. A few short retries ride that lag out so the
# required check is not left in_progress with no later signal to complete it.
SETTLE_TRIES = 6
SETTLE_SLEEP_S = 5


def ref_name(ref: str) -> str:
    """Branch name from a ref (refs/heads/main or main)."""
    ref = (ref or "").strip()
    prefix = "refs/heads/"
    if ref.startswith(prefix):
        return ref[len(prefix):]
    return ref


def targets_main(env: dict[str, str] | None = None) -> bool:
    """True when the pull request or merge group targets main."""
    env = os.environ if env is None else env
    event = env.get("EVENT_NAME", "")
    if event == "pull_request":
        base = ref_name(env.get("PR_BASE_REF") or env.get("GITHUB_BASE_REF") or "")
        return base == "main"
    if event == "merge_group":
        base = ref_name(env.get("MQ_BASE_REF") or env.get("GITHUB_BASE_REF") or "")
        return base == "main"
    return False


def evaluate(jobs: list[dict], into_main: bool = False) -> tuple[bool, list[str], dict[str, str]]:
    """Return (ok, bad labels, name->conclusion) for completed jobs.

    jobs is a list of {name, conclusion, status, workflow?} dicts for
    this sha, already excluding this gate. In-progress jobs are not
    ok or bad yet; pending() treats them as not done. Signal jobs are
    ignored so a still-running publisher does not fail the gate.
    The published check named ci_gate is ignored for the same reason.
    When into_main is true, MAIN_EXPECTED_JOBS must be present and
    successful; skipped or missing fails the gate.
    """
    results: dict[str, str] = {}
    bad: list[str] = []
    for job in jobs:
        name = job["name"]
        conclusion = (job.get("conclusion") or "").lower()
        results[name] = conclusion or (job.get("status") or "")
        if name in SKIP_JOBS:
            continue
        if conclusion in BAD:
            bad.append(f"{name}={conclusion}")
        elif conclusion and conclusion not in OK:
            bad.append(f"{name}={conclusion}")
    if into_main:
        seen = set(bad)
        for name in MAIN_EXPECTED_JOBS:
            if name not in results:
                label = f"{name}=missing"
            elif results[name] != "success":
                label = f"{name}={results[name]}"
            else:
                continue
            if label not in seen:
                bad.append(label)
                seen.add(label)
    return (not bad, bad, results)


def _header(exc: BaseException, name: str) -> str:
    headers = getattr(exc, "headers", None)
    if not headers:
        return ""
    for key in (name, name.lower(), name.title()):
        try:
            value = headers.get(key)
        except Exception:  # noqa: BLE001 - odd header containers
            value = None
        if value is not None:
            return str(value).strip()
    return ""


def rate_limited(exc: BaseException) -> bool:
    """A 429, or a 403 that GitHub sent for a rate limit.

    A rate-limit 403 carries x-ratelimit-remaining: 0 or Retry-After or a
    message that says "rate limit". A 403 for a missing permission
    ("Resource not accessible by integration") has none of these and stays
    a real failure.
    """
    if not isinstance(exc, urllib.error.HTTPError):
        return False
    if exc.code == 429:
        return True
    if exc.code != 403:
        return False
    body = str(getattr(exc, "gate_body", "") or "").lower()
    return (
        _header(exc, "x-ratelimit-remaining") == "0"
        or bool(_header(exc, "retry-after"))
        or "rate limit" in body
    )


def _nth_weekday(year: int, month: int, weekday: int, n: int):
    """The n-th weekday (0 is monday) of month in year, at midnight."""
    from datetime import date

    first = date(year, month, 1)
    day = 1 + (weekday - first.weekday()) % 7 + 7 * (n - 1)
    return date(year, month, day)


def pacific_hms(at: float) -> str:
    """HH:MM:SS in PT for a unix timestamp.

    Computed from the US DST rule (2nd sunday of March 10:00 UTC to 1st
    sunday of November 09:00 UTC) so a runner with no zone database still
    prints the reset time in PT.
    """
    from datetime import datetime, timedelta, timezone

    utc = datetime.fromtimestamp(at, timezone.utc)
    year = utc.year
    start = datetime.combine(_nth_weekday(year, 3, 6, 2), datetime.min.time(), tzinfo=timezone.utc)
    start = start + timedelta(hours=10)
    end = datetime.combine(_nth_weekday(year, 11, 6, 1), datetime.min.time(), tzinfo=timezone.utc)
    end = end + timedelta(hours=9)
    offset = timedelta(hours=-7) if start <= utc < end else timedelta(hours=-8)
    return (utc + offset).strftime("%H:%M:%S")


def rate_limit_message(exc: BaseException, now=time.time) -> str:
    """One plain sentence for a rate-limit failure, with the reset time."""
    at = None
    reset = _header(exc, "x-ratelimit-reset")
    after = _header(exc, "retry-after")
    try:
        if reset:
            at = float(reset)
        elif after:
            at = now() + float(after)
    except ValueError:
        at = None
    if at is None:
        return "GitHub API rate limit exceeded (no reset time sent)"
    utc = time.strftime("%H:%M:%S", time.gmtime(at))
    text = "GitHub API rate limit exceeded; resets at %s UTC (in %ds)" % (utc, max(0, int(at - now())))
    text += ", %s PT" % pacific_hms(at)
    return text


def error_detail(exc: BaseException) -> str:
    """What GitHub said: status, message and the rate-limit headers."""
    if not isinstance(exc, urllib.error.HTTPError):
        return ""
    parts = ["status=%d" % exc.code]
    for name in ("x-ratelimit-resource", "x-ratelimit-limit", "x-ratelimit-remaining",
                 "x-ratelimit-reset", "retry-after", "x-github-request-id"):
        value = _header(exc, name)
        if value:
            parts.append("%s=%s" % (name, value))
    body = " ".join(str(getattr(exc, "gate_body", "") or "").split())[:300]
    if body:
        parts.append("body=%s" % body)
    return " ".join(parts)


def _attach_body(exc: urllib.error.HTTPError) -> None:
    try:
        exc.gate_body = exc.read().decode("utf-8", "replace")[:2000]
    except Exception:  # noqa: BLE001 - the body is only for the log
        exc.gate_body = ""


def _api(url: str, token: str) -> dict | list:
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "accept": "application/vnd.github+json",
            "User-Agent": "mill-ci-gate",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as exc:
        _attach_body(exc)
        raise


def _post(url: str, token: str, body: dict) -> dict | list:
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "User-Agent": "mill-ci-gate",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as exc:
        _attach_body(exc)
        raise


def list_runs(repo: str, sha: str, token: str) -> list[dict]:
    q = urllib.parse.urlencode({"head_sha": sha, "per_page": 100})
    data = _api(f"https://api.github.com/repos/{repo}/actions/runs?{q}", token)
    return list(data.get("workflow_runs") or [])


def shared_jobs_module():
    """tools/ci_gate_jobs.py of si4ai/.github, placed at .si4ai-tools/ by the workflow.

    The rule for reading a job's attempts lives there once for every si4ai repo; the
    gate fails closed (red) when it is missing."""
    tools = Path(__file__).resolve().parents[1] / ".si4ai-tools"
    if not (tools / "ci_gate_jobs.py").is_file():
        raise RuntimeError("shared si4ai/.github tools missing at .si4ai-tools/ (failing closed)")
    if str(tools) not in sys.path:
        sys.path.insert(0, str(tools))
    import ci_gate_jobs

    return ci_gate_jobs


def list_jobs(repo: str, run_id: int, token: str) -> list[dict]:
    """Every attempt of every job of a run (filter=all), one verdict per job name.

    The default listing shows only the newest attempt, so a cancelled rerun would hide
    the attempt that passed. The shared collapse() decides (card 1520)."""
    shared = shared_jobs_module()
    raw: list[dict] = []
    for page in range(1, 6):
        data = _api(
            f"https://api.github.com/repos/{repo}/actions/runs/{run_id}/jobs?filter=all&per_page=100&page={page}",
            token,
        )
        batch = list(data.get("jobs") or [])
        raw.extend(batch)
        if len(batch) < 100 or len(raw) >= int(data.get("total_count") or 0):
            break
    return shared.collapse(shared.jobs_from_api(raw))


def latest_runs(runs: list[dict]) -> list[dict]:
    """The newest run of each workflow and event on this sha.

    Editing a PR title or body starts a new pr_text run and its concurrency
    group cancels the one in flight; the cancelled run stays listed for the
    sha. Only the run that superseded it says how that workflow went. A
    newest run that failed or was cancelled still fails the gate."""
    newest: dict[tuple[str, str], dict] = {}
    for run in runs:
        key = (run.get("name") or "", run.get("event") or "")
        seen = newest.get(key)
        if seen is None or (run.get("created_at") or "", int(run.get("id") or 0)) > \
                (seen.get("created_at") or "", int(seen.get("id") or 0)):
            newest[key] = run
    return [r for r in runs if newest.get((r.get("name") or "", r.get("event") or "")) is r]


def collect(repo: str, sha: str, token: str, event: str = "") -> tuple[list[dict], list[dict]]:
    """Return (other_runs, other_jobs) excluding this workflow; the newest
    run of each workflow for the gate's own event (see latest_runs).

    One sha collects runs from several events (a push, a merge group entry,
    the pull request). Each is its own wave; a red or stale run of another
    event must not decide this gate. With event empty all events are read."""
    runs = []
    for run in latest_runs(list_runs(repo, sha, token)):
        name = run.get("name") or ""
        if name == SELF_WORKFLOW:
            continue
        if event and (run.get("event") or "") != event:
            continue
        runs.append(run)
    jobs = []
    for run in runs:
        for job in list_jobs(repo, int(run["id"]), token):
            job["workflow"] = run.get("name") or ""
            jobs.append(job)
    return runs, jobs


def job_finished(job: dict) -> bool:
    """True when the job has a terminal conclusion or is completed.

    The jobs API can keep status=in_progress for a few seconds after
    GitHub has already recorded the conclusion and unblocked needs.
    """
    conclusion = (job.get("conclusion") or "").lower()
    if conclusion in OK or conclusion in BAD:
        return True
    return (job.get("status") or "").lower() == "completed"


def lagging_unfinished(reasons: list[str]) -> bool:
    """True when the only pending work looks like a just-finished job.

    The last signal starts once its needs (including that job) are
    green. If it then publishes in_progress and exits, no later
    signal will complete the required check.
    """
    if any(r.startswith("missing workflow ") for r in reasons):
        return False
    lag = [
        r for r in reasons
        if r.startswith("job ") and r.split("=", 1)[-1] in {"in_progress", "queued", "waiting"}
    ]
    rest = [r for r in reasons if r not in lag and not r.startswith("run ")]
    if rest:
        return False
    return 1 <= len(lag) <= 3


def run_is_busy(run: dict, jobs: list[dict]) -> bool:
    """True when a run still has work that can fail the gate.

    The workflow that called us stays in_progress until this signal
    job exits, so a run whose only unfinished jobs are signal jobs
    (or the published ci_gate check) is not a reason to wait.
    """
    if (run.get("status") or "") in ("completed",):
        return False
    name = run.get("name") or ""
    run_jobs = [j for j in jobs if (j.get("workflow") or "") == name]
    if not run_jobs:
        return True
    for job in run_jobs:
        if (job.get("name") or "") in SKIP_JOBS:
            continue
        if not job_finished(job):
            return True
    return False


def pending(event: str, runs: list[dict], jobs: list[dict], into_main: bool = False) -> list[str]:
    """Why the gate should keep waiting."""
    reasons = []
    have = {(run.get("name") or "") for run in runs}
    expected = list(EXPECTED_BY_EVENT.get(event, EXPECTED))
    for name in expected:
        if name not in have:
            reasons.append(f"missing workflow {name}")
    for run in runs:
        name = run.get("name") or ""
        if name not in EXPECTED and name != SELF_WORKFLOW:
            # unexpected workflows (release, dependabot, and the like)
            # unless they are still running; then wait so we don't
            # miss a red job that started late.
            if run_is_busy(run, jobs):
                reasons.append(f"run {name}={run.get('status')}")
            continue
        if run_is_busy(run, jobs):
            reasons.append(f"run {name}={run.get('status')}")
    for job in jobs:
        if (job.get("name") or "") in SKIP_JOBS:
            continue
        if job_finished(job):
            continue
        status = (job.get("status") or "").lower() or "in_progress"
        reasons.append(f"job {job.get('name')}={status}")
    if into_main:
        names = {(job.get("name") or "") for job in jobs}
        for name in MAIN_EXPECTED_JOBS:
            if name not in names:
                reasons.append(f"job {name}=missing")
    return reasons


def _patch(url: str, token: str, body: dict) -> dict | list:
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="PATCH",
        headers={
            "Authorization": f"Bearer {token}",
            "accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "User-Agent": "mill-ci-gate",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as exc:
        _attach_body(exc)
        raise


def list_gate_checks(repo: str, sha: str, token: str) -> list[dict]:
    q = urllib.parse.urlencode({"check_name": SELF_WORKFLOW, "per_page": 100})
    data = _api(f"https://api.github.com/repos/{repo}/commits/{sha}/check-runs?{q}", token)
    return list(data.get("check_runs") or [])


def publish_check_run(
    repo: str,
    sha: str,
    token: str,
    status: str,
    conclusion: str = "",
    summary: str = "",
    lister=None,
    poster=None,
    patcher=None,
) -> None:
    """Publish the required check named ci_gate for this sha.

    A later signal updates the open check from an earlier signal, so
    an in_progress result cannot sit forever beside a newer success.
    """
    payload = {
        "name": SELF_WORKFLOW,
        "head_sha": sha,
        "status": status,
        "output": {"title": SELF_WORKFLOW, "summary": summary or conclusion or status},
    }
    if status == "completed":
        payload["conclusion"] = conclusion or "failure"
    checks = (lister or list_gate_checks)(repo, sha, token)
    named = [c for c in checks if (c.get("name") or "") == SELF_WORKFLOW and c.get("id")]
    named.sort(key=lambda c: int(c["id"]), reverse=True)
    open_checks = [c for c in named if (c.get("status") or "") != "completed"]
    if open_checks:
        try:
            (patcher or _patch)(
                f"https://api.github.com/repos/{repo}/check-runs/{open_checks[0]['id']}",
                token,
                payload,
            )
            return
        except urllib.error.HTTPError as exc:
            # A completed or foreign check cannot be updated; post a new one.
            if exc.code not in (403, 404, 422):
                raise
    (poster or _post)(f"https://api.github.com/repos/{repo}/check-runs", token, payload)


def evaluate_once(
    repo: str,
    sha: str,
    token: str,
    event: str,
    collector=None,
    publisher=None,
    sleep=time.sleep,
    now=time.time,
    rand=None,
) -> int:
    """One pass over the jobs on this sha.

    Does not sleep while other workflows are still running. If the only
    pending work is a small number of jobs that still look in_progress,
    retries a few times: the last signal can start after needs are
    green while the jobs API still lists a just-finished job as running.
    now and rand are accepted so callers can pass the same hooks as a
    waiter; this path does not use them.
    """
    del now, rand
    if collector is None:
        def collector(repo: str, sha: str, token: str):
            return collect(repo, sha, token, event=event)

    def publish(status: str, conclusion: str = "", summary: str = "") -> None:
        if publisher is not None:
            publisher(status, conclusion, summary)

    def one_pass():
        runs, jobs = collector(repo, sha, token)
        into_main = targets_main()
        ok, bad, results = evaluate(jobs, into_main=into_main)
        reasons = pending(event, runs, jobs, into_main=into_main)
        return ok, bad, results, reasons

    try:
        ok, bad, results, reasons = one_pass()
        tries = 0
        while ok and lagging_unfinished(reasons) and tries < SETTLE_TRIES:
            sleep(SETTLE_SLEEP_S)
            tries += 1
            ok, bad, results, reasons = one_pass()
    except Exception as exc:  # noqa: BLE001 - rate limits and API errors go red
        if rate_limited(exc):
            msg = "ci_gate failed: %s. %s" % (rate_limit_message(exc), error_detail(exc))
        else:
            msg = "ci_gate failed: GitHub API error: %s: %s %s" % (
                type(exc).__name__, exc, error_detail(exc),
            )
        print(msg)
        publish("completed", "failure", msg)
        return 1
    if not ok:
        msg = "ci_gate failed: " + ", ".join(bad)
        print("ci_gate jobs:", json.dumps(results, sort_keys=True))
        print(msg)
        publish("completed", "failure", msg)
        return 1
    if reasons:
        msg = "waiting: " + "; ".join(reasons)
        print(msg, flush=True)
        publish("in_progress", "", msg)
        return 0
    print("ci_gate jobs:", json.dumps(results, sort_keys=True))
    print("ci_gate ok")
    publish("completed", "success", "ci_gate ok")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true", help="decide in one pass; do not wait")
    ap.add_argument("--publish-check", action="store_true", help="post the required ci_gate check run")
    ap.add_argument("--wait", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    ap.add_argument("--sha", default=os.environ.get("HEAD_SHA") or os.environ.get("GITHUB_SHA", ""))
    ap.add_argument("--event", default=os.environ.get("EVENT_NAME", "pull_request"))
    ap.add_argument("--token", default=os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN", ""))
    args = ap.parse_args(argv)
    if args.wait or not args.once:
        ap.error("pass --once (the gate must not hold a runner while waiting)")
    if not (args.repo and args.sha and args.token):
        print("ci_gate failed: repo, sha, and token are required", file=sys.stderr)
        return 2
    publisher = None
    if args.publish_check:
        def publisher(status: str, conclusion: str = "", summary: str = "") -> None:
            publish_check_run(args.repo, args.sha, args.token, status, conclusion, summary)
    return evaluate_once(args.repo, args.sha, args.token, args.event, publisher=publisher)


if __name__ == "__main__":
    sys.exit(main())
