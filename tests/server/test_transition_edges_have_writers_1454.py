"""Card 1454: every allowed transition edge has a writer, and the SQL seed matches the enum.

The scan reads source, not a running office. It collects the edges code can write:
  - Python calls with literal `activity_type`, `from_state`, `to_state` and `reason` keywords;
  - `CALL mill_transition_put(...)` and `INSERT INTO transition ...` in `sql/sp_*.sql` with literal text.
A site whose from-state is read from a row (`SELECT ... state ...`, a Python variable) covers every
allowed edge that has its type, to-state and reason. A site whose to-state or reason is a variable
is not guessed at: its edges are listed in DYNAMIC_WRITERS with the text that proves the writer.

An allowed edge that is not found, not in DYNAMIC_WRITERS and not in PENDING_WRITERS fails the test.
The owner's rule (2026-12-04): no free-form reserved list. PENDING_WRITERS is a work list for this card
only and each entry names the PR that empties it.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

from agent_coord.server.transition_enums import (
    ALLOWED_TRANSITIONS,
    ActivityType,
    Reason,
    State,
)

ROOT = Path(__file__).resolve().parents[2]
PKG = ROOT / "agent_coord"
SQL = PKG / "server" / "sql"

# edge -> (file under agent_coord, text in that file that writes it)
DYNAMIC_WRITERS: dict[tuple[str, str, str, str], tuple[str, str]] = {
    ("doing", "idle", "active", "tw_start"): ("server/records/doing.py", "to_state, reason = mapped[kind]"),
    ("doing", "active", "waiting", "tw_wait"): ("server/records/doing.py", "to_state, reason = mapped[kind]"),
    ("doing", "waiting", "active", "tw_resume"): ("server/records/doing.py", "to_state, reason = mapped[kind]"),
    ("doing", "active", "finished", "tw_finished"): ("server/records/doing.py", "to_state, reason = mapped[kind]"),
    ("doing", "waiting", "finished", "tw_finished"): ("server/records/doing.py", "to_state, reason = mapped[kind]"),
    ("doing", "active", "failed", "tw_failed"): ("server/records/doing.py", "to_state, reason = mapped[kind]"),
    ("doing", "waiting", "failed", "tw_failed"): ("server/records/doing.py", "to_state, reason = mapped[kind]"),
    ("doing", "active", "active", "tw_call"): ("server/records/doing.py", "to_state=state, reason=tr.Reason.tw_call"),
    ("doing", "waiting", "waiting", "tw_call"): ("server/records/doing.py", "to_state=state, reason=tr.Reason.tw_call"),
    ("todo", "done", "shipped", "pass_back"): ("server/todo_activity.py", "(State.done, State.shipped),"),
    ("todo", "shipped", "claimed", "pass_back"): ("server/todo_activity.py", "(State.shipped, State.claimed),"),
    ("todo", "shipped", "open", "pass_back"): ("server/todo_activity.py", "(State.shipped, State.open),"),
    ("wake", "lease_live", "done", "wake_done"): ("server/wake_lease.py", '"done": (State.done, Reason.wake_done)'),
    ("wake", "lease_live", "cleared", "clear"): ("server/wake_lease.py", '"cleared": (State.cleared, Reason.clear)'),
    ("wake", "queued", "sent", "wake_sent"): ("server/sql/sp_cmd.sql", "WHEN 'sent' THEN 'wake_sent'"),
    ("wake", "missed", "sent", "wake_sent"): ("server/sql/sp_cmd.sql", "WHEN 'sent' THEN 'wake_sent'"),
}

# Allowed edges whose writer is still being built under card 1454. Each entry goes when its writer lands.
PENDING_WRITERS: dict[tuple[str, str, str, str], str] = {
    ("mail", "handled", "answered", "answered"): "PR C: emit_answered picks the from-state",
    ("mail", "handled", "removed", "remove_recipient"): "PR C: _add_remove mail branch",
    ("mail", "unread", "removed", "remove_recipient"): "PR C: _add_remove mail branch",
    ("mail", "none", "unread", "add_recipient"): "PR C: _add_remove mail branch",
    ("score", "none", "defined", "score_define"): "PR C: mill_score_define",
    ("score", "defined", "live", "score_point"): "PR C: score point on a defined score",
    ("score", "defined", "retired", "score_retire"): "PR C: mill_score_retire",
    ("score", "live", "retired", "score_retire"): "PR C: mill_score_retire",
    ("score", "live", "live", "score_retarget"): "PR C: mill_score_admin_upsert",
    ("score", "retired", "defined", "score_revive"): "PR C: score revive sites",
    ("score", "retired", "live", "score_revive"): "PR C: score revive sites",
    ("todo", "live", "deleted", "delete_probe"): "PR C: mill_todo_delete",
}


def _vals(node: ast.AST | None, cls: str, enum) -> set[str] | None:
    if node is None:
        return None
    if isinstance(node, ast.IfExp):
        a, b = _vals(node.body, cls, enum), _vals(node.orelse, cls, enum)
        return None if a is None or b is None else a | b
    if isinstance(node, ast.Attribute):
        v = node.value
        base = v.id if isinstance(v, ast.Name) else v.attr if isinstance(v, ast.Attribute) else None
        if base == cls:
            return {getattr(enum, node.attr).value}
    return None


def _top_args(s: str) -> list[str]:
    out, cur, depth, quoted = [], "", 0, False
    for ch in s:
        if ch == "'":
            quoted = not quoted
        if not quoted:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            elif ch == "," and depth == 0:
                out.append(cur.strip())
                cur = ""
                continue
        cur += ch
    out.append(cur.strip())
    return out


def _words(arg: str) -> set[str]:
    return set(re.findall(r"'([a-z_]+)'", arg))


def _allowed() -> set[tuple[str, str, str, str]]:
    return {(a.value, f.value, t.value, r.value) for a, f, t, r in ALLOWED_TRANSITIONS}


def scan_literal_writers() -> tuple[set[tuple[str, str, str, str]], list[str]]:
    """Return (edges some site writes, sites that need a DYNAMIC_WRITERS entry)."""
    allowed = _allowed()
    found: set[tuple[str, str, str, str]] = set()
    unresolved: list[str] = []

    def take(types: set[str], froms: set[str] | None, tos: set[str], reasons: set[str]) -> None:
        if froms:
            found.update((t, f, to, r) for t in types for f in froms for to in tos for r in reasons)
        else:
            found.update(e for e in allowed if e[0] in types and e[2] in tos and e[3] in reasons)

    for path in sorted(PKG.rglob("*.py")):
        if path.name == "transition_enums.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            kw = {k.arg: k.value for k in node.keywords if k.arg}
            if not {"activity_type", "reason", "to_state"} <= kw.keys():
                continue
            types = _vals(kw["activity_type"], "ActivityType", ActivityType)
            tos = _vals(kw["to_state"], "State", State)
            reasons = _vals(kw["reason"], "Reason", Reason)
            if types and tos and reasons:
                take(types, _vals(kw.get("from_state"), "State", State), tos, reasons)
            else:
                unresolved.append(f"{path.relative_to(PKG)}:{node.lineno}")

    for path in sorted(SQL.glob("sp_*.sql")):
        text = path.read_text(encoding="utf-8")
        rel = path.relative_to(PKG).as_posix()
        for m in re.finditer(r"CALL mill_transition_put\(", text):
            depth, j = 1, m.end()
            while depth:
                depth += (text[j] == "(") - (text[j] == ")")
                j += 1
            a = _top_args(text[m.end() : j - 1])
            types, froms, tos, reasons = _words(a[0]), _words(a[2]), _words(a[3]), _words(a[4])
            if types and tos and reasons:
                take(types, froms, tos, reasons)
            elif "mill_transition_put" not in a[0]:
                unresolved.append(f"{rel}:{text.count(chr(10), 0, m.start()) + 1}")
        pat = r"INSERT INTO transition \(activity_type, activity_id, from_state, to_state, reason[^)]*\)\s*(SELECT|VALUES)\s*(.*?);"
        for m in re.finditer(pat, text, flags=re.S):
            line = text.count("\n", 0, m.start()) + 1
            if m.group(1) == "VALUES":
                rows = re.findall(r"\(([^()]*(?:\([^()]*\)[^()]*)*)\)", m.group(2))
                for row in rows:
                    a = _top_args(row)
                    types, froms, tos, reasons = _words(a[0]), _words(a[2]), _words(a[3]), _words(a[4])
                    if types and froms and tos and reasons:
                        take(types, froms, tos, reasons)
                    else:
                        unresolved.append(f"{rel}:{line}")
            else:
                a = _top_args(re.split(r"\bFROM\b", m.group(2), maxsplit=1)[0])
                types, froms, tos, reasons = _words(a[0]), _words(a[2]), _words(a[3]), _words(a[4])
                if types and tos and reasons:
                    take(types, froms, tos, reasons)
                else:
                    unresolved.append(f"{rel}:{line}")
    return found, unresolved


def test_every_allowed_edge_has_a_writer():
    allowed = _allowed()
    found, _ = scan_literal_writers()
    missing = sorted(allowed - found - set(DYNAMIC_WRITERS) - set(PENDING_WRITERS))
    assert not missing, (
        "allowed edges no code writes (write them, or drop them from transition_enums.py, tables.sql "
        "and migrate.py DROPPED_EDGES_1454): " + "; ".join("->".join(e[1:3]) + f" {e[3]} ({e[0]})" for e in missing)
    )


def test_dynamic_and_pending_entries_are_real():
    allowed = _allowed()
    found, _ = scan_literal_writers()
    for edge, (rel, text) in DYNAMIC_WRITERS.items():
        assert edge in allowed, f"{edge} listed as written but not allowed"
        assert text in (PKG / rel).read_text(encoding="utf-8"), f"{edge}: {text!r} not in {rel}"
    for edge in PENDING_WRITERS:
        assert edge in allowed, f"{edge} pending but not allowed"
        assert edge not in found and edge not in DYNAMIC_WRITERS, f"{edge} has a writer now: remove it from PENDING_WRITERS"


def test_every_site_with_a_variable_state_or_reason_is_declared():
    """A site that scan_literal_writers cannot read must be one DYNAMIC_WRITERS covers."""
    _, unresolved = scan_literal_writers()
    known = {
        "server/records/doing.py": 2,  # tw_call and mapped[kind]
        "server/todo_activity.py": 1,
        "server/wake_lease.py": 1,
        "server/sql/sp_cmd.sql": 1,
        "server/sql/sp_hold.sql": 1,
        "server/sql/sp_push.sql": 1,
    }
    got: dict[str, int] = {}
    for site in unresolved:
        rel = site.rsplit(":", 1)[0]
        got[rel] = got.get(rel, 0) + 1
    assert got == known, f"new site with a variable state or reason: {sorted(set(got.items()) ^ set(known.items()))}"


def test_seed_in_tables_sql_is_the_enum():
    text = (SQL / "tables.sql").read_text(encoding="utf-8")
    seed: set[tuple[str, str, str, str]] = set()
    for block in re.findall(
        r"INSERT IGNORE INTO transition_edge \(activity_type, from_state, to_state, reason\) VALUES(.*?);", text, flags=re.S
    ):
        for row in re.findall(r"\('(\w+)','(\w+)','(\w+)','(\w+)'\)", block):
            assert row not in seed, f"seeded twice: {row}"
            seed.add(row)
    allowed = _allowed()
    assert seed == allowed, f"tables.sql only: {sorted(seed - allowed)}; enum only: {sorted(allowed - seed)}"


def test_dropped_edges_are_not_allowed_and_not_seeded():
    from agent_coord.install.migrate import DROPPED_EDGES_1454

    assert len(DROPPED_EDGES_1454) == len(set(DROPPED_EDGES_1454)) == 37
    assert not set(DROPPED_EDGES_1454) & _allowed()


def test_every_state_a_wake_row_can_hold_has_a_taken_edge():
    """Each state a wake row can hold when the desk takes it must be an allowed from-state
    for `taken` / `wake_deliver`. mill_push_take, cmd_push_sent and mill_mail_delete now
    CALL mill_transition_put, so a missing from-state is refused. A row in retry_armed
    was written before card 1454 without that edge (tests/server/test_retry_armed_taken_1454.py).
    """
    held = {"queued", "sent", "missed", "error", "retry_armed"}  # push.put outcomes, mark outcomes, _record_wake_retry
    literal_sets: set[str] = set()
    for path in list(PKG.rglob("*.py")) + list(SQL.glob("*.sql")):
        for m in re.finditer(r"UPDATE wake\s+SET state\s*=\s*'(\w+)'", path.read_text(encoding="utf-8")):
            literal_sets.add(m.group(1))
    assert literal_sets <= held | {"taken"}, f"a wake row can now hold a state this test does not know: {literal_sets - held - {'taken'}}"
    allowed = _allowed()
    missing = sorted(s for s in held if ("wake", s, "taken", "wake_deliver") not in allowed)
    assert not missing, f"mill_push_take, mill_push_take_ids and the reply path write these without an allowed edge: {missing}"
