"""Card 950: desk-start.ps1 waits for grok in window mode so shared console does not hang."""
from __future__ import annotations

from pathlib import Path

PS1 = Path(__file__).resolve().parents[2] / "tools" / "desk" / "desk-start.ps1"


def test_desk_start_ps1_waits_for_exit_in_window_mode() -> None:
    src = PS1.read_text(encoding="utf-8")
    assert "$proc.WaitForExit()" in src
    assert "$launchMode -eq 'window'" in src
