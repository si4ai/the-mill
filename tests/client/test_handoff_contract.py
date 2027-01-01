"""Tests for the structured desk-to-desk handoff contract and CLI support."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from agent_coord.__main__ import _build_parser
from agent_coord.client import handoff
from agent_coord.cli import dispatch_wall_score


def test_render_and_validate_valid_handoff() -> None:
    body = handoff.render_handoff(
        from_role="builder",
        to_role="validator",
        outcome="PR #101 ready for pass (abc1234)",
        claims=[
            "added stale sweep (agent_coord/server/records/stale_sweep.py:1-120)",
            "added cli tests (tests/server/test_stale_sweep.py:1-90)",
        ],
        constraints=["no schema or index changes"],
        rationale=["reused existing cmd_unclaim (T7) and mill_hold_release_other (H5)"],
        next_step="run validator pass on PR #101",
    )
    assert "handoff: builder -> validator" in body
    assert "outcome: PR #101 ready for pass (abc1234)" in body
    assert handoff.validate_handoff(body) == []
    parsed = handoff.parse_handoff(body)
    assert parsed["outcome"] == "PR #101 ready for pass (abc1234)"
    assert len(parsed["claims"]) == 2
    assert parsed["constraints"] == ["no schema or index changes"]
    assert parsed["next"] == "run validator pass on PR #101"


def test_validate_handoff_catches_missing_outcome_and_missing_evidence() -> None:
    errs_empty = handoff.validate_handoff("")
    assert errs_empty == ["handoff body is empty"]

    bad = "claims:\n- updated sweep logic without any file line reference\n"
    errs = handoff.validate_handoff(bad)
    assert any("outcome:" in e for e in errs)
    assert any("path:line" in e for e in errs)


def test_handoff_template_is_valid_schema() -> None:
    tpl = handoff.handoff_template("validator", "release")
    assert "handoff: validator -> release" in tpl
    assert handoff.validate_handoff(tpl) == []


def test_cli_handoff_template_render_and_check(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    parser = _build_parser()

    args_tpl = parser.parse_args(["handoff", "--template", "--from-role", "builder", "--to-role", "validator"])
    assert dispatch_wall_score.run_wall_score(args_tpl, parser) == 0
    out_tpl = capsys.readouterr().out
    assert "handoff: builder -> validator" in out_tpl

    args_render = parser.parse_args(
        [
            "handoff",
            "--from-role",
            "builder",
            "--to-role",
            "validator",
            "--outcome",
            "RC ready (deadbeef)",
            "--claim",
            "fixed query plan (agent_coord/server/records/doing_errors.py:45-65)",
        ]
    )
    assert dispatch_wall_score.run_wall_score(args_render, parser) == 0
    rendered = capsys.readouterr().out
    assert "outcome: RC ready (deadbeef)" in rendered

    draft = tmp_path / "draft.md"
    draft.write_text(rendered, encoding="utf-8")
    printed: list[dict] = []
    args_check = parser.parse_args(["handoff", "--check", str(draft)])
    with patch.object(dispatch_wall_score, "_cli") as mock_cli:
        mock_cli.return_value._print.side_effect = printed.append
        rc = dispatch_wall_score.run_wall_score(args_check, parser)
    assert rc == 0
    assert printed == [{"ok": True, "errors": []}]

    bad_draft = tmp_path / "bad.md"
    bad_draft.write_text("outcome: done\nclaims:\n- no line number here\n", encoding="utf-8")
    printed.clear()
    args_bad = parser.parse_args(["handoff", "--check", str(bad_draft)])
    with patch.object(dispatch_wall_score, "_cli") as mock_cli:
        mock_cli.return_value._print.side_effect = printed.append
        rc_bad = dispatch_wall_score.run_wall_score(args_bad, parser)
    assert rc_bad == 1
    assert printed[0]["ok"] is False
    assert printed[0]["errors"]


def test_send_and_reply_parser_accept_handoff_flag() -> None:
    parser = _build_parser()
    a_send = parser.parse_args(["send", "desk", "validator", "--body-file", "msg.md", "--handoff"])
    assert a_send.handoff is True
    a_reply = parser.parse_args(["reply", "42", "--body-file", "msg.md", "--handoff"])
    assert a_reply.handoff is True
