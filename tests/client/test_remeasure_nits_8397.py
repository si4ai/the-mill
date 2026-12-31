"""remeasure letter 8397 nits: refusal text, md hold since stamps, packaged mail budget doc, coalesce help."""
from __future__ import annotations

import json
import tomllib
from pathlib import Path

from agent_coord.client.fail_out import emit_failure
from agent_coord.cli.format_md import render_markdown
from agent_coord.helpers.errors import CoordError

ROOT = Path(__file__).resolve().parents[2]


def test_refusal_without_text_still_carries_a_reason(capsys):
    assert emit_failure(text="", envelope={"ok": False, "id": "e1", "error": ""}) == 1
    obj = json.loads(capsys.readouterr().out)
    assert obj["code"] == "refused"
    assert obj["refusal"].strip()


def test_refusal_with_withheld_text_still_carries_a_reason(capsys):
    hidden = "cannot reach " + "192." + "0.2.10"
    assert emit_failure(CoordError(hidden)) == 1
    obj = json.loads(capsys.readouterr().out)
    assert obj["refusal"].strip()
    assert "192." not in obj["refusal"]


def test_md_hold_since_keeps_seconds_and_zone():
    env = {"ok": True, "result": [{"resource": "docs", "holder": "desk-a", "since": "2026-10-31 06:51:59.623121+00:00"}]}
    md = render_markdown("hold", env)
    assert "2026-10-31 06:51:59.623121+00:00" in md


def test_mail_budget_doc_is_packaged():
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    files = data["tool"]["setuptools"]["data-files"]["share/the-mill/docs/protocol"]
    assert "docs/protocol/mail-budget.md" in files


def test_wake_coalesce_setting_is_documented():
    env_doc = (ROOT / "docs" / "requirements" / "env-variables.md").read_text(encoding="utf-8")
    assert "MILL_WAKE_COALESCE_SEC" in env_doc and "default `0`" in env_doc
    parser = (ROOT / "agent_coord" / "cli" / "parser_hold_mail.py").read_text(encoding="utf-8")
    assert "MILL_WAKE_COALESCE_SEC" in parser
