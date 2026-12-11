"""Card 1552: `tw 1497 cmd` (a card number where the command goes) gets a usage error naming the right form."""
from __future__ import annotations

import pytest

from agent_coord.client.tw import cli


@pytest.mark.parametrize("args", [["1497", "git", "status"], ["1497"]])
def test_a_bare_card_number_is_a_usage_error(monkeypatch, capsys, args):
    monkeypatch.setattr(cli.shutil, "which", lambda name: None)
    monkeypatch.setattr(cli, "run_argv", lambda *a, **k: pytest.fail("ran the command"))
    assert cli.main(args) == 2
    err = capsys.readouterr().err
    assert "tw: 1497 looks like a card number" in err and "tw --card 1497 -- " in err
    assert "not found on PATH" not in err


def test_a_program_whose_name_is_digits_still_runs(monkeypatch):
    monkeypatch.setattr(cli.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(cli, "_sitting", lambda: "")
    monkeypatch.setattr("agent_coord.client.tokens.resolve_desk_owner", lambda *_a, **_k: "")
    monkeypatch.setattr("agent_coord.client.tw.run_ipc.lookup_parent", lambda: None)
    monkeypatch.setattr("agent_coord.client.ws.wait_for_sitting_desk", lambda: "")
    monkeypatch.setattr(cli, "_recipe", lambda: None)
    # No connect: it gets as far as the connect recipe (exit 1), not the usage error (exit 2).
    assert cli.main(["1497", "x"]) == 1
