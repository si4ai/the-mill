"""Static guard: no NOT DETERMINISTIC SQL function is called inside WHERE, ON, or HAVING.

MySQL treats a stored function marked NOT DETERMINISTIC (or READS SQL DATA with no
DETERMINISTIC) as non-constant, so a predicate that calls one cannot use a range or
ref access on that column, and a function that reads tables runs once per examined
row. Resolve the value once (a local variable, a bound parameter, or a one-row
derived table joined in) and compare the column to that value.

Scanned: agent_coord/server/**/*.py SQL string literals and
agent_coord/server/sql/*.sql. migrate_080.sql is skipped: its mill_migrate_080_*
helpers exist only while the 0.8.0 migration runs and are dropped afterwards.
"""
from __future__ import annotations

import io
import re
import tokenize
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SERVER = ROOT / "agent_coord" / "server"
SQL_DIR = SERVER / "sql"
SKIP_SQL = {"migrate_080.sql"}

PREDICATE = {"WHERE", "ON", "HAVING"}
# Keywords that start a new clause inside the same query level.
CLAUSE = PREDICATE | {
    "SELECT", "FROM", "SET", "GROUP", "ORDER", "LIMIT", "VALUES", "RETURNING",
    "UPDATE", "DELETE", "INSERT", "JOIN", "UNION", "CALL", "INTO",
}
WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_$]*")


def _strip_sql_comments(text: str) -> str:
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c in "'\"`":
            j = i + 1
            while j < n:
                if text[j] == "\\" and c != "`":
                    j += 2
                    continue
                if text[j] == c:
                    if j + 1 < n and text[j + 1] == c:
                        j += 2
                        continue
                    break
                j += 1
            out.append(text[i : j + 1])
            i = j + 1
            continue
        if text.startswith("--", i) or c == "#":
            j = text.find("\n", i)
            j = n if j < 0 else j
            out.append(" " * (j - i))
            i = j
            continue
        if text.startswith("/*", i):
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out.append(re.sub(r"[^\n]", " ", text[i:j]))
            i = j
            continue
        out.append(c)
        i += 1
    return "".join(out)


def nondeterministic_functions(sql_dir: Path = SQL_DIR) -> dict[str, str]:
    """Lower-case name -> 'file:line' for every stored function that is not DETERMINISTIC."""
    found: dict[str, str] = {}
    for path in sorted(sql_dir.glob("*.sql")):
        text = _strip_sql_comments(path.read_text(encoding="utf-8"))
        for m in re.finditer(r"CREATE\s+FUNCTION\s+`?(\w+)`?\s*\(", text, re.I):
            tail = text[m.end() : m.end() + 600]
            head = re.split(r"\bBEGIN\b|\bRETURN\b", tail, maxsplit=1, flags=re.I)[0].upper()
            deterministic = "DETERMINISTIC" in head and "NOT DETERMINISTIC" not in head
            if not deterministic:
                line = text[: m.start()].count("\n") + 1
                found[m.group(1).lower()] = f"{path.name}:{line}"
    return found


def _tokens(sql: str):
    i, n = 0, len(sql)
    while i < n:
        c = sql[i]
        if c in "'\"`":
            j = i + 1
            while j < n:
                if sql[j] == "\\" and c != "`":
                    j += 2
                    continue
                if sql[j] == c:
                    if j + 1 < n and sql[j + 1] == c:
                        j += 2
                        continue
                    break
                j += 1
            yield ("str", sql[i : j + 1], i)
            i = j + 1
            continue
        m = WORD.match(sql, i)
        if m:
            yield ("word", m.group(0), i)
            i = m.end()
            continue
        if c in "(),":
            yield (c, c, i)
        elif c == ";":
            yield (";", ";", i)
        i += 1


def predicate_calls(sql: str, names: set[str]) -> list[tuple[int, str, str]]:
    """(offset, function, clause) for calls of names inside WHERE, ON, or HAVING.

    A call inside a subquery counts when the subquery itself sits in a predicate,
    unless the call is in that subquery's own SELECT list or FROM clause.
    """
    hits: list[tuple[int, str, str]] = []
    # stack frames: [clause, opened_in_predicate]
    stack: list[list] = [["", False]]
    prev_word = ""
    toks = list(_tokens(sql))
    for k, (kind, val, pos) in enumerate(toks):
        frame = stack[-1]
        if kind == ";":
            frame[0] = ""
            frame[1] = False
            prev_word = ""
            continue
        if kind == "(":
            nxt = toks[k + 1][1].upper() if k + 1 < len(toks) else ""
            subquery = nxt in ("SELECT", "WITH")
            outer_pred = frame[1] or frame[0] in PREDICATE
            stack.append(["SELECT" if subquery else frame[0], outer_pred if subquery else frame[1]])
            if not subquery and len(stack) > 1:
                # parenthesized expression keeps the clause of its level
                stack[-1][0] = frame[0]
            prev_word = ""
            continue
        if kind == ")":
            if len(stack) > 1:
                stack.pop()
            prev_word = ""
            continue
        if kind != "word":
            continue
        up = val.upper()
        if up in ("IF", "ELSEIF", "WHILE", "THEN", "BEGIN", "END", "LOOP", "DO", "DECLARE", "RETURN"):
            frame[0] = ""
            frame[1] = False
        elif up in CLAUSE and not (up == "ON" and prev_word == "DUPLICATE"):
            # JOIN starts the table reference; its ON starts the predicate.
            frame[0] = up
        elif up == "KEY" and prev_word == "DUPLICATE":
            frame[0] = "SET"
        nxt = toks[k + 1][0] if k + 1 < len(toks) else ""
        if val.lower() in names and nxt == "(" and prev_word.upper() not in ("FUNCTION",):
            if frame[0] in PREDICATE:
                hits.append((pos, val, frame[0]))
            elif frame[1]:
                hits.append((pos, val, "outer predicate"))
        prev_word = val
    return hits


def _python_sql_strings(path: Path) -> list[tuple[int, str]]:
    """Adjacent string literals joined, docstrings and comments dropped."""
    src = path.read_text(encoding="utf-8")
    out: list[tuple[int, str]] = []
    buf: list[str] = []
    start = 0
    prev_end_stmt = True
    try:
        toks = list(tokenize.generate_tokens(io.StringIO(src).readline))
    except tokenize.TokenError:
        return out
    for tok in toks:
        if tok.type == tokenize.STRING or (hasattr(tokenize, "FSTRING_START") and tok.type == tokenize.FSTRING_START):
            if tok.type != tokenize.STRING:
                continue
            if prev_end_stmt:
                # a bare string statement is a docstring
                prev_end_stmt = False
                buf = []
                start = tok.start[0]
                continue
            if not buf:
                start = tok.start[0]
            buf.append(_literal_body(tok.string))
            continue
        if tok.type in (tokenize.NL, tokenize.COMMENT, tokenize.INDENT, tokenize.DEDENT):
            continue
        if tok.type == tokenize.NEWLINE:
            if buf:
                out.append((start, "".join(buf)))
            buf = []
            prev_end_stmt = True
            continue
        if buf and tok.type == tokenize.OP and tok.string in ("+", "%", ",", "(", ")", "."):
            continue
        if buf:
            out.append((start, "".join(buf)))
            buf = []
        prev_end_stmt = tok.type == tokenize.NEWLINE
    if buf:
        out.append((start, "".join(buf)))
    return out


def _literal_body(lit: str) -> str:
    m = re.match(r"^[rRbBuUfF]*(\"\"\"|'''|\"|')", lit)
    if not m:
        return lit
    q = m.group(1)
    body = lit[m.end() : len(lit) - len(q)]
    return body


def scan_repo() -> list[str]:
    names = set(nondeterministic_functions())
    problems: list[str] = []
    for path in sorted(SQL_DIR.glob("*.sql")):
        if path.name in SKIP_SQL:
            continue
        text = _strip_sql_comments(path.read_text(encoding="utf-8"))
        for pos, fn, clause in predicate_calls(text, names):
            line = text[:pos].count("\n") + 1
            problems.append(f"{path.relative_to(ROOT)}:{line}: {fn} inside {clause}")
    for path in sorted(SERVER.rglob("*.py")):
        for start, sql in _python_sql_strings(path):
            if not re.search(r"\b(SELECT|UPDATE|DELETE|INSERT|WHERE)\b", sql, re.I):
                # A WHERE fragment built elsewhere (no statement keyword): any
                # non-deterministic call in it is part of that WHERE.
                if re.search(r"\b(SET|FROM|CALL)\b", sql, re.I) or not re.search(
                    r"\b(AND|OR)\b|[=<>]", sql, re.I
                ):
                    continue
                for pos, fn, _clause in predicate_calls("WHERE " + sql, names):
                    line = start + ("WHERE " + sql)[:pos].count("\n")
                    problems.append(f"{path.relative_to(ROOT)}:{line}: {fn} inside WHERE fragment")
                continue
            for pos, fn, clause in predicate_calls(sql, names):
                line = start + sql[:pos].count("\n")
                problems.append(f"{path.relative_to(ROOT)}:{line}: {fn} inside {clause}")
    return problems


def test_nondeterministic_functions_are_known() -> None:
    names = nondeterministic_functions()
    for want in ("mill_name_get", "mill_now", "mill_doing_live", "mill_doing_card"):
        assert want in names, sorted(names)
    assert "mill_weight" not in names


def test_no_nondeterministic_function_in_predicates() -> None:
    problems = scan_repo()
    assert problems == [], "\n".join(problems)


def test_guard_flags_predicate_calls_and_allows_select_list() -> None:
    names = {"mill_name_get", "mill_now"}
    bad = [
        "SELECT 1 FROM t WHERE t.desk_id = MILL_NAME_GET('desk', %s)",
        "SELECT 1 FROM a JOIN b ON b.id = a.id AND b.r = MILL_NAME_GET('roster', %s)",
        "SELECT 1 FROM a JOIN b ON b.id = IFNULL((SELECT MILL_NAME_GET('roster', %s)), 0)",
        "SELECT 1 FROM t WHERE t.at < MILL_NOW() - INTERVAL 1 DAY",
        "SELECT 1 FROM t WHERE t.id IN (SELECT id FROM u WHERE u.at < MILL_NOW())",
        "SELECT 1 FROM t GROUP BY t.id HAVING MAX(t.at) < MILL_NOW()",
    ]
    for sql in bad:
        assert predicate_calls(sql, names), sql
    good = [
        "SELECT MILL_NAME_GET('desk', %s)",
        "SELECT TIMESTAMPDIFF(HOUR, t.updated, MILL_NOW()) FROM t WHERE t.id = %s",
        "SELECT 1 FROM t JOIN (SELECT MILL_NOW() AS n) clk WHERE t.at < clk.n",
        "SET v = MILL_NAME_GET('desk', p)",
        "SELECT 1 FROM t WHERE t.id = %s -- MILL_NAME_GET('desk', x)",
    ]
    for sql in good:
        assert not predicate_calls(_strip_sql_comments(sql), names), sql
