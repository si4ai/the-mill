"""Card 1446: a claim with planned files shows the rco overlap hint, and is never blocked by it."""
from __future__ import annotations

import json
import os
import stat
import subprocess
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from agent_coord.client import http, rco_hint

PLANNED = "Fix the loader.\n\nPlanned files: src/a.py, src/b.py\n- src/c.py\n\nDone when: it loads.\n"
CARDS = {
    "mine": {"id": 7, "need_id": "mine", "status": "claimed", "detail": PLANNED},
    "peer": {"id": 8, "need_id": "peer", "status": "claimed", "detail": "Planned files:\n- src/a.py\n"},
    "plain": {"id": 9, "need_id": "plain", "status": "claimed", "detail": "no list here"},
    "idle": {"id": 10, "need_id": "idle", "status": "open", "detail": "Planned files: src/a.py"},
}


def fake_call(body: dict):
    if body.get("need"):
        return {"ok": True, "result": [CARDS[body["need"]]]}
    return {"ok": True, "result": {"cards": [{k: v for k, v in c.items() if k != "detail"} for c in CARDS.values()]}}


def args(need: str = "mine", raw: bool = False):
    return SimpleNamespace(cmd="claim", project="the-mill", need=need, raw=raw)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A git checkout to claim in, and a fake rco that records its argv and the plan files."""
    top = tmp_path / "work"
    top.mkdir()
    subprocess.run(["git", "init", "-q", str(top)], check=True)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    rco = bin_dir / "rco"
    rco.write_text('#!/bin/sh\necho "$@" > "$RCO_ARGV"\n'
                   'for a in "$@"; do case "$prev" in --planned) cp "$a" "$RCO_ARGV.plan";; '
                   '--others) cp "$a" "$RCO_ARGV.others";; esac; prev=$a; done\n'
                   'echo "## overlap with card 8: src/a.py"\n', encoding="utf-8")
    rco.chmod(rco.stat().st_mode | stat.S_IXUSR)
    argv = tmp_path / "argv"
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("RCO_ARGV", str(argv))
    monkeypatch.setenv("MILL_RCO_ONTO", "origin/release/9")
    monkeypatch.chdir(top)
    return argv


def test_a_card_with_planned_files_shows_the_hint_and_keeps_the_claim(repo):
    row = {"ok": True, "result": {"need_id": "mine", "status": "claimed"}}
    got = rco_hint.attach(row, args(), fake_call, {"owner": "builder"})
    assert got["ok"] is True and got["result"] == row["result"]          # the claim is untouched
    assert got["rco_overlap_hint"].startswith(rco_hint.HINT_NOTE)       # placeholder wording
    assert "## overlap with card 8: src/a.py" in got["rco_overlap_hint"]
    argv = repo.read_text().split()
    assert argv[:1] == ["merge-check"] and "--planned" in argv and argv[argv.index("--card") + 1] == "7"
    assert argv[argv.index("--onto") + 1] == "origin/release/9" and "origin/release/9" in argv[1:2]
    assert argv[-2:] == ["--format", "markdown"]
    assert repo.with_name("argv.plan").read_text() == PLANNED
    others = json.loads(repo.with_name("argv.others").read_text())
    # only the other claimed card with a planned list: not the plain one, not the open one
    assert others == {"schema": "rco.plans/1", "cards": [{"card": "8", "detail": CARDS["peer"]["detail"]}]}


def test_no_planned_list_means_no_hint_and_no_rco_run(repo):
    row = {"ok": True, "result": {"need_id": "plain"}}
    assert rco_hint.attach(row, args("plain"), fake_call, {}) == row
    assert not repo.exists()


@pytest.mark.parametrize("detail,expected", [
    ("Planned files: a.py", True), ("x\nPlanned files:\n- a.py\n", True), ("planned files: a.py, b.py", True),
    ("Planned files:\n\nnext paragraph", False), ("Planned files:", False), ("no list", False), ("", False),
    (None, False),
])
def test_planned_list_convention(detail, expected):
    assert rco_hint.has_planned(detail) is expected


def test_a_refused_claim_gets_no_hint(repo):
    row = {"ok": False, "error": "claim: refused"}
    assert rco_hint.attach(row, args(), fake_call, {}) == row and not repo.exists()


def test_rco_missing_never_changes_the_reply(repo, monkeypatch, tmp_path):
    row = {"ok": True, "result": {"need_id": "mine"}}
    monkeypatch.setenv("PATH", str(tmp_path / "nowhere"))
    assert rco_hint.attach(row, args(), fake_call, {}) == row


def test_a_failing_rco_gives_no_hint(repo, tmp_path):
    (tmp_path / "bin" / "rco").write_text("#!/bin/sh\necho oops >&2\nexit 2\n", encoding="utf-8")
    row = {"ok": True, "result": {"need_id": "mine"}}
    assert rco_hint.attach(row, args(), fake_call, {}) == row


def test_outside_a_git_checkout_there_is_no_hint(repo, tmp_path, monkeypatch):
    elsewhere = tmp_path / "plain"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    row = {"ok": True, "result": {"need_id": "mine"}}
    assert rco_hint.attach(row, args(), fake_call, {}) == row and not repo.exists()


def test_a_wall_error_while_reading_cards_never_fails_the_claim(repo):
    def boom(body):
        raise RuntimeError("wall down")

    row = {"ok": True, "result": {"need_id": "mine"}}
    assert rco_hint.attach(row, args(), boom, {}) == row


def test_a_slow_hint_is_dropped_at_the_deadline(repo, tmp_path, monkeypatch):
    (tmp_path / "bin" / "rco").write_text("#!/bin/sh\nsleep 5\n", encoding="utf-8")
    monkeypatch.setenv("MILL_RCO_HINT_S", "0.5")
    row = {"ok": True, "result": {"need_id": "mine"}}
    assert rco_hint.attach(row, args(), fake_call, {}) == row


def test_the_hint_can_be_turned_off_and_raw_stays_lean(repo, monkeypatch):
    row = {"ok": True, "result": {"need_id": "mine"}}
    monkeypatch.setenv("MILL_RCO_HINT_S", "0")
    assert rco_hint.attach(row, args(), fake_call, {}) == row
    monkeypatch.setenv("MILL_RCO_HINT_S", "10")
    assert rco_hint.attach(row, args(raw=True), fake_call, {}) == row
    other = SimpleNamespace(cmd="todo", project="the-mill", need="mine", raw=False)
    assert rco_hint.attach(row, other, fake_call, {}) == row


def test_claim_prints_the_hint_in_the_reply_and_exits_0(repo, capsys):
    reply = {"ok": True, "result": {"need_id": "mine", "status": "claimed", "volunteer": "builder"}}

    def call(body):
        return reply if body.get("verb") == "claim" else fake_call(body)

    with patch.object(http, "mill_http_call", side_effect=call), patch(
            "agent_coord.client.outbound.body_from_args",
            return_value={"verb": "claim", "project": "the-mill", "need": "mine", "owner": "builder"}):
        rc = http.mill_http_from_args(args())
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["result"]["status"] == "claimed"
    assert "## overlap with card 8: src/a.py" in out["rco_overlap_hint"]
