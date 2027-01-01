"""Structured desk-to-desk handoff contract: render, parse, and validate.

Standardizes handoff letters (builder -> validator -> release -> gardener)
around a compact pointer-first schema:
  Handoff: <from-role> -> <to-role>  (optional)
  Outcome: <1-line status + pointer> (required)
  Claims:                            (required; each bullet needs path:line evidence)
  Constraints:                       (optional)
  Rationale:                         (optional)
  Next:                              (optional)
"""
from __future__ import annotations

import re
from typing import Any

from agent_coord.protocol.mail import MAIL_BODY_MAX

# Matches file:line or file:start-end evidence tokens such as path/to/mod.py:12 or foo.sql:10-45.
EVIDENCE_RE = re.compile(r"[A-Za-z0-9_./-]+\.[A-Za-z0-9_+-]+:\d+(?:-\d+)?")
SECTION_RE = re.compile(r"^(Handoff|Outcome|Claims|Constraints|Rationale|Next)\s*:\s*(.*)$", re.IGNORECASE)


def handoff_template(from_role: str = "builder", to_role: str = "validator") -> str:
    """Return a compact structured handoff template ready to fill in."""
    src = str(from_role or "builder").strip()
    dst = str(to_role or "validator").strip()
    return (
        f"Handoff: {src} -> {dst}\n"
        "Outcome: <status + commit sha / PR url / version>\n"
        "Claims:\n"
        "- <verifiable change> (path/to/file.py:1-20)\n"
        "Constraints:\n"
        "- <scope lock or invariant; or none>\n"
        "Rationale:\n"
        "- <key decision rationale; or none>\n"
        "Next: <concrete action for receiving desk>\n"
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
    """Render a compact structured handoff letter body."""
    lines: list[str] = []
    if from_role.strip() or to_role.strip():
        src = from_role.strip() or "sender"
        dst = to_role.strip() or "receiver"
        lines.append(f"Handoff: {src} -> {dst}")
    lines.append(f"Outcome: {str(outcome or '').strip()}")
    lines.append("Claims:")
    for item in claims:
        text = str(item or "").strip()
        if text:
            lines.append(text if text.startswith("- ") else f"- {text}")
    cons = [str(c).strip() for c in (constraints or []) if str(c).strip()]
    lines.append("Constraints:")
    if cons:
        for c in cons:
            lines.append(c if c.startswith("- ") else f"- {c}")
    else:
        lines.append("- none")
    rats = [str(r).strip() for r in (rationale or []) if str(r).strip()]
    lines.append("Rationale:")
    if rats:
        for r in rats:
            lines.append(r if r.startswith("- ") else f"- {r}")
    else:
        lines.append("- none")
    if str(next_step or "").strip():
        lines.append(f"Next: {str(next_step).strip()}")
    return "\n".join(lines) + "\n"


def parse_handoff(body: str) -> dict[str, Any]:
    """Parse structured handoff sections from a letter body."""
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
    """Validate a handoff letter body. Returns a list of errors (empty = valid)."""
    text = str(body or "").strip()
    errors: list[str] = []
    if not text:
        return ["handoff body is empty"]
    if len(text) > MAIL_BODY_MAX:
        errors.append(f"handoff body is {len(text)} chars (hard cap {MAIL_BODY_MAX})")
    parsed = parse_handoff(text)
    if not parsed["outcome"]:
        errors.append("missing required 'Outcome:' line (1-line status + commit/PR pointer)")
    claims: list[str] = parsed["claims"]
    if not claims:
        errors.append("missing required 'Claims:' section with at least one bulleted claim")
    else:
        for idx, claim in enumerate(claims, 1):
            if not EVIDENCE_RE.search(claim):
                errors.append(f"claim #{idx} missing path:line evidence (e.g. file.py:10-20): {claim[:80]}")
    return errors
