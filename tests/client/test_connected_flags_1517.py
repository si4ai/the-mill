# -*- coding: utf-8 -*-
"""Card 1517: mill connected has two desk flags; the help and the refusal say which is which."""
from __future__ import annotations

import pytest

from agent_coord.__main__ import _build_parser
from agent_coord.client import session_errors


def _connected_help() -> str:
    parser = _build_parser()
    for act in parser._actions:
        choices = getattr(act, "choices", None)
        if isinstance(choices, dict) and "connected" in choices:
            return choices["connected"].format_help()
    raise AssertionError("no connected parser")


def test_help_says_who_filters_and_desk_is_the_seat() -> None:
    text = " ".join(_connected_help().split())
    assert "--who DESK" in text
    assert "list only DESK's runs" in text
    assert "does not pick who you act as" in text
    assert "seat this command borrows when this shell has no mill connect" in text
    assert "to list another desk's runs use --who DESK" in text


def test_the_refusal_for_connected_names_both_flags(monkeypatch) -> None:
    monkeypatch.setattr(session_errors, "_typed", ["connected", "--who", "x", "--desk", "y"])
    text = session_errors.desk_flag_unnecessary("builder")
    assert text.startswith("--desk is not necessary; builder is already connected")
    assert "--desk is the desk you act as" in text
    assert "--who DESK" in text


@pytest.mark.parametrize("typed", [["inbox", "--desk", "y"], []])
def test_the_refusal_for_other_commands_is_unchanged(monkeypatch, typed) -> None:
    monkeypatch.setattr(session_errors, "_typed", typed)
    assert session_errors.desk_flag_unnecessary("builder") == "--desk is not necessary; builder is already connected"
