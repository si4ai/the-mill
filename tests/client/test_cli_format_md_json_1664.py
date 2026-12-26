# -*- coding: utf-8 -*-
"""Regression tests for card 1664: global --format md|json (--md / --json)."""
from __future__ import annotations

import json
import subprocess
import pytest

from agent_coord.__main__ import _build_parser, _print, main
from agent_coord.cli.format_md import (
    SCRIPT_JSON_COMMANDS,
    explicit_json_requested,
    render_markdown,
    resolve_output_format,
)
from agent_coord.cli.print_json import set_print_format
from agent_coord.client import wake_check
from agent_coord.client.http import dispatch as http_dispatch


class TestFormatFlags:
    def test_global_and_subcommand_positions(self):
        p = _build_parser()
        for argv, expected in (
            (["inbox"], "json"),
            (["--format", "md", "inbox"], "md"),
            (["inbox", "--format", "md"], "md"),
            (["--md", "inbox"], "md"),
            (["inbox", "--md"], "md"),
            (["--format", "json", "inbox"], "json"),
            (["inbox", "--format", "json"], "json"),
            (["--json", "inbox"], "json"),
            (["inbox", "--json"], "json"),
            (["--md", "create", "todo", "Office", "fix-x"], "md"),
            (["create", "todo", "Office", "fix-x", "--md"], "md"),
            (["--json", "trail", "1"], "json"),
            (["trail", "1", "--json"], "json"),
            (["--format", "json", "member", "--all"], "json"),
            (["member", "--all", "--json"], "json"),
        ):
            args = p.parse_args(argv)
            assert resolve_output_format(args) == expected, f"failed for {argv}"

    def test_explicit_json_on_existing_json_subcommands(self):
        p = _build_parser()
        for argv in (
            ["--json", "trail", "1"],
            ["trail", "1", "--json"],
            ["--format", "json", "member", "--all"],
            ["member", "--all", "--json"],
            ["--json", "uninstall"],
            ["uninstall", "--json"],
        ):
            args = p.parse_args(argv)
            assert explicit_json_requested(args) is True, f"failed for {argv}"

    def test_conflicting_flags_exit_2(self, capsys):
        for argv in (
            ["--md", "--json", "inbox"],
            ["inbox", "--md", "--json"],
            ["--format", "md", "inbox", "--json"],
            ["--format", "json", "inbox", "--md"],
        ):
            with pytest.raises(SystemExit) as exc:
                main(argv)
            assert exc.value.code == 2
            assert "conflicting output format" in capsys.readouterr().err

    def test_invalid_format_value_exits_2(self, capsys):
        with pytest.raises(SystemExit) as exc:
            main(["--format", "yaml", "inbox"])
        assert exc.value.code == 2
        err = capsys.readouterr().err
        assert "invalid choice" in err

    def test_script_json_commands_constant(self):
        assert SCRIPT_JSON_COMMANDS == frozenset(
            {
                "connect",
                "connect-wait",
                "pair",
                "route",
                "status",
                "score-add",
                "score-tick",
                "wall",
            }
        )


class TestRenderMarkdown:
    def test_inbox_compact_and_shorter_than_json(self):
        payload = {
            "ok": True,
            "result": [
                {
                    "id": 101,
                    "from": "validator",
                    "created": "2026-12-26T18:00:00Z",
                    "body": "PR #802 passed checks and is ready.",
                    "room": "release-096",
                    "body_trunc": False,
                },
                {
                    "id": 102,
                    "from": "release",
                    "created": "2026-12-26T18:05:00Z",
                    "body": "Waiting on card 1664.",
                    "receipt": 1,
                    "body_trunc": True,
                },
            ],
            "rooms": "2 rooms (1 unread)",
            "page": {"n": 1, "of": 2, "letters": 60, "next": 2},
            "sync": [],
            "mill": "0.9.6",
        }
        md = render_markdown("inbox", payload)
        assert "# inbox (2)" in md
        assert "**#101** validator" in md
        assert "room:release-096" in md
        assert "**#102** release" in md
        assert "receipt" in md
        assert "trunc" in md
        assert "rooms: 2 rooms (1 unread)" in md
        assert "page 1/2" in md
        assert "--page 2" in md
        assert len(md.encode("utf-8")) < len(json.dumps(payload).encode("utf-8"))

    def test_mail_thread_and_rooms(self):
        thread_env = {
            "ok": True,
            "result": {
                "root_id": 50,
                "room": "agent-ux",
                "chain": [
                    {"id": 50, "from": "builder", "created": "2026-12-26T12:00:00Z", "body": "Opening note."},
                    {"id": 51, "from": "gardener", "created": "2026-12-26T12:05:00Z", "parent_id": 50, "body": "Looks good."},
                ],
                "marked": [50, 51],
            },
        }
        md = render_markdown("mail-thread", thread_env)
        assert "# room: agent-ux (#50)" in md
        assert "### #50 builder" in md
        assert "### #51 gardener" in md
        assert "marked: #50, #51" in md

        rooms_env = {
            "ok": True,
            "result": {
                "rooms": [
                    {"room": "agent-ux", "root_id": 50, "size": 12, "breadth": 4, "depth": 3, "first_line": "Friction log"},
                ]
            },
        }
        rmd = render_markdown("rooms", rooms_env)
        assert "# rooms (1)" in rmd
        assert "**agent-ux** (#50)" in rmd
        assert "Friction log" in rmd

    def test_todo_single_and_board(self):
        single = {
            "ok": True,
            "result": [
                {
                    "id": 1664,
                    "roster_id": "Office",
                    "need_id": "mill-cli-format-md-json",
                    "status": "claimed",
                    "volunteer": "builder",
                    "asker": "builder",
                    "labels": ["priorities-token-efficiency"],
                    "done_when": "Phase 1 passes tests",
                    "detail": "Add --format md|json.",
                }
            ],
        }
        smd = render_markdown("todo", single)
        assert "# card #1664: `Office/mill-cli-format-md-json` [claimed]" in smd
        assert "volunteer: builder" in smd
        assert "done_when: Phase 1 passes tests" in smd
        assert "Add --format md|json." in smd

        board = {
            "ok": True,
            "result": [
                {"id": 1658, "roster_id": "the-mill", "need_id": "wake-coalescing", "status": "claimed", "volunteer": "builder"},
                {"id": 1660, "roster_id": "the-mill", "need_id": "letter-budget", "status": "claimed", "volunteer": "builder"},
            ],
            "page": {"n": 1, "of": 1, "cards": 2},
        }
        bmd = render_markdown("todo", board)
        assert "# todo (2)" in bmd
        assert "**#1658** `the-mill/wake-coalescing`" in bmd
        assert len(bmd.encode("utf-8")) < len(json.dumps(board).encode("utf-8"))

    def test_hold_drop_score_connected_glance_and_actions(self):
        h_ok = render_markdown("hold", {"ok": True, "result": {"resource": "deploy", "held": True, "release_key": "k-123"}})
        assert "held **deploy**" in h_ok and "k-123" in h_ok

        h_ref = render_markdown("hold", {"ok": False, "result": {"resource": "deploy", "held": False, "holder": "release", "reason": "held by release"}})
        assert "**refused** hold **deploy**" in h_ref and "release" in h_ref

        d_ok = render_markdown("drop", {"ok": True, "result": {"resource": "deploy", "released": True}})
        assert "dropped **deploy**" in d_ok

        s_md = render_markdown("score", {"ok": True, "result": [{"roster": "Office", "name": "cards", "latest": 4.2, "trend": "improving"}]})
        assert "**Office/cards**" in s_md and "latest=4.2" in s_md

        c_md = render_markdown("connected", {"ok": True, "result": {"desks": ["builder"], "doings": [{"id": 9, "desk": "builder", "status": "running", "cmd": "pytest"}]}})
        assert "# connected" in c_md and "**#9**" in c_md

        g_md = render_markdown("glance", {"ok": True, "result": {"office": "Office", "online": 3}})
        assert "# glance" in g_md and "**online**: 3" in g_md

        send_md = render_markdown("send", {"ok": True, "result": {"id": 900, "to": ["validator"]}})
        assert "send **#900**" in send_md

        claim_md = render_markdown(
            "claim",
            {
                "ok": True,
                "result": {"id": 1664, "roster_id": "Office", "need_id": "mill-cli-format-md-json", "status": "claimed", "volunteer": "builder"},
                "rco_hint": "no overlap",
                "label_warnings": ["unknown label: foo"],
            },
        )
        assert "**claim** #1664" in claim_md
        assert "rco_hint: no overlap" in claim_md
        assert "warnings: unknown label: foo" in claim_md


class TestDispatchAndPrintIntegration:
    def test_dispatch_defaults_to_json_and_switches_to_md(self, monkeypatch, capsys):
        sample_row = {
            "ok": True,
            "result": [{"id": 7, "sender": {"deskId": "auditor"}, "created": "2026-12-26T10:00:00Z", "body": "hello"}],
            "sync": [],
            "mill": "0.9.6",
        }
        monkeypatch.setattr("agent_coord.client.http._todo_call", lambda args, body: dict(sample_row))
        monkeypatch.setattr("agent_coord.client.outbound.body_from_args", lambda args: {"command": "inbox", "owner": ""})
        monkeypatch.setattr("agent_coord.client.http.inbox_rooms_file", lambda desk: None)

        p = _build_parser()
        # Default (Phase 1): JSON
        args_json = p.parse_args(["inbox"])
        assert http_dispatch.mill_http_from_args(args_json) == 0
        out_json = capsys.readouterr().out.strip()
        parsed = json.loads(out_json)
        assert parsed["ok"] is True

        # Explicit --md: compact Markdown
        args_md = p.parse_args(["inbox", "--md"])
        assert http_dispatch.mill_http_from_args(args_md) == 0
        out_md = capsys.readouterr().out.strip()
        assert out_md.startswith("# inbox (1)")
        assert "**#7** auditor" in out_md

    def test_print_helper_respects_set_print_format(self, capsys):
        set_print_format("md", "glance")
        try:
            n = _print({"ok": True, "result": {"office": "Office", "online": 2}})
            out = capsys.readouterr().out.strip()
            assert n > 0
            assert out.startswith("# glance")
            assert "**online**: 2" in out
        finally:
            set_print_format("json", "")

        _print({"ok": True})
        out2 = capsys.readouterr().out.strip()
        assert json.loads(out2) == {"ok": True}

    def test_wake_check_run_mill_passes_explicit_json(self, monkeypatch):
        seen: list[list[str]] = []

        def fake_run(argv, **kwargs):
            seen.append(list(argv))
            return subprocess.CompletedProcess(argv, 0, '{"ok": true}', "")

        monkeypatch.setattr(wake_check.subprocess, "run", fake_run)
        rc, out, err = wake_check.run_mill(["inbox", "--full"])
        assert rc == 0
        assert seen == [["mill", "--json", "inbox", "--full"]]
