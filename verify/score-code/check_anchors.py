#!/usr/bin/env python3
"""Run the shared anchor check (verify/check_anchors.py) on this folder's anchors.json.

The five *-code folders that share one checker keep this small entry point, so
`python3 verify/<name>-code/check_anchors.py` and run.sh work as before.
"""
from pathlib import Path

_ENTRY = Path(__file__).resolve()
_SHARED = _ENTRY.parents[1] / "check_anchors.py"
_globals = {"__file__": str(_ENTRY), "__name__": "__main__"}
exec(compile(_SHARED.read_text(encoding="utf-8"), str(_SHARED), "exec"), _globals)
