"""structured desk-to-desk handoff contract: format, parse, and validate.

Keeps handoff letters (builder -> validator -> release -> gardener)
in a compact pointer-first schema:
  handoff: <from-role> -> <to-role>  (optional)
  outcome: <1-line status + pointer> (required)
  claims:                            (required; each bullet needs file, mill ID, or mill command evidence)
  constraints:                       (optional)
  rationale:                         (optional)
  next:                              (optional)
"""
from __future__ import annotations

import re
from typing import Any

from agent_coord.protocol.mail import MAIL_BODY_MAX

# Matches file:line or file:start-end evidence tokens such as path/to/mod.py:12 or foo.sql:10-45.
EVIDENCE_RE = re.compile(r"[A-Za-z0-9_./-]+\.[A-Za-z0-9_+-]+:\d+(?:-\d+)?")
# Mill identifiers (todo:42, mail 42, hold #42) or a mill command (mill todo --all).
MILL_EVIDENCE_RE = re.compile(
    r"(?<![\w:/-])(?:(?:todo|mail|hold|card|letter|doing|score|wake)(?::|\s+(?:id\s+)?#?)[1-9]\d*"
    r"|mill\s+[a-z][a-z0-9-]*)(?![\w-])",
    re.IGNORECASE,
)
SECTION_RE = re.compile(r"^(handoff|outcome|claims|constraints|rationale|next)\s*:\s*(.*)$", re.IGNORECASE)


def handoff_template(from_role: str = "builder", to_role: str = "validator") -> str:
    """Return a compact structured handoff template ready to fill in."""
    src = str(from_role or "builder").strip()
    dst = str(to_role or "validator").strip()
    return (
        f"handoff: {src} -> {dst}\n"
        "outcome: <status + commit sha / PR url / version>\n"
        "claims:\n"
        "- <verifiable change> (path/to/file.py:1-20)\n"
        "constraints:\n"
        "- <scope lock or invariant; or none>\n"
        "rationale:\n"
        "- <key decision rationale; or none>\n"
        "next: <concrete action for receiving desk>\n"
    )


def render_handoff(
    *,
    outcome: str,
    claims: list[str],
    constraints: list[str] | None = None,
    rationale: list[str] | None = None,
    next_step: str = "",
    from_role: str = "",
    to_role: str = "",
) -> str:
    """format a compact structured handoff letter body."""
    lines: list[str] = []
    if from_role.strip() or to_role.strip():
        src = from_role.strip() or "sender"
        dst = to_role.strip() or "receiver"
        lines.append(f"handoff: {src} -> {dst}")
    lines.append(f"outcome: {str(outcome or '').strip()}")
    lines.append("claims:")
    for item in claims:
        text = str(item or "").strip()
        if text:
            lines.append(text if text.startswith("- ") else f"- {text}")
    cons = [str(c).strip() for c in (constraints or []) if str(c).strip()]
    lines.append("constraints:")
    if cons:
        for c in cons:
            lines.append(c if c.startswith("- ") else f"- {c}")
    else:
        lines.append("- none")
    rats = [str(r).strip() for r in (rationale or []) if str(r).strip()]
    lines.append("rationale:")
    if rats:
        for r in rats:
            lines.append(r if r.startswith("- ") else f"- {r}")
    else:
        lines.append("- none")
    if str(next_step or "").strip():
        lines.append(f"next: {str(next_step).strip()}")
    return "\n".join(lines) + "\n"


def parse_handoff(body: str) -> dict[str, Any]:
    """parse structured handoff sections from a letter body."""
    sections: dict[str, Any] = {
        "handoff": "",
        "outcome": "",
        "claims": [],
        "constraints": [],
        "rationale": [],
        "next": "",
    }
    current: str | None = None
    for raw in str(body or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        m = SECTION_RE.match(line)
        if m:
            key = m.group(1).lower()
            rest = m.group(2).strip()
            current = key
            if key in ("handoff", "outcome", "next"):
                sections[key] = rest
            elif rest:
                sections[key].append(rest.lstrip("- ").strip())
            continue
        if current in ("claims", "constraints", "rationale"):
            if line.startswith(("-", "*")):
                item = line[1:].strip()
                if item:
                    sections[current].append(item)
            elif sections[current]:
                sections[current][-1] = f"{sections[current][-1]} {line}"
            else:
                sections[current].append(line)
        elif current in ("outcome", "next") and not sections[current]:
            sections[current] = line
    return sections


def validate_handoff(body: str) -> list[str]:
    """validate a handoff letter body. Returns a list of errors (empty = valid)."""
    text = str(body or "").strip()
    errors: list[str] = []
    if not text:
        return ["handoff body is empty"]
    if len(text) > MAIL_BODY_MAX:
        errors.append(f"handoff body is {len(text)} chars (hard cap {MAIL_BODY_MAX})")
    parsed = parse_handoff(text)
    if not parsed["outcome"]:
        errors.append("missing required 'outcome:' line (1-line status + commit/PR pointer)")
    claims: list[str] = parsed["claims"]
    if not claims:
        errors.append("missing required 'claims:' section with at least one bulleted claim")
    else:
        for idx, claim in enumerate(claims, 1):
            if not (EVIDENCE_RE.search(claim) or MILL_EVIDENCE_RE.search(claim)):
                errors.append(f"claim #{idx} missing path:line, mill ID, or mill command evidence (e.g. file.py:10-20, todo:42, mill todo --all): {claim[:80]}")
    return errors
