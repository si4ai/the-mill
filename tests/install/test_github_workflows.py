"""GitHub Actions supply-chain rules as checks, not prose.

Every third-party action is pinned to a full commit SHA, no workflow uses
pull_request_target, no job runs on a self-hosted runner, every workflow sets
top-level permissions, and every job that scans history clones it in full.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import textwrap
from pathlib import Path

import pytest
import yaml

from tests.shared_github import SHARED_PIN, VALIDATOR_PIN

ROOT = Path(__file__).resolve().parents[2]
WF = ROOT / ".github" / "workflows"
USES_RE = re.compile(r"^\s*-?\s*uses:\s*(\S+)", re.M)
SHA_REF_RE = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$")

def _code(p: Path) -> str:
    """Workflow text without comment lines (comments may name banned words)."""
    return "\n".join(ln for ln in p.read_text(encoding="utf-8").splitlines() if not ln.lstrip().startswith("#"))

def _workflows() -> list[Path]:
    return sorted(WF.glob("*.yml")) + sorted(WF.glob("*.yaml"))

def test_workflows_exist() -> None:
    names = {p.name for p in _workflows()}
    assert {"ci.yml", "release.yml", "codeql.yml"} <= names, names
    # Card 1485: no signal workflow, no separate Validator or rco workflow.
    assert not {"ci_gate.yml", "validator.yml", "rco.yml"} & names, names

def test_actions_pinned_to_full_sha() -> None:
    bad = []
    for p in _workflows():
        for ref in USES_RE.findall(p.read_text(encoding="utf-8")):
            if ref.startswith("./"):
                continue
            if not SHA_REF_RE.match(ref):
                bad.append(f"{p.name}: {ref}")
    assert not bad, bad

def test_no_pull_request_target_or_self_hosted() -> None:
    for p in _workflows():
        text = _code(p)
        assert "pull_request_target" not in text, p.name
        assert "self-hosted" not in text, p.name

def test_top_level_permissions_set() -> None:
    for p in _workflows():
        text = p.read_text(encoding="utf-8")
        assert re.search(r"^permissions:", text, re.M), p.name

def _job(text: str, name: str) -> str:
    body = text.split(f"\n  {name}:\n", 1)[1]
    nxt = re.search(r"\n  [a-z_]+:\n", body)
    return body[: nxt.start()] if nxt else body

def test_history_jobs_clone_full_history() -> None:
    """check_pack and both pytest jobs scan commit messages; shallow fails closed."""
    text = (WF / "ci.yml").read_text(encoding="utf-8")
    for name in ("check_pack", "select", "pytest_no_sql_run", "pytest_sql_run"):
        job = _job(text, name)
        # The si4ai/.github checkout (card 1336) and the rco pin checkout
        # hold a tool tree only, no mill history.
        own = (job.count("actions/checkout@")
               - job.count("repository: si4ai/.github")
               - job.count("repository: si4ai/repo-context-optimizer"))
        assert job.count("fetch-depth: 0") == own, name
        assert "fetch-depth: 0" in job, name

def test_publish_jobs_use_oidc_not_tokens() -> None:
    """No stored publish token. The only secret is the #339 private-name list."""
    text = _code(WF / "release.yml")
    assert "id-token: write" in text
    assert set(re.findall(r"secrets\.(\w+)", text)) == {"MILL_PRIVATE_NAMES"}
    assert "secrets." not in _job(text, "publish_pypi")
    assert "password:" not in text

def _on(text: str) -> str:
    """The top-level on: block of a workflow."""
    return text.split("\non:\n", 1)[1].split("\n\n", 1)[0]

def test_release_runs_only_on_v_tags_or_by_hand() -> None:
    """S-9: a push to main or a PR never starts release.yml."""
    on = _on((WF / "release.yml").read_text(encoding="utf-8"))
    assert re.search(r'^  push:\n    tags: \["v\*"\]$', on, re.M), on
    assert "branches" not in on and "pull_request" not in on and "schedule" not in on
    assert set(re.findall(r"^  (\w+):", on, re.M)) == {"push", "workflow_dispatch"}

def test_publish_jobs_are_gated_by_environment_and_event() -> None:
    text = _code(WF / "release.yml")
    pypi = _job(text, "publish_pypi")
    assert "name: pypi" in pypi and "startsWith(github.ref, 'refs/tags/v')" in pypi
    assert "testpypi" not in text.casefold() and "test.pypi.org" not in text
    jobs = set(re.findall(r"^  (\w+):\n    ", text.split("\njobs:\n", 1)[1], re.M))
    assert jobs == {"ci", "verify", "pass_gate", "publish_pypi"}, jobs

def test_publish_waits_for_the_validator_pass_gate() -> None:
    """no pypi publish without a validator pass at the tagged code (shared gate, on tag pushes only)."""
    text = _code(WF / "release.yml")
    gate = _job(text, "pass_gate")
    assert re.search(r"uses: si4ai/\.github/\.github/workflows/release_pass_gate\.yml@[0-9a-f]{40}", gate), gate
    assert "startsWith(github.ref, 'refs/tags/v')" in gate and "github.event_name == 'push'" in gate
    assert "needs: [verify, pass_gate]" in _job(text, "publish_pypi")

def test_publish_job_is_oidc_in_pypi_env_with_pinned_action() -> None:
    pypi = _job(_code(WF / "release.yml"), "publish_pypi")
    assert "id-token: write" in pypi and "name: pypi" in pypi
    assert re.search(r"uses: pypa/gh-action-pypi-publish@[0-9a-f]{40}", pypi), pypi
    assert "password" not in pypi and "secrets." not in pypi and "repository-url" not in pypi

def test_ci_and_codeql_never_publish() -> None:
    for name in ("ci.yml", "codeql.yml"):
        text = _code(WF / name)
        assert "id-token: write" not in text, name
        assert "pypi-publish" not in text and "twine upload" not in text, name

def test_tree_hygiene_runs_wherever_check_pack_runs() -> None:
    """S-11: whole-tree hygiene drift fails CI, not only the local hook."""
    ci = _job((WF / "ci.yml").read_text(encoding="utf-8"), "check_pack")
    verify = _job((WF / "release.yml").read_text(encoding="utf-8"), "verify")
    for name, job in (("ci check_pack", ci), ("release verify", verify)):
        assert "python tools/check_pack.py dist" in job, name
        assert "python tools/precommit_hygiene.py tree" in job, name

# #634: no PyPI vector. Everything CI installs from an index is hash-checked,
# so a CA or mirror compromise cannot swap a package into a run that release.yml
# gates on, and the publish job is the only one that can mint an OIDC token.
LOCK = ROOT / "tools" / "ci-lock"
PIP_BOOTSTRAP_RE = re.compile(
    r'^python -m pip install "pip @ https://files\.pythonhosted\.org/packages/[0-9a-f/]+/'
    r'pip-[0-9.]+-py3-none-any\.whl#sha256=[0-9a-f]{64}"$'
)
LOCAL_DIST_RE = re.compile(r"^python -m pip install --no-deps --no-build-isolation dist/the_mill-\*\.(tar\.gz|whl)$")
LOCK_INSTALL_RE = re.compile(r"^python -m pip install --require-hashes( --no-deps)? -r tools/ci-lock/([\w-]+\.txt)$")

def _run_lines(p: Path) -> list[str]:
    """Shell lines of every run: step, with backslash continuations joined."""
    out: list[str] = []
    lines = _code(p).splitlines()
    i = 0
    while i < len(lines):
        m = re.match(r"^(\s*)(?:- )?run: ?(.*)$", lines[i])
        if not m:
            i += 1
            continue
        indent, rest = len(m.group(1)), m.group(2).strip()
        body: list[str] = []
        if rest in ("|", ">", "|-", ">-"):
            i += 1
            while i < len(lines) and (not lines[i].strip() or len(lines[i]) - len(lines[i].lstrip()) > indent):
                body.append(lines[i].strip())
                i += 1
        else:
            body.append(rest)
            i += 1
        joined, cur = [], ""
        for ln in body:
            if ln.endswith("\\"):
                cur += ln[:-1].strip() + " "
                continue
            joined.append((cur + ln).strip())
            cur = ""
        out.extend(x for x in joined if x)
    return out

def _lock_reqs(path: Path) -> list[str]:
    """Requirement entries of a lock file, continuations joined."""
    entries, cur = [], ""
    for ln in path.read_text(encoding="utf-8").splitlines():
        s = ln.strip()
        if not s or s.startswith("#"):
            continue
        cur += s.rstrip("\\").strip() + " "
        if not s.endswith("\\"):
            entries.append(cur.strip())
            cur = ""
    return entries

def test_every_pip_install_in_workflows_is_hash_checked() -> None:
    """Only three install shapes: the hash-pinned pip wheel, a hashed lock, a local dist."""
    bad, seen_locks = [], set()
    for p in _workflows():
        for line in _run_lines(p):
            if re.search(r"\b(pip3?|uv|pipx|easy_install)\b.*\binstall\b", line):
                m = LOCK_INSTALL_RE.match(line)
                if m:
                    seen_locks.add(m.group(2))
                elif not (PIP_BOOTSTRAP_RE.match(line) or LOCAL_DIST_RE.match(line)):
                    bad.append(f"{p.name}: {line}")
            if re.search(r"\bpython -m build\b", line) and "--no-isolation" not in line:
                bad.append(f"{p.name}: isolated build fetches an unhashed backend: {line}")
    assert not bad, bad
    for name in seen_locks:
        assert (LOCK / name).is_file(), name

def test_ci_locks_are_fully_hashed_and_pinned() -> None:
    locks = sorted(LOCK.glob("*.txt"))
    assert {p.name for p in locks} >= {"build.txt", "ci.txt", "desk.txt"}, locks
    for p in locks:
        reqs = _lock_reqs(p)
        assert reqs, p.name
        for r in reqs:
            assert re.match(r"^[A-Za-z0-9._-]+(\[[\w,-]+\])?==[\w.+!-]+ ", r), (p.name, r)
            assert re.search(r"--hash=sha256:[0-9a-f]{64}", r), (p.name, r)

def test_ci_lock_pins_setuptools_for_sdist_install() -> None:
    """ci.txt must pin setuptools: --no-build-isolation sdist install needs mill_build's import."""
    lines = [
        ln.strip()
        for ln in (LOCK / "ci.in").read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    assert any(ln.startswith("setuptools") for ln in lines), lines
    lock = (LOCK / "ci.txt").read_text(encoding="utf-8")
    assert re.search(r"(?m)^setuptools==", lock), "ci.txt must pin setuptools with hashes"

UNSAFE_NOTE = "# The following packages are considered to be unsafe in a requirements file:"


def test_locks_keep_setuptools_through_a_dependabot_refresh() -> None:
    """Dependabot reruns pip-compile on ci.in and build.in. Its post-processing deletes the
    unsafe-packages section of the output unless the lock it started from has one, which
    drops setuptools (and pip) and breaks the --no-build-isolation install. So both locks
    are pip-compile files with --allow-unsafe, and .pip-tools.toml says so for both tools."""
    import tomllib

    for name, pins in (("ci.txt", ("pip", "setuptools")), ("build.txt", ("setuptools",))):
        lock = (LOCK / name).read_text(encoding="utf-8")
        assert "autogenerated by pip-compile" in lock and "--allow-unsafe" in lock, name
        head, note, tail = lock.partition(UNSAFE_NOTE)
        assert note, f"{name} lost its unsafe-packages section"
        for pin in pins:
            assert re.search(rf"(?m)^{pin}==\S+ \\\n    --hash=sha256:[0-9a-f]{{64}}", tail), (name, pin)
            assert not re.search(rf"(?m)^{pin}==", head), (name, pin)
    cfg = tomllib.loads((LOCK / ".pip-tools.toml").read_text(encoding="utf-8"))
    assert cfg["tool"]["pip-tools"]["allow-unsafe"] is True  # read by pip-compile
    assert cfg["pip-tools"]["allow-unsafe"] is True  # read by Dependabot


def test_ci_lock_runtime_lines_match_pyproject() -> None:
    """ci.in carries the pack's runtime deps verbatim, so CI tests what users resolve."""
    import tomllib

    deps = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["dependencies"]
    lines = [ln.strip() for ln in (LOCK / "ci.in").read_text(encoding="utf-8").splitlines()]
    lines = [ln for ln in lines if ln and not ln.startswith("#")]
    assert lines[: len(deps)] == deps, (lines, deps)

def test_runtime_dependencies_have_floors() -> None:
    """Every runtime dep names a >= floor; CI audits those floors (pack-floors.txt)."""
    import tomllib

    deps = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["dependencies"]
    for d in deps:
        assert re.match(r"^[A-Za-z0-9._-]+(\[[\w,-]+\])?>=[0-9][\w.]*$", d), d
    ci = _job((WF / "ci.yml").read_text(encoding="utf-8"), "check_pack")
    assert "pip-audit --disable-pip --no-deps -r pack-floors.txt" in ci, ci
    assert "pip-audit --disable-pip --require-hashes -r tools/ci-lock/ci.txt" in ci, ci

def test_build_is_hash_locked_and_dated_by_commit() -> None:
    build = _job((WF / "ci.yml").read_text(encoding="utf-8"), "build_pack")
    assert "python -m pip install --require-hashes -r tools/ci-lock/build.txt" in build, build
    assert "--no-isolation" in build and "SOURCE_DATE_EPOCH" in build, build

def _perm_block(text: str) -> dict[str, str]:
    """permissions: mapping right under the given text start (or {} for the inline form)."""
    m = re.search(r"^( *)permissions:(.*)$", text, re.M)
    if not m:
        return {"<missing>": "<missing>"}
    if m.group(2).strip() == "{}":
        return {}
    if m.group(2).strip():
        return {"<scalar>": m.group(2).strip()}
    ind, out = len(m.group(1)), {}
    for ln in text[m.end():].splitlines()[1:]:
        if not ln.strip():
            continue
        if len(ln) - len(ln.lstrip()) <= ind:
            break
        k, _, v = ln.strip().partition(":")
        out[k.strip()] = v.strip()
    return out

def test_permissions_are_minimal() -> None:
    """Top level read-only (release: none); id-token: write only in publish_pypi."""
    allowed_write = {("release.yml", "ci"): {"contents": "read", "actions": "read", "checks": "read",
                                             "security-events": "write", "issues": "read",
                                             "pull-requests": "read", "statuses": "read"},
                     ("ci.yml", "reuse"): {"contents": "read", "actions": "read", "checks": "read", "pull-requests": "read"},
                     ("ci.yml", "ci_gate"): {"contents": "read", "actions": "read", "checks": "read", "pull-requests": "read"},
                     ("release.yml", "pass_gate"): {"contents": "read", "statuses": "read"},
                     ("release.yml", "publish_pypi"): {"id-token": "write"},
                     ("ci.yml", "analyze"): {"contents": "read", "security-events": "write"},
                     ("ci.yml", "pr_text"): {"contents": "read", "issues": "read", "pull-requests": "read"},
                     ("ci.yml", "validator_pass"): {"contents": "read", "pull-requests": "read", "statuses": "read"},
                     ("ci.yml", "rco"): {"contents": "read", "pull-requests": "read"},
                     ("codeql.yml", "analyze"): {"contents": "read", "security-events": "write"},
                     ("pr_text.yml", "pr_text"): {"contents": "read", "issues": "read", "pull-requests": "read"}}
    for p in _workflows():
        text = _code(p)
        top = _perm_block(text.split("\njobs:\n", 1)[0])
        # macos-check.yml reads its own earlier runs to skip an unchanged main.
        if p.name == "macos-check.yml":
            assert top == {"contents": "read", "actions": "read"}, (p.name, top)
        else:
            assert top == ({} if p.name == "release.yml" else {"contents": "read"}), (p.name, top)
        body = text.split("\njobs:\n", 1)[1]
        for job in re.findall(r"^  ([\w-]+):\n", body, re.M):
            jb = _job("\n" + body, job)
            perms = _perm_block(jb) if re.search(r"^    permissions:", jb, re.M) else None
            want = allowed_write.get((p.name, job))
            if want is not None:
                assert perms == want, (p.name, job, perms)
            elif perms is not None:
                assert perms == {"contents": "read"}, (p.name, job, perms)
        if p.name != "release.yml":
            assert "id-token" not in text, p.name
    assert _code(WF / "release.yml").count("id-token: write") == 1

_PERM_RANK = {"none": 0, "read": 1, "write": 2}


def _declared_permissions(workflow: dict, job: dict) -> dict[str, str]:
    """Job-level permissions if set, else the workflow top-level mapping."""
    raw = job.get("permissions", workflow.get("permissions", {}))
    if raw in (None, {}):
        return {}
    if raw == "read-all":
        return {"*": "read"}
    if raw == "write-all":
        return {"*": "write"}
    if not isinstance(raw, dict):
        return {"<scalar>": str(raw)}
    return {str(k): str(v) for k, v in raw.items()}


def _permission_shortfalls(granted: dict[str, str], requested: dict[str, str]) -> list[str]:
    """Scopes the caller does not grant at the level a nested job requests.

    write covers read. A missing scope is none. A top-level * grant (read-all
    or write-all) covers every scope at that level.
    """
    miss: list[str] = []
    star = granted.get("*", "none")
    for scope, level in requested.items():
        if scope == "*":
            have = star
        else:
            have = granted.get(scope, star)
        if _PERM_RANK.get(have, 0) < _PERM_RANK.get(level, 99):
            miss.append(f"{scope}: {level} (have {have})")
    return miss


def _reusable_permission_shortfalls(caller_wf: dict, called_wf: dict, caller_job: dict) -> list[str]:
    """One line per nested job whose requested permissions exceed the caller."""
    granted = _declared_permissions(caller_wf, caller_job)
    out: list[str] = []
    for name, job in (called_wf.get("jobs") or {}).items():
        if not isinstance(job, dict):
            continue
        miss = _permission_shortfalls(granted, _declared_permissions(called_wf, job))
        if miss:
            out.append(f"{name}: {', '.join(miss)}")
    return out


def test_reusable_caller_grants_called_job_permissions() -> None:
    """A reusable-workflow caller cannot raise permissions, so each nested
    job's request must already be granted by the caller. A short grant fails
    the calling workflow at startup (release.yml calling ci.yml)."""
    short: list[str] = []
    for p in _workflows():
        data = yaml.safe_load(p.read_text(encoding="utf-8"))
        jobs = data.get("jobs") or {}
        for name, job in jobs.items():
            if not isinstance(job, dict):
                continue
            uses = job.get("uses") or ""
            if not isinstance(uses, str) or not uses.startswith("./"):
                continue
            path = uses[2:].split("@", 1)[0]
            called = yaml.safe_load((ROOT / path).read_text(encoding="utf-8"))
            miss = _reusable_permission_shortfalls(data, called, job)
            if miss:
                short.append(f"{p.name} job {name} -> {uses}: " + "; ".join(miss))
    assert not short, short


def test_reusable_caller_permissions_detect_a_shortfall() -> None:
    """The check fails on the short grant that blocked the v* tag release."""
    caller = {
        "permissions": {},
        "jobs": {
            "ci": {
                "permissions": {"contents": "read"},
                "uses": "./ci.yml",
            }
        },
    }
    called = {
        "permissions": {"contents": "read"},
        "jobs": {
            "build_pack": {"runs-on": "ubuntu-24.04"},
            "analyze": {
                "permissions": {
                    "contents": "read",
                    "security-events": "write",
                }
            },
        },
    }
    miss = _reusable_permission_shortfalls(caller, called, caller["jobs"]["ci"])
    assert miss and any("analyze" in line and "security-events: write" in line for line in miss), miss
    caller["jobs"]["ci"]["permissions"] = {
        "contents": "read",
        "security-events": "write",
    }
    assert _reusable_permission_shortfalls(caller, called, caller["jobs"]["ci"]) == []



def test_pack_rebuilds_byte_identical_in_ci_and_release() -> None:
    """F78: CI and release verify rebuild the commit and compare sha256 with dist/."""
    ci = _job((WF / "ci.yml").read_text(encoding="utf-8"), "build_pack")
    assert ci.index("python -m build --no-isolation") < ci.index("python tools/check_repro.py dist"), ci
    assert ci.index("python tools/check_repro.py dist") < ci.index("actions/upload-artifact@"), ci
    verify = _job((WF / "release.yml").read_text(encoding="utf-8"), "verify")
    for name, job in (("ci build_pack", ci), ("release verify", verify)):
        assert "python tools/check_repro.py dist" in job, name
    # verify rebuilds in the ci.txt env, so it must pin the build tools build.txt pins.
    build = {e.split(" ")[0] for e in _lock_reqs(LOCK / "build.txt")}
    ci_pins = {e.split(" ")[0] for e in _lock_reqs(LOCK / "ci.txt")}
    assert build <= ci_pins, build - ci_pins

def test_pack_uses_the_reproducible_backend_and_spdx_license() -> None:
    """F78: the in-tree backend normalizes both archives; the license is SPDX."""
    import tomllib

    py = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert py["build-system"]["build-backend"] == "mill_build"
    assert py["build-system"]["backend-path"] == ["build_backend"]
    assert py["project"]["license"] == "Apache-2.0"
    assert py["project"]["license-files"] == ["LICENSE"]
    assert "include build_backend/mill_build.py" in (ROOT / "MANIFEST.in").read_text(encoding="utf-8")

def test_no_expression_in_any_run_line() -> None:
    """F94: event text (PR title, body, comments) is untrusted. No run: line in
    any workflow expands a ${{ }} expression; values reach a shell only by env."""
    bad = [f"{p.name}: {ln}" for p in _workflows() for ln in _run_lines(p) if "${{" in ln]
    assert not bad, bad

def test_pr_text_scans_every_posted_text_read_only() -> None:
    """F94: PR and issue title, body and comments are scanned when posted and daily."""
    text = (WF / "pr_text.yml").read_text(encoding="utf-8")
    on = _on(text)
    assert "pull_request" not in on, on
    ci_on = _on((WF / "ci.yml").read_text(encoding="utf-8"))
    assert "pull_request:\n    # edited:" in ci_on and "types: [opened, edited, synchronize, reopened]" in ci_on, ci_on
    for ev in ("issues:", "issue_comment:", "schedule:", "workflow_dispatch:"):
        assert f"\n  {ev}" in "\n" + on, ev
    code = _code(WF / "pr_text.yml")
    assert "secrets." not in code
    assert "write" not in _job(code, "pr_text")
    assert re.search(r"github\.event\.[\w.]*(title|body)", code) is None
    # Card 1336: the event and sweep jobs live in si4ai/.github at the pin.
    assert f"uses: si4ai/.github/.github/workflows/pr_text.yml@{SHARED_PIN}" in _job(code, "pr_text")
    assert f"uses: si4ai/.github/.github/workflows/pr_text.yml@{SHARED_PIN}" in _job(_code(WF / "ci.yml"), "pr_text")
    assert "pip" not in code

def test_pr_text_never_runs_on_a_review_event() -> None:
    """F122 (#823): a review by a bot (Copilot's automatic review, even one that
    fails on quota) starts a pr_text run GitHub holds at action_required until a
    maintainer approves it. A bot review must never hold or delay a merge, so no
    workflow runs on a review event; the sweep reads review text instead."""
    for p in _workflows():
        on = _on(p.read_text(encoding="utf-8"))
        for ev in ("pull_request_review:", "pull_request_review_comment:"):
            assert f"\n  {ev}" not in on, f"{p.name} runs on {ev}"

def _on_block(text: str) -> str:
    return text.split("\non:\n", 1)[1].split("\n\n", 1)[0]

def test_required_workflows_run_in_the_merge_queue() -> None:
    """#810 (F109): ci holds the required checks on main (analyze runs in it
    since card 1485), so it must run on merge_group or a merge queue waits on
    them forever."""
    assert re.search(r"^  merge_group:", _on_block(_code(WF / "ci.yml")), re.M)

def test_check_pack_scans_the_queued_squash_message() -> None:
    """#810 (F109): in the merge queue HEAD is the squash commit GitHub will
    put on main, so check_pack scans that one message before it lands."""
    job = _job(_code(WF / "ci.yml"), "check_pack")
    m = re.search(r"- if: github\.event_name == 'merge_group'\n(?:\s+\S.*\n)*?\s+run: python tools/check_pack\.py --head-message\n", job)
    assert m, "check_pack job lacks the merge_group --head-message step"


def test_check_pack_scans_every_commit_on_pull_request() -> None:
    """Card 935 (F225): on pull_request, check_pack scans origin/main..HEAD so a
    merge commit of a release branch cannot land an unchecked commit."""
    job = _job(_code(WF / "ci.yml"), "check_pack")
    m = re.search(
        r"- if: github\.event_name == 'pull_request'\n(?:\s+\S.*\n)*?\s+run: \|\n"
        r"(?:\s+\S.*\n)*?\s+python tools/check_pack\.py --commits origin/main\.\.HEAD\n",
        job,
    )
    assert m, "check_pack job lacks the pull_request --commits origin/main..HEAD step"

def test_validator_pass_runs_in_the_queue_as_a_ci_job() -> None:
    """#810 (F110), card 1485: validator_pass is a job in ci.yml, which runs on
    merge_group and pull_request, so ci_gate waits on it."""
    code = _code(WF / "ci.yml")
    on = _on_block(code)
    assert re.search(r"^  merge_group:", on, re.M) and re.search(r"^  pull_request:", on, re.M), on
    assert f"uses: si4ai/.github/.github/workflows/validator.yml@{VALIDATOR_PIN}" in _job(code, "validator_pass")
    assert "secrets." not in _job(code, "validator_pass")
    assert not (WF / "validator.yml").exists()

def test_validator_pass_is_planned_only_when_the_base_is_main() -> None:
    """Card PRs onto a release branch have no Validator Pass. The job runs on
    pull_request and merge_group, but the plan leaves it out unless the base is
    main, so ci_gate does not fail the release queue."""
    job = _job(_code(WF / "ci.yml"), "validator_pass")
    assert "contains(fromJSON(needs.select.outputs.plan || '[]'), 'validator_pass')" in job
    from tests import shared_gate as gp
    pr = {"EVENT_NAME": "pull_request", "PR_BASE_REF": "release/0.8.21", "PR_HEAD_REF": "card/x"}
    assert "validator_pass" not in gp.plan({}, pr)
    assert "validator_pass" in gp.plan({}, dict(pr, PR_BASE_REF="main"))
    assert "validator_pass" not in gp.plan({}, {"EVENT_NAME": "merge_group", "MQ_BASE_REF": "refs/heads/release/0.8.21"})
    assert "validator_pass" in gp.plan({}, {"EVENT_NAME": "merge_group", "MQ_BASE_REF": "refs/heads/main"})


def test_precheck_diff_base_is_the_pr_or_queue_target() -> None:
    """On pull_request, precheck diffs against github.base_ref (release/* or
    main). On merge_group, github.base_ref is empty, so the job must use
    merge_group.base_ref; otherwise it diffs against origin/main and can fail
    the release queue on the already-folded range."""
    job = _job(_code(WF / "ci.yml"), "precheck")
    assert "github.base_ref" in job
    assert "github.event.merge_group.base_ref" in job
    assert "${BASE_REF#refs/heads/}" in job


def test_release_verify_requires_tag_on_main() -> None:
    """#762: a v* tag whose commit is not an ancestor of origin/main must fail
    verify before publish. fetch-depth 0 is already set; verify fetches main and
    refuses unless the tagged SHA is an ancestor of origin/main."""
    text = (WF / "release.yml").read_text(encoding="utf-8")
    verify = _job(text, "verify")
    assert "fetch-depth: 0" in verify, verify
    # Step is gated to tag pushes (same as the dist-name check); sha via env (F94).
    assert "if: startsWith(github.ref, 'refs/tags/v')" in verify
    assert "TAG_SHA: ${{ github.sha }}" in verify
    assert "git fetch --no-tags origin main" in verify
    assert 'git merge-base --is-ancestor "$TAG_SHA" origin/main' in verify
    # The ancestor check sits under the tagged-commit step, before publish.
    i_step = verify.index("Tagged commit is on main")
    i_fetch = verify.index("git fetch --no-tags origin main")
    i_anc = verify.index('git merge-base --is-ancestor "$TAG_SHA" origin/main')
    i_dist = verify.index("Tag matches the built version")
    assert i_step < i_fetch < i_anc < i_dist, (i_step, i_fetch, i_anc, i_dist)


def _tag_rule_script() -> str:
    verify = _job((WF / "release.yml").read_text(encoding="utf-8"), "verify")
    step = verify.split("      - name: Tagged commit is on main\n", 1)[1]
    body = step.split("        run: |\n", 1)[1].split("\n      - ", 1)[0]
    return textwrap.dedent(body)

def _git(cwd: Path, *args: str) -> str:
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}
    return subprocess.run(["git", *args], cwd=cwd, env=env, check=True,
                          capture_output=True, text=True).stdout.strip()

def _rule_bash(which=shutil.which, windows: bool = os.name == "nt") -> str:
    """The bash that runs the tag rule. On Windows a bare "bash" is found by CreateProcess in System32 first,
    which is the WSL launcher (rc 1 with no distro installed); the rule needs Git Bash, so take the bash PATH
    finds (the way test_required_gate_exit_status does) and refuse the launcher, falling back to the
    bin\\bash.exe next to the Git install."""
    found = which("bash") or ""
    if not windows:
        return found or "bash"
    low = found.lower().replace("/", "\\")
    if found and "\\windows\\" not in low:
        return found
    git = which("git")
    if git:
        for up in (1, 2):
            parents = Path(git).parents
            if len(parents) > up:
                cand = parents[up] / "bin" / "bash.exe"
                if cand.is_file():
                    return str(cand)
    raise AssertionError("no Git Bash found (bash on PATH: %r, git: %r)" % (found, git))


def test_release_verify_lets_a_prerelease_tag_publish_from_its_release_branch(tmp_path: Path) -> None:
    """A vX.Y.ZrcN tag may publish from a commit on release/X.Y.Z before the
    fold; a final tag still needs main, and an rc tag off its release branch
    or any other tag shape is refused."""
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", str(remote))
    work = tmp_path / "work"
    _git(tmp_path, "init", "-q", "-b", "main", str(work))
    (work / "f").write_text("1\n")
    _git(work, "add", "f")
    _git(work, "commit", "-q", "-m", "base")
    _git(work, "checkout", "-q", "-b", "release/0.8.22")
    (work / "f").write_text("2\n")
    _git(work, "commit", "-q", "-am", "release work")
    on_release = _git(work, "rev-parse", "HEAD")
    _git(work, "checkout", "-q", "-b", "card/x")
    (work / "f").write_text("3\n")
    _git(work, "commit", "-q", "-am", "card work")
    on_card = _git(work, "rev-parse", "HEAD")
    _git(work, "checkout", "-q", "main")
    on_main = _git(work, "rev-parse", "HEAD")
    _git(work, "push", "-q", str(remote), "main", "release/0.8.22", "card/x")
    clone = tmp_path / "clone"
    _git(tmp_path, "clone", "-q", str(remote), str(clone))
    script = tmp_path / "rule.sh"
    # Bytes with LF endings: write_text turns \n into CRLF on Windows, and bash fails on the CR.
    script.write_bytes(_tag_rule_script().encode("utf-8"))

    bash = _rule_bash()

    def run(tag: str, sha: str) -> tuple[int, str]:
        done = subprocess.run([bash, script.as_posix()], cwd=clone, capture_output=True, text=True,
                              env={**os.environ, "REF_NAME": tag, "TAG_SHA": sha})
        # bash output rides in the assertion message, so a failure shows its cause.
        return done.returncode, "%s at %s via %s: rc %d\nstdout:\n%s\nstderr:\n%s" % (
            tag, sha[:12], bash, done.returncode, done.stdout, done.stderr)

    def code(tag: str, sha: str) -> int:
        rc, why = run(tag, sha)
        seen.append(why)
        return rc

    seen: list[str] = []
    assert code("v0.8.21", on_main) == 0, seen[-1]
    assert code("v0.8.22", on_release) != 0, seen[-1]
    assert code("v0.8.22rc1", on_release) == 0, seen[-1]
    assert code("v0.8.22rc2", on_card) != 0, seen[-1]
    assert code("v0.8.23rc1", on_release) != 0, seen[-1]
    assert code("v0.8.22.dev1", on_release) != 0, seen[-1]
    assert code("vrc", on_main) != 0, seen[-1]
def test_ci_service_images_are_digest_pinned() -> None:
    """#763: every `services:` image in a workflow carries @sha256:<64 hex>."""
    pin = re.compile(r"^[^\s@]+@sha256:[0-9a-f]{64}$")
    bad: list[str] = []
    for path in _workflows():
        lines = _code(path).splitlines()
        in_services = False
        services_indent = 0
        for i, ln in enumerate(lines, 1):
            stripped = ln.lstrip(" ")
            indent = len(ln) - len(stripped)
            if re.match(r"services:\s*$", stripped):
                in_services = True
                services_indent = indent
                continue
            if in_services and stripped and indent <= services_indent and not stripped.startswith("#"):
                in_services = False
            if not in_services:
                continue
            m = re.match(r"image:\s*(\S+)\s*$", stripped)
            if not m:
                continue
            image = m.group(1).strip("\"'")
            if not pin.match(image):
                bad.append("%s:%d %s" % (path.name, i, image))
    assert bad == [], "service image missing digest pin: %s" % bad

def test_ci_mysql_service_matches_dependabot_docker_pin() -> None:
    """#763: the Dockerfile Dependabot watches names the same mysql pin as ci.yml."""
    ci = (WF / "ci.yml").read_text(encoding="utf-8")
    m = re.search(r"^\s+image:\s*(mysql:\S+)\s*$", ci, re.M)
    assert m, "ci.yml pytest_sql mysql image missing"
    image = m.group(1)
    assert "@sha256:" in image, image
    df = ROOT / ".github" / "docker" / "mysql" / "Dockerfile"
    assert df.is_file(), "missing Dependabot docker pin Dockerfile"
    assert ("FROM " + image) in df.read_text(encoding="utf-8"), (image, df.read_text(encoding="utf-8"))
    dep = (ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8")
    assert "package-ecosystem: docker" in dep
    assert "directory: /.github/docker/mysql" in dep
def test_publish_action_image_digest_is_pinned() -> None:
    """#761: the composite publish action pulls ghcr.io/pypa/gh-action-pypi-publish
    tagged with the action SHA (a mutable registry tag). publish_pypi must resolve
    that tag and fail unless its digest equals a pin kept next to the action SHA."""
    text = (WF / "release.yml").read_text(encoding="utf-8")
    pypi = _job(text, "publish_pypi")
    m = re.search(r"uses: pypa/gh-action-pypi-publish@([0-9a-f]{40})", pypi)
    assert m, pypi
    sha = m.group(1)
    assert f'ACTION_SHA: "{sha}"' in pypi, pypi
    dig = re.search(r'WANT_DIGEST: "(sha256:[0-9a-f]{64})"', pypi)
    assert dig, pypi
    # Pin kept next to the action SHA (comment on the uses: line).
    uses_line = next(ln for ln in text.splitlines() if "gh-action-pypi-publish@" in ln)
    assert dig.group(1) in uses_line, uses_line
    assert "ghcr.io/v2/pypa/gh-action-pypi-publish/manifests/" in pypi, pypi
    assert "docker-content-digest" in pypi, pypi
    assert 'test "$got" = "$WANT_DIGEST"' in pypi, pypi


def test_pytest_sql_runs_two_xdist_workers() -> None:
    """Card 944 (F-pytest-sql-xdist-2): pytest_sql runs the SQL suite with two xdist workers.

    sql_isolate already names a DB per PYTEST_XDIST_WORKER; CI must install
    pytest-xdist from the hash lock and pass -n 2 so the wall drops.
    """
    text = (WF / "ci.yml").read_text(encoding="utf-8")
    job = _job(text, "pytest_sql_run")
    assert re.search(r"run_selected_tests.py --from-env -- -m sql -n 2 --dist loadgroup\b", job), job
    assert "-n 2" in job and "--dist loadgroup" in job
    assert "--durations=50" in job and "junitxml=pytest-sql-junit.xml" in job
    lines = [
        ln.strip()
        for ln in (LOCK / "ci.in").read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    assert any(ln.startswith("pytest-xdist") for ln in lines), lines
    lock = (LOCK / "ci.txt").read_text(encoding="utf-8")
    assert "pytest-xdist==" in lock, "ci.txt must pin pytest-xdist with hashes"


def test_selector_has_no_pack_or_database_dependency() -> None:
    """Card 1127: the select job runs ci/test_select.py with system Python only."""
    text = _code(WF / "ci.yml")
    job = _job(text, "select")
    assert "needs:" not in job and "services:" not in job
    for name in ("pytest_no_sql_run", "pytest_sql_run"):
        assert f"{name}: ${{{{ steps.select.outputs.{name} }}}}" in job
    assert "run: python3 ci/test_select.py --github" in job
    assert "id: select" in job
    assert "pip install" not in job and "setup-python" not in job


def test_pytest_runners_are_conditional_and_gates_keep_required_names() -> None:
    text = _code(WF / "ci.yml")
    for name in ("pytest_sql", "pytest_no_sql"):
        run = _job(text, name + "_run")
        assert "needs: [select, build_pack, reuse]" in run
        assert f"if: needs.select.outputs.{name}_run == 'true' && " in run
        assert "python ci/run_selected_tests.py --from-env -- -m" in run
        gate = _job(text, name)
        assert f"needs: [select, reuse, {name}_run]" in gate
        assert "if: always() && !cancelled()" in gate
        assert "SELECT_RESULT: ${{ needs.select.result }}" in gate
        assert f"SELECTED: ${{{{ needs.select.outputs.{name}_run }}}}" in gate
        assert f"RUN_RESULT: ${{{{ needs.{name}_run.result }}}}" in gate
        assert 'test "$SELECT_RESULT" = success' in gate
        assert '[ "$SELECTED" = false ] || [ "$RUN_RESULT" = success ]' in gate
        assert '[ "$RUN_RESULT" = skipped ] && [ -n "$REUSED" ]' in gate
        assert "services:" not in gate and "uses:" not in gate
        assert "build_pack" not in gate
    assert "services:" in _job(text, "pytest_sql_run")
    assert "services:" not in _job(text, "pytest_no_sql_run")


def test_prose_inspectors_and_codeql_stay_unconditional() -> None:
    text = _code(WF / "ci.yml")
    for name in ("build_pack", "check_pack", "mill_cli_smoke", "precheck"):
        job = _job(text, name)
        assert not re.search(r"^    if:", job, re.M), name
        assert "needs.select" not in job, name
    codeql = _code(WF / "codeql.yml")
    assert "needs.select" not in codeql and "test_select" not in codeql


@pytest.mark.parametrize("select,selected,run,success", [
    ("success", "false", "skipped", True),
    ("success", "true", "success", True),
    ("success", "true", "failure", False),
    ("success", "true", "cancelled", False),
    ("success", "true", "skipped", False),
    ("success", "", "skipped", False),
    ("failure", "false", "skipped", False),
    ("skipped", "false", "skipped", False),
])
def test_required_gate_exit_status(select: str, selected: str, run: str, success: bool) -> None:
    text = _code(WF / "ci.yml")
    for name in ("pytest_sql", "pytest_no_sql"):
        gate = _job(text, name)
        shell = textwrap.dedent(gate.split("run: |\n", 1)[1])
        result = subprocess.run(
            [shutil.which("bash") or "bash", "-e", "-c", shell], capture_output=True, text=True,
            env={**os.environ, "SELECT_RESULT": select, "SELECTED": selected, "RUN_RESULT": run},
        )
        assert (result.returncode == 0) is success


def test_shared_org_workflows_use_one_pin() -> None:
    """Card 1336: every si4ai/.github call and the CI checkout of its scripts use
    tests/shared_github.py SHARED_PIN, so the tests check the code CI runs."""
    pins = []
    validator_pins = []
    for p in _workflows():
        code = _code(p)
        for name, pin in re.findall(r"uses: si4ai/\.github/\.github/workflows/([\w.-]+)@([0-9a-f]{40})", code):
            (validator_pins if name == "validator.yml" else pins).append(pin)
        pins += re.findall(r"repository: si4ai/\.github\n\s+ref: ([0-9a-f]{40})", code)
    assert len(pins) >= 5, pins
    assert set(pins) == {SHARED_PIN}, pins
    # validator_pass may use VALIDATOR_PIN; every validator.yml call uses that one pin.
    assert validator_pins and set(validator_pins) == {VALIDATOR_PIN}, validator_pins
    for name in ("check_pr_text.py", "check_validator_pass.py"):
        assert not (ROOT / "tools" / name).exists(), name


def test_the_tag_rule_bash_is_git_bash_not_the_wsl_launcher_on_windows(tmp_path: Path) -> None:
    """Card 1556: pytest_windows failed the tag rule test with rc 1 because the bare name "bash" reached
    System32's WSL launcher. The pick is checked here on any platform with a stand-in PATH."""
    launcher = r"C:\Windows\System32\bash.exe"
    git_bash = r"C:\Program Files\Git\bin\bash.exe"
    assert _rule_bash(lambda n: {"bash": git_bash}.get(n), windows=True) == git_bash
    assert _rule_bash(lambda n: "/usr/bin/bash", windows=False) == "/usr/bin/bash"
    root = tmp_path / "Git"
    (root / "bin").mkdir(parents=True)
    (root / "cmd").mkdir()
    (root / "bin" / "bash.exe").write_text("")
    git = str(root / "cmd" / "git.exe")
    got = _rule_bash(lambda n: {"bash": launcher, "git": git}.get(n), windows=True)
    assert Path(got) == root / "bin" / "bash.exe"
    with pytest.raises(AssertionError, match="no Git Bash"):
        _rule_bash(lambda n: {"bash": launcher}.get(n), windows=True)
