"""#723 (F94): PR and issue text get the commit-message hygiene rules."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.shared_github import shared_tools

ROOT = Path(__file__).resolve().parents[2]

# Card 1336: the script lives in si4ai/.github; test the pinned shared copy.
TOOLS = shared_tools()
sys.path.insert(0, str(TOOLS))
import check_pr_text as pt  # noqa: E402

# Built at runtime so this file stays clean under check_pack.
HOME_PATH = "/ho" + "me/zorbin/notes.txt"
EMAIL = "zorbin" + "@" + "corp-mail.co"
ADDR = "10.1" + ".2.3"
SCRIPT = TOOLS / "check_pr_text.py"
# The scan reads the tree with git, so git must be on PATH; Windows has no /usr/bin.
_PATH = os.environ.get("PATH", "") if os.name == "nt" else "/usr/bin:/bin"


def _run(tmp_path: Path, name: str, event: dict, cwd: Path | None = None) -> subprocess.CompletedProcess:
    path = tmp_path / "event.json"
    path.write_text(json.dumps(event), encoding="utf-8")
    env = {"GITHUB_EVENT_NAME": name, "GITHUB_EVENT_PATH": str(path), "PATH": _PATH}
    if os.name == "nt":
        env["SYSTEMROOT"] = os.environ.get("SYSTEMROOT", "")
    return subprocess.run(
        [sys.executable, str(SCRIPT), "event"], env=env, capture_output=True, text=True, cwd=cwd,
    )


@pytest.mark.parametrize("bad,kind", [(HOME_PATH, "home path with a login name"),
                                      (EMAIL, "email outside placeholder domains"),
                                      (ADDR, "non-documentation address")])
def test_pr_body_hit_fails_and_names_field_line_kind(tmp_path: Path, bad: str, kind: str) -> None:
    res = _run(tmp_path, "pull_request", {"pull_request": {"number": 87, "title": "#1 Fix", "body": f"ok\nsee {bad}\n"}})
    assert res.returncode == 1
    assert f"PR #87 body:2: {kind}" in res.stderr
    assert "pr-text hygiene FAIL" in res.stderr
    assert bad not in res.stderr + res.stdout and "zorbin" not in res.stderr + res.stdout


def test_pr_title_hit_fails(tmp_path: Path) -> None:
    res = _run(tmp_path, "pull_request", {"pull_request": {"number": 9, "title": f"#1 move {HOME_PATH}", "body": None}})
    assert res.returncode == 1 and "PR #9 title:1: home path" in res.stderr


@pytest.mark.parametrize("name,key", [("issue_comment", "issue"), ("pull_request_review_comment", "pull_request")])
def test_comment_hit_fails(tmp_path: Path, name: str, key: str) -> None:
    res = _run(tmp_path, name, {key: {"number": 5}, "comment": {"id": 77, "body": f"log at {HOME_PATH}"}})
    assert res.returncode == 1 and "#5 " in res.stderr and " 77:1: home path" in res.stderr


def test_clean_text_and_placeholders_pass(tmp_path: Path) -> None:
    body = ("Docs use desk@example.com, 192.0.2.1 and /ho" "me/<user>/x.\n"
            "Signed noreply: 1+desk@users.noreply.github.com\n")
    res = _run(tmp_path, "pull_request", {"pull_request": {"number": 1, "title": "#1 Clean", "body": body}})
    assert res.returncode == 0, res.stderr
    assert "0 hits" in res.stdout


def test_shell_metacharacters_are_plain_text(tmp_path: Path) -> None:
    """The body is data: a command substitution in it is never run."""
    # A relative marker: an absolute Windows temp path holds a login name the scan rightly flags.
    marker = Path("pwned-pr-text-marker")
    assert not marker.exists()
    body = "$(touch pwned-pr-text-marker) `touch pwned-pr-text-marker` ${{ github.token }}"
    res = _run(tmp_path, "pull_request", {"pull_request": {"number": 2, "title": "t", "body": body}})
    assert not marker.exists()
    assert res.returncode == 0, res.stderr
    assert "Traceback" not in res.stderr


def test_unknown_event_or_missing_file_fails_closed(tmp_path: Path) -> None:
    res = _run(tmp_path, "push", {})
    assert res.returncode == 1 and "pr-text ERROR" in res.stderr
    env = {"GITHUB_EVENT_NAME": "pull_request", "GITHUB_EVENT_PATH": str(tmp_path / "nope.json")}
    res = subprocess.run([sys.executable, str(SCRIPT), "event"], env=env, capture_output=True, text=True)
    assert res.returncode == 1 and "failing closed" in res.stderr


def test_sweep_reads_titles_bodies_and_both_comment_kinds(monkeypatch: pytest.MonkeyPatch) -> None:
    pages = {
        "/issues?": [{"number": 3, "title": "t", "body": f"x {EMAIL}", "pull_request": {}},
                     {"number": 4, "title": "t", "body": None}],
        "/issues/comments?": [{"id": 11, "issue_url": "https://h/repos/o/r/issues/4", "body": HOME_PATH}],
        "/pulls/comments?": [{"id": 12, "pull_request_url": "https://h/repos/o/r/pulls/3", "body": "fine"}],
        "/reviews?": [],
    }

    def fake_all(url: str, token: str) -> list:
        return next(v for k, v in pages.items() if k in url)

    monkeypatch.setattr(pt, "_all", fake_all)
    fails = pt.scan(pt.sweep_texts("o/r", ""))
    assert fails == ["PR #3 body:1: email outside placeholder domains", "#4 comment 11:1: home path with a login name"]



def test_sweep_reads_every_pr_review_body(monkeypatch: pytest.MonkeyPatch) -> None:
    """F122 (#823): no workflow runs on a review event, so the sweep reads each
    PR's review bodies (issues are skipped; a review with no body is fine)."""
    seen: list[str] = []

    def fake_all(url: str, token: str) -> list:
        seen.append(url)
        if "/pulls/3/reviews?" in url:
            return [{"id": 21, "body": f"see {HOME_PATH}"}, {"id": 22, "body": None}]
        if "/issues?" in url:
            return [{"number": 3, "title": "t", "body": "", "pull_request": {}},
                    {"number": 4, "title": "t", "body": ""}]
        return []

    monkeypatch.setattr(pt, "_all", fake_all)
    fails = pt.scan(pt.sweep_texts("o/r", ""))
    assert fails == ["PR #3 review 21:1: home path with a login name"]
    assert not [u for u in seen if "/pulls/4/" in u]

def test_file_mode_scans_a_body_before_posting(tmp_path: Path) -> None:
    f = tmp_path / "body.md"
    f.write_text("fine\n", encoding="utf-8")
    assert pt.main(["file", str(f)]) == 0
    f.write_text(f"fine\n{EMAIL}\n", encoding="utf-8")
    assert pt.main(["file", str(f)]) == 1


def test_pr_body_credential_shape_fails(tmp_path: Path) -> None:
    """PR text refuses credential shapes (kills the no-pr_text-hook mutant)."""
    ghp = "ghp_" + "A" * 36
    res = _run(
        tmp_path,
        "pull_request",
        {"pull_request": {"number": 88, "title": "#1 Fix", "body": "seed " + ghp + "\n"}},
    )
    assert res.returncode == 1
    assert "credential shape" in res.stderr
    assert ghp not in res.stderr + res.stdout


def _who() -> str:
    """Invented Title-case token; joined so this file stays clean under check_pack."""
    return "Wib" + "ble"


def test_pr_body_name_token_fails(tmp_path: Path) -> None:
    """Card 937 / F-pr-title-body-name-token: PR title and body use the commit-msg name-token rule."""
    who = _who()
    body = f"ok\n{who} chose the paragraph over table rows\n"
    res = _run(
        tmp_path,
        "pull_request",
        {"pull_request": {"number": 272, "title": "#1 Fix", "body": body}},
    )
    assert res.returncode == 1
    assert "PR #272 body:2: personal name token" in res.stderr
    assert who not in res.stderr + res.stdout


def test_pr_title_name_token_fails(tmp_path: Path) -> None:
    who = _who()
    res = _run(
        tmp_path,
        "pull_request",
        {"pull_request": {"number": 10, "title": f"#1 ask {who}", "body": "clean"}},
    )
    assert res.returncode == 1
    assert "PR #10 title:1: personal name token" in res.stderr
    assert who not in res.stderr + res.stdout


def test_comment_name_token_stays_on_generic_rules(tmp_path: Path) -> None:
    """Comments keep generic rules only; a Title-case token alone does not fail."""
    who = _who()
    res = _run(
        tmp_path,
        "issue_comment",
        {"issue": {"number": 5}, "comment": {"id": 99, "body": f"thanks {who}"}},
    )
    assert res.returncode == 0, res.stderr


def test_bot_authored_body_skips_name_token(tmp_path: Path) -> None:
    """Card 1103, card 1334: a dependabot-authored PR title and body skip the name-token rule, with a note."""
    who = _who()
    body = f"ok\n{who} chose the paragraph over table rows\n"
    res = _run(
        tmp_path,
        "pull_request",
        {"pull_request": {
            "number": 374,
            "title": "#1 Fix",
            "body": body,
            "user": {"type": "Bot", "login": "dependabot[bot]"},
        }},
    )
    assert res.returncode == 0, res.stderr
    assert "name-token rule skipped: dependabot-authored body" in res.stdout
    assert "personal name token" not in res.stderr
    assert who not in res.stderr + res.stdout
    assert "0 hits" in res.stdout


def test_human_authored_body_still_flags_name_token(tmp_path: Path) -> None:
    """A human (user.type User) title and body still take the name-token rule."""
    who = _who()
    body = f"ok\n{who} chose the paragraph over table rows\n"
    res = _run(
        tmp_path,
        "pull_request",
        {"pull_request": {
            "number": 272,
            "title": "#1 Fix",
            "body": body,
            "user": {"type": "User"},
        }},
    )
    assert res.returncode == 1
    assert "PR #272 body:2: personal name token" in res.stderr
    assert "name-token rule skipped" not in res.stdout + res.stderr
    assert who not in res.stderr + res.stdout


def test_bot_authored_body_with_email_still_fails(tmp_path: Path) -> None:
    """Skipping the name-token rule does not skip address, home-path, email, or credential rules."""
    who = _who()
    body = f"ok\nsee {EMAIL}\n{who} chose the paragraph over table rows\n"
    res = _run(
        tmp_path,
        "pull_request",
        {"pull_request": {
            "number": 377,
            "title": "#1 Fix",
            "body": body,
            "user": {"type": "Bot", "login": "dependabot[bot]"},
        }},
    )
    assert res.returncode == 1
    assert "PR #377 body:2: email outside placeholder domains" in res.stderr
    assert "personal name token" not in res.stderr
    assert "name-token rule skipped: dependabot-authored body" in res.stdout
    assert EMAIL not in res.stderr + res.stdout
    assert who not in res.stderr + res.stdout
    assert "zorbin" not in res.stderr + res.stdout


@pytest.mark.parametrize("action", ["opened", "edited"])
def test_desk_bot_body_name_token_fails(tmp_path: Path, action: str) -> None:
    """Card 1334: a desk bot is user.type Bot too, but only dependabot skips the rule."""
    who = _who()
    body = f"ok\n{who} chose the paragraph over table rows\n"
    res = _run(
        tmp_path,
        "pull_request",
        {"action": action, "pull_request": {
            "number": 84,
            "title": "#1 Fix",
            "body": body,
            "user": {"type": "Bot", "login": "si4ai-auditor[bot]"},
        }},
    )
    assert res.returncode == 1
    assert "PR #84 body:2: personal name token" in res.stderr
    assert "name-token rule skipped" not in res.stdout + res.stderr
    assert who not in res.stderr + res.stdout


def test_desk_bot_clean_body_passes(tmp_path: Path) -> None:
    res = _run(
        tmp_path,
        "pull_request",
        {"action": "opened", "pull_request": {
            "number": 85,
            "title": "#1 Fix",
            "body": "ok\nthe desk chose the paragraph over table rows\n",
            "user": {"type": "Bot", "login": "si4ai-auditor[bot]"},
        }},
    )
    assert res.returncode == 0, res.stderr
    assert "0 hits" in res.stdout


@pytest.mark.parametrize("login", ["dependabot-preview[bot]", "dependabot-fan[bot]", "Dependabot[bot]"])
def test_dependabot_lookalike_bot_is_scanned(tmp_path: Path, login: str) -> None:
    """Validator W2: only the exact dependabot[bot] login skips the name-token rule."""
    who = _who()
    res = _run(
        tmp_path,
        "pull_request",
        {"pull_request": {
            "number": 88,
            "title": "#1 Fix",
            "body": f"ok\n{who} chose the paragraph over table rows\n",
            "user": {"type": "Bot", "login": login},
        }},
    )
    assert res.returncode == 1
    assert "PR #88 body:2: personal name token" in res.stderr
    assert "name-token rule skipped" not in res.stdout


def test_user_named_like_dependabot_is_scanned(tmp_path: Path) -> None:
    """The skip needs user.type Bot and the dependabot login; a user account named alike is scanned."""
    who = _who()
    res = _run(
        tmp_path,
        "pull_request",
        {"pull_request": {
            "number": 86,
            "title": "#1 Fix",
            "body": f"ok\n{who} chose the paragraph over table rows\n",
            "user": {"type": "User", "login": "dependabot[bot]"},
        }},
    )
    assert res.returncode == 1
    assert "PR #86 body:2: personal name token" in res.stderr


def test_desk_bot_mid_line_cursor_passes(tmp_path: Path) -> None:
    """Card 1334: cursor is on the desk-word allowlist, so it passes mid-line; another tool name does not."""
    res = _run(
        tmp_path,
        "pull_request",
        {"pull_request": {
            "number": 87,
            "title": "#1 Fix",
            "body": "ok\nthe guide covers Cursor and the cloud agents\n",
            "user": {"type": "Bot", "login": "si4ai-builder[bot]"},
        }},
    )
    assert res.returncode == 0, res.stderr
    tool = "W" + "indsurf"
    res = _run(
        tmp_path,
        "pull_request",
        {"pull_request": {
            "number": 87,
            "title": "#1 Fix",
            "body": f"ok\nthe guide covers {tool} and the cloud agents\n",
            "user": {"type": "Bot", "login": "si4ai-builder[bot]"},
        }},
    )
    assert res.returncode == 1
    assert "PR #87 body:2: personal name token" in res.stderr


def test_missing_changelog_section_hints_and_does_not_fail(tmp_path: Path) -> None:
    body = "## summary\n\nwhat changed\n\n## claims\n\nclaim 1\n"
    res = _run(tmp_path, "pull_request", {"pull_request": {"number": 90, "title": "#1 Fix", "body": body}})
    assert res.returncode == 0, res.stderr
    assert "hint: PR body needs a one-line ## Changelog section" in res.stdout
    assert "0 hits" in res.stdout


def test_empty_changelog_section_hints(tmp_path: Path) -> None:
    body = "## summary\n\nx\n\n## Changelog\n\n## claims\n\ny\n"
    res = _run(tmp_path, "pull_request", {"pull_request": {"number": 91, "title": "#1 Fix", "body": body}})
    assert res.returncode == 0, res.stderr
    assert "hint: PR body needs a one-line ## Changelog section" in res.stdout


def test_present_changelog_section_has_no_hint(tmp_path: Path) -> None:
    body = "## summary\n\nx\n\n## Changelog\n\ncard 1120: generate the changelog at bump\n"
    res = _run(tmp_path, "pull_request", {"pull_request": {"number": 92, "title": "#1 Fix", "body": body}})
    assert res.returncode == 0, res.stderr
    assert "hint: PR body needs a one-line ## Changelog section" not in res.stdout


def test_dependabot_is_exempt_from_changelog_hint(tmp_path: Path) -> None:
    res = _run(
        tmp_path,
        "pull_request",
        {"pull_request": {
            "number": 375,
            "title": "bump stylelint from 17.16.0 to 18.0.0",
            "body": "Bumps stylelint.",
            "user": {"type": "Bot", "login": "dependabot[bot]"},
        }},
    )
    assert res.returncode == 0, res.stderr
    assert "hint: PR body needs a one-line ## Changelog section" not in res.stdout


def _pr_repo(tmp_path: Path, changed: str) -> tuple[Path, str, str]:
    """A git repo with base and head commits; head changes only `changed`."""
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
            cwd=repo, check=True, capture_output=True, text=True,
        ).stdout.strip()

    git("init", "-q")
    (repo / "README.md").write_text("base\n", encoding="utf-8")
    git("add", "-A")
    git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD")
    target = repo / changed
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("head\n", encoding="utf-8")
    git("add", "-A")
    git("commit", "-qm", "head")
    return repo, base, git("rev-parse", "HEAD")


def _pr_event(number: int, base: str, head: str) -> dict:
    """Real-shaped pull_request payload: base and head shas, no changed-file list."""
    return {"pull_request": {
        "number": number, "title": "#1 Docs", "body": "docs only",
        "base": {"sha": base}, "head": {"sha": head},
    }}


def test_docs_only_is_exempt_from_changelog_hint(tmp_path: Path) -> None:
    repo, base, head = _pr_repo(tmp_path, "docs/dev/BUILD.md")
    res = _run(tmp_path, "pull_request", _pr_event(93, base, head), cwd=repo)
    assert res.returncode == 0, res.stderr
    assert "hint: PR body needs a one-line ## Changelog section" not in res.stdout


def test_code_change_is_not_docs_only_exempt(tmp_path: Path) -> None:
    repo, base, head = _pr_repo(tmp_path, "tools/x.py")
    res = _run(tmp_path, "pull_request", _pr_event(94, base, head), cwd=repo)
    assert res.returncode == 0, res.stderr
    assert "hint: PR body needs a one-line ## Changelog section" in res.stdout
