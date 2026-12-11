"""ci/gate.toml bound to the shared si4ai/.github tools/gate_plan.py (card 1485).

plan(flags, env) and judge(needs, planned) as ci.yml's select and ci_gate run
them, with the shared planner at SHARED_PIN (tests/shared_github.py).
"""
from __future__ import annotations

import importlib.util
import sys
import tomllib

from tests.shared_github import ROOT, shared_tools

_TOOLS = shared_tools()
sys.path.insert(0, str(_TOOLS))
_spec = importlib.util.spec_from_file_location("shared_gate_plan", _TOOLS / "gate_plan.py")
_shared = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_shared)

CFG = tomllib.loads((ROOT / "ci" / "gate.toml").read_text(encoding="utf-8"))
ALWAYS = tuple(CFG["always"])


def plan(flags: dict, env: dict) -> list[str]:
    return _shared.plan(flags, env, CFG)


judge = _shared.judge
