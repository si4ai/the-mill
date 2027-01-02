
# -*- coding: utf-8 -*-
"""Desk pick in the left rail updates every tab; MAIL perspective; SCORE roster members;
All rosters + desk reads every roster that desk belongs to; score-runs crawl waits for SCORE.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2] / "agent_coord" / "web" / "wall_ui"
BOOT = ROOT / "default" / "boot.js"
TODO = ROOT / "default" / "todo" / "todo-paint.js"
MAIL = ROOT / "default" / "mail" / "mail-paint.js"
MAIL_CSS = ROOT / "default" / "mail" / "mail.css"
PRIO = ROOT / "default" / "priorities" / "priorities-paint.js"
RD = ROOT / "default" / "rd"
APP = RD / "rd-app.js"
IMPACT = ROOT / "default" / "score" / "score-impact.js"
SHELL = ROOT / "default" / "shell.css"

NODE = shutil.which("node")


def _text(p: Path) -> str:
    return p.read_text(encoding="utf-8")


def test_desk_pick_helper_and_hosted_repaint_are_wired():
    boot = _text(BOOT)
    assert "window.wallPickedDesk = function ()" in boot
    sr = boot.split("async function selectRail(", 1)[1].split("function paintRailBook(", 1)[0]
    desk = sr.split('if (kind === "desk") {', 1)[1].split('if (kind === "project") {', 1)[0]
    assert "wallRepaintHostedForRail();" in desk
    assert "bookIsProject(nextQ) && window._floorRaw) {" not in desk
    assert "wallDeskRosters(id)" in sr
    assert "wallPickedDesk" in _text(TODO)
    assert _text(MAIL).count("wallPickedDesk") >= 3
    assert "wallPickedDesk" in _text(PRIO)


def test_mail_perspective_styles_live_in_mail_css():
    css = _text(MAIL_CSS)
    assert ".mail-letter.mail-from-picked" in css
    assert ".mail-room-msg.mail-from-picked" in css
    assert "mail-from-picked" not in _text(SHELL)
    assert len(SHELL.read_bytes().replace(b"\r\n", b"\n")) <= 16000
    mail = _text(MAIL)
    assert "mail-from-picked" in mail and "mail-to-picked" in mail


def test_all_rosters_desk_pick_collects_member_rosters():
    if not NODE:
        pytest.skip("node not installed")
    script = r"""
const fs = require('fs');
const boot = fs.readFileSync(process.argv[1], 'utf8');
function fn(name) {
  const i = boot.indexOf('function ' + name + '(');
  let d = 0;
  for (let k = boot.indexOf('{', i); k < boot.length; k++) {
    if (boot[k] === '{') d++;
    if (boot[k] === '}' && --d === 0) return boot.slice(i, k + 1);
  }
}
global.window = { __railRosterRows: [
  { name: 'Office', members: ['builder', 'auditor'] },
  { name: 'the-mill', members: ['builder'] },
  { name: 'Admin', members: ['auditor'] },
]};
let railRoster = '';
eval(fn('wallDeskRosters') + '; global.wallDeskRosters = wallDeskRosters; global.setR = r => { railRoster = r; };');
const all = wallDeskRosters('builder');
const unknown = wallDeskRosters('nobody');
setR('Admin');
const chosen = wallDeskRosters('builder');
process.stdout.write(JSON.stringify({ all, unknown, chosen }));
"""
    out = subprocess.run([NODE, "-e", script, str(BOOT)], capture_output=True, text=True, check=True)
    got = json.loads(out.stdout)
    assert got["all"] == ["Office", "the-mill"]
    assert got["unknown"] == ["Office"]
    assert got["chosen"] == ["Admin"]
    app = _text(APP)
    assert "p.rosters" in app


def test_score_scope_matches_roster_members_when_row_roster_is_a_family():
    if not NODE:
        pytest.skip("node not installed")
    script = r"""
require(process.argv[1] + '/rd-model.js');
const data = {
  agents: { 'the-mill': [{ owner: 'builder', alive: true }], Admin: [{ owner: 'auditor', alive: true }] },
  rosterList: [{ name: 'the-mill', members: ['builder'] }, { name: 'Admin', members: ['auditor'] }],
  povScores: { desks: [
    { desk: 'builder', roster: 'ship-desks', scores: [{ name: 'x', value: 1 }] },
    { desk: 'auditor', roster: 'ship-desks', scores: [{ name: 'x', value: 2 }] },
  ] },
};
function desks(sc) {
  const s = WallRd.score(WallRd.base(data, sc, Date.now()), {});
  return (s.rows || []).map(r => r.desk);
}
console.log(JSON.stringify({
  mill: desks({ rosters: ['the-mill'] }),
  admin: desks({ rosters: ['Admin'] }),
  office: desks({ rosters: ['Office'] }),
  only: desks({ rosters: ['the-mill'], only: ['builder'] }),
}));
"""
    out = subprocess.run([NODE, "-e", script, str(RD)], capture_output=True, text=True, check=True)
    got = json.loads(out.stdout)
    assert got["mill"] == ["builder"]
    assert got["admin"] == ["auditor"]
    assert got["office"] == ["builder", "auditor"]
    assert got["only"] == ["builder"]


def test_score_runs_crawl_waits_for_the_score_tab():
    src = _text(IMPACT)
    assert "function scoreImpactTabOn()" in src
    load = src.split("function scoreImpactLoadCtx(", 1)[1].split("function paintScoreImpact", 1)[0]
    assert "if (!scoreImpactTabOn()) return;" in load
    assert "!scoreImpactTabOn()" in src.split("function rest(", 1)[1].split("return one(", 1)[0]
