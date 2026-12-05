"""Card 1446: a claim with planned files shows the rco overlap hint, and is never blocked by it."""
from __future__ import annotations

import json
import shutil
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


def _has_real_rco() -> bool:
    """True when a real `rco` that knows `merge-check --planned` is on PATH. No stand-in is used."""
    exe = shutil.which("rco")
    if not exe:
        return False
    done = subprocess.run([exe, "merge-check", "--help"], capture_output=True, text=True)
    return done.returncode == 0 and "--planned" in done.stdout


needs_rco = pytest.mark.skipif(not _has_real_rco(), reason="no real rco with merge-check --planned on PATH")


def fake_call(body: dict):
    if body.get("need"):
        return {"ok": True, "result": [CARDS[body["need"]]]}
    return {"ok": True, "result": {"cards": [{k: v for k, v in c.items() if k != "detail"} for c in CARDS.values()]}}


def args(need: str = "mine", raw: bool = False):
    return SimpleNamespace(cmd="claim", project="the-mill", need=need, raw=raw)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A real git checkout with three files on `main`; the hint runs the real rco in it."""
    top = tmp_path / "work"
    (top / "src").mkdir(parents=True)
    for name in "abc":
        (top / "src" / f"{name}.py").write_text(f"def {name}():\n    pass\n", encoding="utf-8")
    git = ["git", "-C", str(top), "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run([*git, "init", "-q", "-b", "main"], check=True)
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "base"], check=True)
    monkeypatch.setenv("MILL_RCO_ONTO", "main")
    monkeypatch.chdir(top)
    return top


@needs_rco
def test_a_card_with_planned_files_shows_the_hint_and_keeps_the_claim(repo):
    row = {"ok": True, "result": {"need_id": "mine", "status": "claimed"}}
    got = rco_hint.attach(row, args(), fake_call, {"owner": "builder"})
    assert got["ok"] is True and got["result"] == row["result"]          # the claim is untouched
    assert got["rco_overlap_hint"].startswith(rco_hint.HINT_NOTE)       # placeholder wording
    # what the real rco says: card 8 plans src/a.py too (only the claimed peer with a list is passed)
    assert "## card 8" in got["rco_overlap_hint"] and "same file: `src/a.py`" in got["rco_overlap_hint"]
    assert "card 9" not in got["rco_overlap_hint"] and "card 10" not in got["rco_overlap_hint"]


def test_no_planned_list_means_no_hint(repo):
    row = {"ok": True, "result": {"need_id": "plain"}}
    assert rco_hint.attach(row, args("plain"), fake_call, {}) == row


@pytest.mark.parametrize("detail,expected", [
    ("Planned files: a.py", True), ("x\nPlanned files:\n- a.py\n", True), ("planned files: a.py, b.py", True),
    ("Planned files:\n\nnext paragraph", False), ("Planned files:", False), ("no list", False), ("", False),
    (None, False),
])
def test_planned_list_convention(detail, expected):
    assert rco_hint.has_planned(detail) is expected


def test_a_refused_claim_gets_no_hint(repo):
    row = {"ok": False, "error": "claim: refused"}
    assert rco_hint.attach(row, args(), fake_call, {}) == row


def test_rco_missing_never_changes_the_reply(repo, monkeypatch, tmp_path):
    row = {"ok": True, "result": {"need_id": "mine"}}
    monkeypatch.setenv("PATH", str(tmp_path / "nowhere"))
    assert rco_hint.attach(row, args(), fake_call, {}) == row


@needs_rco
def test_a_failing_rco_gives_no_hint(repo, monkeypatch):
    monkeypatch.setenv("MILL_RCO_ONTO", "no-such-ref")       # the real rco refuses a ref that is not a commit
    row = {"ok": True, "result": {"need_id": "mine"}}
    assert rco_hint.attach(row, args(), fake_call, {}) == row


@needs_rco
def test_outside_a_git_checkout_there_is_no_hint(repo, tmp_path, monkeypatch):
    elsewhere = tmp_path / "plain"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    row = {"ok": True, "result": {"need_id": "mine"}}
    assert rco_hint.attach(row, args(), fake_call, {}) == row


def test_a_wall_error_while_reading_cards_never_fails_the_claim(repo):
    def boom(body):
        raise RuntimeError("wall down")

    row = {"ok": True, "result": {"need_id": "mine"}}
    assert rco_hint.attach(row, args(), boom, {}) == row


@needs_rco
def test_a_slow_hint_is_dropped_at_the_deadline(repo, monkeypatch):
    monkeypatch.setenv("MILL_RCO_HINT_S", "0.01")            # the real rco cannot start and finish in 10 ms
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


@needs_rco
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
    assert "## card 8" in out["rco_overlap_hint"] and "same file: `src/a.py`" in out["rco_overlap_hint"]
