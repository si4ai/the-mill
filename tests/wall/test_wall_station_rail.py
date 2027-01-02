# -*- coding: utf-8 -*-
"""Left rail: Roster dropdown + flat Desks list with live status indicators; Admin keeps Stations.

Runs lib/data.js and boot.js rail painters in Node against GET /api/pov?part=desks and
GET /api/pov?part=rosters shapes.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2] / "agent_coord" / "web" / "wall_ui"
DATA = ROOT / "lib" / "data.js"
BOOT = ROOT / "default" / "boot.js"
BOARD = ROOT / "default" / "board.html"
RD_APP = ROOT / "default" / "rd" / "rd-app.js"

NOW = "2026-11-13T02:00:00Z"
ROWS = [
    {"name": "builder", "connected": True, "lan_ip": "192.0.2.10", "last_connected": "2026-11-13T00:58:12Z", "n": 2, "doings": [{"state": "active"}]},
    {"name": "validator", "connected": True, "lan_ip": "192.0.2.10", "last_connected": "2026-11-13T01:30:00Z", "n": 1, "doings": [{"state": "waiting"}]},
    {"name": "wall-ui", "connected": True, "lan_ip": "192.0.2.20", "last_connected": "2026-11-13T01:55:00Z", "n": 0, "doings": []},
    {"name": "auditor", "connected": False, "lan_ip": "192.0.2.20", "last_connected": "2026-11-12T23:00:00Z", "n": 0, "doings": []},
    {"name": "old-a", "connected": False, "lan_ip": "192.0.2.30", "last_connected": "2026-11-01T00:00:00Z"},
    {"name": "old-b", "connected": False, "lan_ip": "192.0.2.30", "last_connected": "2026-11-06T02:00:00Z"},
    {"name": "stale", "connected": False, "lan_ip": "192.0.2.40", "last_connected": "2026-11-06T01:59:00Z"},
    {"name": "never-desk", "connected": False, "lan_ip": "", "last_connected": None},
]
DOING = {
    "auditor": {"owner": "auditor", "reach": "wake", "alive": False},
}
ROSTERS = [
    {"name": "Office", "desks": 8, "members": [r["name"] for r in ROWS]},
    {"name": "the-mill", "desks": 3, "members": ["builder", "validator", "wall-ui"]},
    {"name": "audit", "desks": 2, "members": ["auditor", "unseen-member"]},
]

HARNESS = r"""
const fs = require('fs');
global.window = global;
(0, eval)(fs.readFileSync(process.argv[1], 'utf8'));
const rows = JSON.parse(process.argv[2]);
const now = Date.parse(process.argv[3]);
const members = JSON.parse(process.argv[4]);
const doing = JSON.parse(process.argv[5]);
const pickSt = s => ({ip: s.ip, n: s.n, live: s.live, ago: s.ago, desks: s.desks});
process.stdout.write(JSON.stringify({
  allStations: wallStations(rows, now).map(pickSt),
  railStations: wallRailStations(rows, now).map(pickSt),
  days: WALL_STATION_RAIL_DAYS,
  desksAll: wallRailDesks(rows, now, null, doing),
  desksRoster: wallRailDesks(rows, now, members, doing),
  desksAz: wallRailOrder(wallRailDesks(rows, now, null, doing), 'az', 'desk'),
}));
"""


def _run(rows=ROWS, now=NOW, members=None, doing=None):
    if not shutil.which("node"):
        pytest.skip("node not installed")
    out = subprocess.run(
        ["node", "-e", HARNESS, str(DATA), json.dumps(rows), now, json.dumps(members), json.dumps(doing or {})],
        capture_output=True, text=True, encoding="utf-8", check=True,
    )
    return json.loads(out.stdout)


def test_admin_stations_keeps_every_station_including_never():
    r = _run()
    assert r["days"] == 7
    assert [s["ip"] for s in r["allStations"]] == ["192.0.2.20", "192.0.2.10", "192.0.2.30", "192.0.2.40", ""]
    assert r["allStations"][-1]["ago"] == "never"


def test_station_last_connection_is_its_latest_row():
    r = _run()
    by = {s["ip"]: s for s in r["allStations"]}
    assert by["192.0.2.30"]["n"] == 2 and by["192.0.2.30"]["ago"] == "7d ago"
    assert by["192.0.2.10"]["desks"] == ["builder", "validator"]


def test_short_ago_steps():
    rows = [
        {"name": "a", "connected": False, "lan_ip": "a", "last_connected": "2026-11-13T01:59:30Z"},
        {"name": "b", "connected": False, "lan_ip": "b", "last_connected": "2026-11-13T01:55:00Z"},
        {"name": "c", "connected": False, "lan_ip": "c", "last_connected": "2026-11-11T03:00:00Z"},
    ]
    assert [d["ago"] for d in _run(rows)["desksAll"]] == ["now", "5m ago", "47h ago"]


def test_rail_desks_status_classification_and_recent_order():
    r = _run(doing=DOING)
    desks = r["desksAll"]
    by = {d["name"]: d for d in desks}
    assert by["builder"]["state"] == "working" and by["builder"]["live"] is True
    assert by["validator"]["state"] == "waiting" and by["validator"]["live"] is True
    assert by["wall-ui"]["state"] == "idle" and by["wall-ui"]["live"] is True
    assert by["auditor"]["state"] == "wake" and by["auditor"]["live"] is False
    assert by["old-b"]["state"] == "disconnected" and by["old-b"]["ago"] == "7d ago"
    assert by["never-desk"]["state"] == "disconnected" and by["never-desk"]["ago"] == "never"
    # Recent order: working -> waiting -> idle -> wake -> disconnected (newest first, never last)
    assert [d["name"] for d in desks[:4]] == ["builder", "validator", "wall-ui", "auditor"]
    assert desks[-1]["name"] == "never-desk"


def test_rail_desks_az_sort_orders_alphabetically():
    r = _run(doing=DOING)
    names = [d["name"] for d in r["desksAz"]]
    assert names == sorted(names, key=str.lower)


def test_rail_desks_filters_to_roster_members_and_includes_unseen():
    r = _run(members=["auditor", "unseen-member"], doing=DOING)
    assert [(d["name"], d["state"]) for d in r["desksRoster"]] == [
        ("auditor", "wake"),
        ("unseen-member", "disconnected"),
    ]


def test_rail_markup_has_roster_dropdown_and_no_stations_section():
    html = BOARD.read_text(encoding="utf-8")
    assert '<select id="rail-roster"' in html
    assert '<span class="rail-lbl">Desks</span>' in html
    assert '<span class="rail-lbl">Stations</span>' not in html
    assert 'id="admin-stations-body"' in html
    assert html.count('id="rail-sort"') == 1
    assert [m for m in ("recent", "az") if f'data-rail-sort="{m}"' in html] == ["recent", "az"]
    assert 'data-rail-sort="size"' not in html


def test_narrow_rail_hides_the_time_label():
    css = (ROOT / "default" / "board.css").read_text(encoding="utf-8")
    assert "body.rail-narrow .rail-book .ago { display: none; }" in css


# Run boot.js's own paintRosterSelect + paintDesks + paintAdminStations in Node with a stub DOM.
PAINT = r"""
const fs = require('fs');
global.window = global;
(0, eval)(fs.readFileSync(process.argv[1], 'utf8'));
const boot = fs.readFileSync(process.argv[2], 'utf8').replace(/\r\n/g, '\n');
function fn(name) {
  const i = boot.indexOf('function ' + name + '(');
  if (i < 0) throw new Error('no ' + name);
  let d = 0;
  for (let k = boot.indexOf('{', i); k < boot.length; k++) {
    if (boot[k] === '{') d++;
    if (boot[k] === '}' && --d === 0) return boot.slice(i, k + 1);
  }
}
const esc = boot.match(/const esc = .*\n/)[0];
const hosts = {};
global.document = {
  getElementById: id => (hosts[id] = hosts[id] || {id, dataset: {}, innerHTML: '', value: ''}),
};
let fetches = 0;
global.fetch = () => { fetches++; return Promise.reject(new Error('no fetch')); };
global.XMLHttpRequest = function () { fetches++; };
Date.now = () => Date.parse(process.argv[5]);
global.WALL_DOING = { state: 'ok', byOwner: JSON.parse(process.argv[6]) };
global.wallRailSort = () => 'recent';
let railRoster = '';
(0, eval)(
  esc +
  fn('paintRailBook') + '\n' +
  fn('paintAdminStations') + '\n' +
  fn('rosterMembersFor') + '\n' +
  fn('paintRosterSelect') + '\n' +
  fn('deskStatusInfo') + '\n' +
  fn('paintDesks') + '\n' +
  'global.paintRosterSelect = paintRosterSelect; global.paintDesks = paintDesks; global.setRoster = r => { railRoster = r; };'
);
const rows = JSON.parse(process.argv[3]);
const rosters = JSON.parse(process.argv[4]);
paintRosterSelect({ rows: rosters });
paintDesks({ mine: '', rows });
const allHtml = hosts['rail-desks'].innerHTML;
const selectHtml = hosts['rail-roster'].innerHTML;
const adminHtml = hosts['admin-stations-body'].innerHTML;

setRoster('the-mill');
paintDesks({ mine: '', rows });
const filteredHtml = hosts['rail-desks'].innerHTML;

process.stdout.write(JSON.stringify({ allHtml, selectHtml, adminHtml, filteredHtml, fetches }));
"""


def _paint(rows=ROWS, rosters=ROSTERS, doing=DOING):
    if not shutil.which("node"):
        pytest.skip("node not installed")
    out = subprocess.run(
        ["node", "-e", PAINT, str(DATA), str(BOOT), json.dumps(rows), json.dumps(rosters), NOW, json.dumps(doing)],
        capture_output=True, text=True, encoding="utf-8", check=True,
    )
    return json.loads(out.stdout)


def test_paint_rail_desks_no_stations_and_live_status_indicators():
    r = _paint()
    all_html = r["allHtml"]
    # No stations / lan_ip rows in the left rail
    assert 'data-kind="lan"' not in all_html
    assert "192.0.2.10" not in all_html
    # Admin still lists every station
    assert (r["adminHtml"].count("<tr class=")) == 5
    # Top "All desks" row + individual desk rows
    assert 'class="rail-row rail-all"' in all_html
    assert 'data-kind="project" data-ico="project" data-id="Office"' in all_html
    assert 'data-kind="desk"' in all_html
    # Live status indicators and descriptive tooltips
    assert 'data-status="working"' in all_html and "working (mill connect" in all_html
    assert 'data-status="waiting"' in all_html and "waiting (mill connect)" in all_html
    assert 'data-status="idle"' in all_html and "connected (mill connect)" in all_html
    assert 'data-status="wake"' in all_html and "webhook armed" in all_html
    assert 'data-status="disconnected"' in all_html and "offline" in all_html
    # Roster dropdown populates and filters desks
    assert '<option value="">All rosters' in r["selectHtml"]
    assert '<option value="the-mill">the-mill (3)</option>' in r["selectHtml"]
    assert 'data-id="the-mill"' in r["filteredHtml"]
    assert 'data-id="builder"' in r["filteredHtml"]
    assert 'data-id="auditor"' not in r["filteredHtml"]
    assert r["fetches"] == 0


def test_paint_rail_escapes_xss_in_desk_and_roster_names():
    evil_desk = '<img src=x onerror="alert(1)">'
    evil_roster = '"><script>alert(2)</script>'
    rows = [{"name": evil_desk, "connected": True, "lan_ip": "192.0.2.99", "last_connected": NOW, "n": 0, "doings": []}]
    rosters = [{"name": evil_roster, "desks": 1, "members": [evil_desk]}]
    r = _paint(rows=rows, rosters=rosters, doing={})
    assert "<img " not in r["allHtml"]
    assert "<script>" not in r["selectHtml"]
    assert "&lt;img src=x onerror=&quot;alert(1)&quot;&gt;" in r["allHtml"]
    assert "&quot;&gt;&lt;script&gt;alert(2)&lt;/script&gt;" in r["selectHtml"]


def test_rd_app_supports_desk_scope():
    src = RD_APP.read_text(encoding="utf-8")
    assert 'p.kind === "desk"' in src
    assert "sc.only = [p.id]" in src
