"""card 1660: pointer-first mail budget hints, oversize guidance, and cli help."""
from __future__ import annotations

import io

import pytest

from agent_coord.__main__ import _build_parser as build_parser
from agent_coord.client import http as client_http
from agent_coord.client.mail_budget import (
    DEFAULT_WARN_CHARS,
    ENV_WARN_CHARS,
    assess_mail_body,
    emit_budget_hint,
    looks_like_log_or_diff,
    oversize_error_message,
    warn_chars,
)
from agent_coord.client.outbound import resolve_body_file, resolve_send_body
from agent_coord.helpers.errors import CoordError
from agent_coord.protocol.mail import MAIL_BODY_MAX


def test_compact_pointer_first_mail_has_no_warning(monkeypatch) -> None:
    monkeypatch.delenv(ENV_WARN_CHARS, raising=False)
    body = "merged pr #791 at deadbeef; logs at /workspace/runs/out.log; ready for release."
    assert assess_mail_body(body) is None


def test_large_mail_triggers_soft_pointer_first_hint(monkeypatch) -> None:
    monkeypatch.delenv(ENV_WARN_CHARS, raising=False)
    body = "status update " * 140
    assert len(body) > DEFAULT_WARN_CHARS
    notice = assess_mail_body(body)
    assert notice is not None
    assert notice.reason == "size"
    assert "pointer-first" in notice.hint
    assert "--allow-long" in notice.hint

    buf = io.StringIO()
    assert emit_budget_hint(notice, stream=buf) is True
    assert buf.getvalue().startswith("hint:")


def test_log_and_diff_payloads_trigger_hint_even_under_size_threshold(monkeypatch) -> None:
    monkeypatch.delenv(ENV_WARN_CHARS, raising=False)
    diff_body = "\n".join([
        "diff --git a/foo.py b/foo.py",
        "--- a/foo.py",
        "+++ b/foo.py",
        "@@ -1,5 +1,5 @@",
        "-old1",
        "+new1",
        "-old2",
        "+new2",
        "-old3",
        "+new3",
        "-old4",
        "+new4",
        "-old5",
        "+new5",
    ])
    assert len(diff_body) < DEFAULT_WARN_CHARS
    assert looks_like_log_or_diff(diff_body) == "diff"
    notice = assess_mail_body(diff_body)
    assert notice is not None
    assert notice.reason == "log_or_diff"
    assert "diff" in notice.hint

    tb_body = "\n".join([
        "Traceback (most recent call last):",
        *[f'  File "mod_{i}.py", line {i}, in fn' for i in range(1, 13)],
        "ValueError: boom",
    ])
    assert looks_like_log_or_diff(tb_body) == "traceback"
    assert assess_mail_body(tb_body) is not None


def test_env_var_tunes_or_disables_soft_hint() -> None:
    assert warn_chars({}) == DEFAULT_WARN_CHARS
    assert warn_chars({ENV_WARN_CHARS: "0"}) == 0
    assert warn_chars({ENV_WARN_CHARS: "250"}) == 250
    assert warn_chars({ENV_WARN_CHARS: "bad"}) == DEFAULT_WARN_CHARS

    text = "x" * 300
    assert assess_mail_body(text, env={ENV_WARN_CHARS: "0"}) is None
    notice = assess_mail_body(text, env={ENV_WARN_CHARS: "250"})
    assert notice is not None
    assert notice.threshold == 250


def test_oversized_body_raises_pointer_first_error(tmp_path) -> None:
    too_big = "a" * (MAIL_BODY_MAX + 17)
    with pytest.raises(CoordError) as exc_inline:
        resolve_send_body(too_big)
    msg = str(exc_inline.value)
    assert f"body must be 1..{MAIL_BODY_MAX} chars" in msg
    assert f"got {len(too_big)}" in msg
    assert "pointer-first" in msg

    p = tmp_path / "big.txt"
    p.write_text(too_big, encoding="utf-8")
    with pytest.raises(CoordError) as exc_file:
        resolve_body_file(str(p))
    assert "pointer-first" in str(exc_file.value)
    assert oversize_error_message(5000).startswith("body must be 1..4096 chars")


def test_dispatch_emits_hint_and_respects_allow_long(tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.setenv(ENV_WARN_CHARS, "100")
    body_file = tmp_path / "note.txt"
    body_file.write_text("z" * 180, encoding="utf-8")

    monkeypatch.setattr(
        "agent_coord.client.tokens.resolve_desk_owner",
        lambda _x: "builder",
    )
    monkeypatch.setattr(
        client_http,
        "_todo_call",
        lambda _args, _body: {"ok": True, "result": {"id": 999}},
    )

    parser = build_parser()
    args = parser.parse_args(["send", "desk", "release", "--body-file", str(body_file)])
    assert client_http.mill_http_from_args(args) == 0
    captured = capsys.readouterr()
    assert "hint: mail body is 180 chars" in captured.err

    args_ok = parser.parse_args(
        ["send", "desk", "release", "--body-file", str(body_file), "--allow-long"]
    )
    assert client_http.mill_http_from_args(args_ok) == 0
    captured2 = capsys.readouterr()
    assert "hint: mail body" not in captured2.err


def test_send_and_reply_help_describe_pointer_first_habit() -> None:
    parser = build_parser()
    sub = next(a for a in parser._actions if getattr(a, "choices", None) and "send" in a.choices)
    send_help = sub.choices["send"].format_help()
    reply_help = sub.choices["reply"].format_help()
    for text in (send_help, reply_help):
        assert "pointer-first" in text
        assert "--allow-long" in text
        assert "4096" in text
