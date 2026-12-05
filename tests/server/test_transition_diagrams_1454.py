"""Card 1454: the state diagrams in docs/protocol draw exactly the allowed transition edges.

A Mermaid `stateDiagram-v2` block is checked when it carries a line `%% transitions: TYPE`. Its arrows
are `FROM --> TO: words [reason, reason]`, with state names spelled as in transition_enums.State
(`[*]` as a source means `none`; `[*]` as a target is an end marker and is skipped). Every reason in
the brackets is an edge. Blocks of one type are added together. The test fails when an arrow is not in
ALLOWED_TRANSITIONS, when an allowed edge is not drawn, or when an arrow has no reason.
docs/requirements/* is human-owned and is not read here.
"""
from __future__ import annotations

import re
from pathlib import Path

from agent_coord.server.transition_enums import ALLOWED_TRANSITIONS

ROOT = Path(__file__).resolve().parents[2]
DOCS = (
    ROOT / "docs" / "protocol" / "activity-states.md",
    ROOT / "docs" / "protocol" / "states.md",
)
TAG = re.compile(r"^\s*%%\s*transitions:\s*(\w+)\s*$")
ARROW = re.compile(r"^\s*(\[\*\]|\w+)\s*-->\s*(\[\*\]|\w+)\s*(?::\s*(.*?))?\s*$")
REASONS = re.compile(r"\[([a-z_]+(?:,\s*[a-z_]+)*)\]\s*$")


def _blocks(text: str):
    for m in re.finditer(r"```mermaid\n(.*?)\n```", text, flags=re.S):
        yield m.group(1)


def drawn() -> tuple[set[tuple[str, str, str, str]], list[str]]:
    edges: set[tuple[str, str, str, str]] = set()
    problems: list[str] = []
    for path in DOCS:
        for body in _blocks(path.read_text(encoding="utf-8")):
            tag = next((TAG.match(ln) for ln in body.splitlines() if TAG.match(ln)), None)
            if not tag or not body.lstrip().startswith("stateDiagram-v2"):
                continue
            kind = tag.group(1)
            for ln in body.splitlines():
                m = ARROW.match(ln)
                if not m:
                    continue
                src, dst, label = m.group(1), m.group(2), m.group(3) or ""
                if dst == "[*]":
                    continue
                src = "none" if src == "[*]" else src
                r = REASONS.search(label)
                if not r:
                    problems.append(f"{path.name}: arrow has no [reason]: {ln.strip()}")
                    continue
                for reason in re.split(r",\s*", r.group(1)):
                    edges.add((kind, src, dst, reason))
    return edges, problems


def allowed() -> set[tuple[str, str, str, str]]:
    return {(a.value, f.value, t.value, r.value) for a, f, t, r in ALLOWED_TRANSITIONS}


def test_every_diagram_arrow_has_a_reason():
    _, problems = drawn()
    assert not problems, problems


def test_diagram_arrows_are_allowed_edges():
    edges, _ = drawn()
    extra = sorted(edges - allowed())
    assert not extra, "drawn but not in ALLOWED_TRANSITIONS (fix the diagram or the list): " + "; ".join(
        f"{t} {f}->{to} {r}" for t, f, to, r in extra
    )


def test_allowed_edges_are_drawn():
    edges, _ = drawn()
    missing = sorted(allowed() - edges)
    assert not missing, "allowed but not drawn in docs/protocol (add the arrow): " + "; ".join(
        f"{t} {f}->{to} {r}" for t, f, to, r in missing
    )
