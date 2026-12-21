"""Card 1163: one name table keyed by type. Name collisions, the reshape, the name
type triggers and the focus label column.

Split out of agent_coord/install/migrate.py with no behavior change.
"""
from __future__ import annotations

_OWNER_DICT: dict | None = None


class _OwnerView:
    """Attribute access to the migrate package's namespace dict."""

    __slots__ = ("_ns",)

    def __init__(self, ns: dict) -> None:
        object.__setattr__(self, "_ns", ns)

    def __getattr__(self, name: str):
        try:
            return self._ns[name]
        except KeyError:
            raise AttributeError(name) from None


def _migrate():
    """The migrate package these names belong to, looked up per call.

    Every name that lived at the top of the former migrate.py is read through
    it, so a test or caller that patches or replaces
    agent_coord.install.migrate.<name> is seen here exactly as when the code
    lived in migrate.py.
    """
    ns = _OWNER_DICT
    if ns is None:
        import sys

        ns = sys.modules["agent_coord.install.migrate"].__dict__
    return _OwnerView(ns)


class Migrate1163Refused(RuntimeError):
    """Card 1163 stopped before changing the book. A name type is wrong, or a suffix will not fit."""


# Letter 5758. The highest rank keeps the bare name. Each lower rank takes the next free name-N.
NAME_RANK_1163 = ("res", "desk", "roster", "tree", "label")

# Pointers that must name one type. seat.desk_id was already a plain id; the others lose their kind column.
_NAME_POINTERS_1163 = (
    ("seat", "desk_id", "desk"),
    ("member", "name_id", "roster"),
    ("human_member", "name_id", "roster"),
    ("activity", "roster_id", "roster"),
    ("mail", "roster_id", "roster"),
    ("todo", "roster_id", "roster"),
    ("doing", "roster_id", "roster"),
    ("score", "roster_id", "roster"),
    ("label", "name_id", "label"),
    ("tree", "name_id", "tree"),
    ("tree_read", "tree_id", "tree"),
    ("hold", "resource_id", "res"),
)

# (table, kind column, index that held it, columns of that index after the drop, ADD statement, fk, fk statement)
_RESHAPE_1163 = (
    ("member", "name_kind", "PRIMARY", ("name_id", "desk_id"),
     "ALTER TABLE member ADD PRIMARY KEY (name_id, desk_id)",
     "fk_member_name",
     "ALTER TABLE member ADD CONSTRAINT fk_member_name FOREIGN KEY (name_id) REFERENCES name (id) ON DELETE RESTRICT"),
    ("human_member", "name_kind", "idx_role", ("name_id", "human_id"),
     "ALTER TABLE human_member ADD KEY idx_role (name_id, human_id)",
     "fk_human_member_name",
     "ALTER TABLE human_member ADD CONSTRAINT fk_human_member_name FOREIGN KEY (name_id) REFERENCES name (id) ON DELETE CASCADE"),
    ("activity", "roster_kind", "idx_roster", ("roster_id", "type", "updated"),
     "ALTER TABLE activity ADD KEY idx_roster (roster_id, type, updated)",
     "fk_activity_roster",
     "ALTER TABLE activity ADD CONSTRAINT fk_activity_roster FOREIGN KEY (roster_id) REFERENCES name (id) ON DELETE RESTRICT"),
    ("mail", "roster_kind", "idx_mail_roster", ("roster_id",),
     "ALTER TABLE mail ADD KEY idx_mail_roster (roster_id)",
     "fk_mail_roster",
     "ALTER TABLE mail ADD CONSTRAINT fk_mail_roster FOREIGN KEY (roster_id) REFERENCES name (id) ON DELETE RESTRICT"),
    ("todo", "roster_kind", "idx_roster", ("roster_id", "status", "updated"),
     "ALTER TABLE todo ADD KEY idx_roster (roster_id, status, updated)",
     "fk_todo_roster",
     "ALTER TABLE todo ADD CONSTRAINT fk_todo_roster FOREIGN KEY (roster_id) REFERENCES name (id) ON DELETE RESTRICT"),
    ("doing", "roster_kind", "idx_roster", ("roster_id",),
     "ALTER TABLE doing ADD KEY idx_roster (roster_id)",
     "fk_doing_roster",
     "ALTER TABLE doing ADD CONSTRAINT fk_doing_roster FOREIGN KEY (roster_id) REFERENCES name (id) ON DELETE RESTRICT"),
    ("score", "roster_kind", "idx_score_who", ("roster_id", "desk_key", "kpi"),
     "ALTER TABLE score ADD UNIQUE KEY idx_score_who (roster_id, desk_key, kpi)",
     "fk_score_roster",
     "ALTER TABLE score ADD CONSTRAINT fk_score_roster FOREIGN KEY (roster_id) REFERENCES name (id) ON DELETE RESTRICT"),
    ("label", "name_kind", "idx_label_ord", ("name_id", "ord", "created"),
     "ALTER TABLE label ADD KEY idx_label_ord (name_id, ord, created)",
     "fk_label_name",
     "ALTER TABLE label ADD CONSTRAINT fk_label_name FOREIGN KEY (name_id) REFERENCES name (id) ON DELETE RESTRICT"),
    ("tree", "name_kind", "PRIMARY", ("name_id", "type", "id"),
     "ALTER TABLE tree ADD PRIMARY KEY (name_id, type, id)",
     "fk_tree_name",
     "ALTER TABLE tree ADD CONSTRAINT fk_tree_name FOREIGN KEY (name_id) REFERENCES name (id) ON DELETE RESTRICT"),
    ("tree_read", "tree_kind", "idx_tree", ("tree_id",),
     "ALTER TABLE tree_read ADD KEY idx_tree (tree_id)",
     "fk_tree_read_tree",
     "ALTER TABLE tree_read ADD CONSTRAINT fk_tree_read_tree FOREIGN KEY (tree_id) REFERENCES name (id) ON DELETE RESTRICT"),
    ("hold", "resource_kind", "idx_hold", ("resource_id",),
     "ALTER TABLE hold ADD UNIQUE KEY idx_hold (resource_id)",
     "fk_hold_res",
     "ALTER TABLE hold ADD CONSTRAINT fk_hold_res FOREIGN KEY (resource_id) REFERENCES name (id) ON DELETE RESTRICT"),
)


def free_name_suffix(base: str, taken) -> str:
    """Next shell-safe base-N that taken(candidate) says is free. taken is a callable."""
    n = 1
    while True:
        candidate = f"{base}-{n}"
        if len(candidate) > 64:
            raise _migrate().Migrate1163Refused(f"name suffix exceeds 64 characters: {base}")
        if not taken(candidate):
            return candidate
        n += 1


def _index_cols(cur, table: str, name: str) -> list[str]:
    cur.execute(
        "SELECT COLUMN_NAME FROM information_schema.STATISTICS "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s AND INDEX_NAME = %s "
        "ORDER BY SEQ_IN_INDEX",
        (table, name),
    )
    return [r[0] for r in cur.fetchall()]


def _drop_fk(cur, table: str, name: str) -> None:
    if _migrate()._fk_exists(cur, table, name):
        cur.execute(f"ALTER TABLE `{table}` DROP FOREIGN KEY `{name}`")


def _name_taken(cur, candidate: str) -> bool:
    """True when any row holds the string, retired and trashed included."""
    cur.execute("SELECT 1 FROM name WHERE name = %s LIMIT 1", (candidate,))
    return cur.fetchone() is not None


def _trigger_statement(text: str, name: str) -> str:
    """One CREATE TRIGGER body from tables.sql, without the client delimiter."""
    key = f"CREATE TRIGGER {name}"
    start = text.index(key)
    end = text.index("END //", start)
    return text[start:end].rstrip() + "\nEND"


def _install_name_fixed(cur) -> None:
    """Replace name_fixed so the collision step can rename a retired row."""
    text = (_migrate().sql_dir() / "tables.sql").read_text(encoding="utf-8-sig")
    cur.execute("DROP TRIGGER IF EXISTS name_fixed")
    cur.execute(_migrate()._trigger_statement(text, "name_fixed"))


def _ensure_focus_label_column(cur) -> None:
    """seat.focus_label_id, the desk's focus list. Present on a fresh book already."""
    if not _migrate()._table_exists(cur, "seat"):
        return
    if not _migrate()._column_exists(cur, "seat", "focus_label_id"):
        after = " AFTER doing_id" if _migrate()._column_exists(cur, "seat", "doing_id") else ""
        cur.execute("ALTER TABLE seat ADD COLUMN focus_label_id BIGINT UNSIGNED NULL" + after)
    if _migrate()._index_cols(cur, "seat", "idx_focus_label") != ["focus_label_id"]:
        _migrate()._drop_index_if(cur, "seat", "idx_focus_label")
        cur.execute("ALTER TABLE seat ADD UNIQUE KEY idx_focus_label (focus_label_id)")
    if not _migrate()._fk_exists(cur, "seat", "fk_seat_focus_label"):
        cur.execute(
            "ALTER TABLE seat ADD CONSTRAINT fk_seat_focus_label "
            "FOREIGN KEY (focus_label_id) REFERENCES name (id) ON DELETE RESTRICT"
        )


def _link_focus_labels(cur) -> None:
    """A live label that still shares a live desk's string is that desk's focus list.

    Called before the collision rename, while the two strings still match.
    A retired or trashed label is renamed with every other loser and is not the list.
    """
    if not _migrate()._column_exists(cur, "seat", "focus_label_id"):
        return
    live = "l.deleted IS NULL"
    if _migrate()._column_exists(cur, "name", "trashed"):
        live += " AND l.trashed IS NULL"
    cur.execute(
        "UPDATE seat s "
        "JOIN name d ON d.id = s.desk_id AND d.type = 'desk' AND d.deleted IS NULL "
        "JOIN name l ON l.type = 'label' AND l.name = d.name AND " + live + " "
        "SET s.focus_label_id = l.id "
        "WHERE s.focus_label_id IS NULL"
    )


def _rename_name_collisions(cur) -> int:
    """Highest rank keeps the bare string. Each lower row takes the next free name-N."""
    cur.execute("SELECT name FROM name GROUP BY name HAVING COUNT(*) > 1")
    groups = [r[0] for r in cur.fetchall()]
    renamed = 0
    order = ", ".join(f"'{t}'" for t in _migrate().NAME_RANK_1163)
    for bare in groups:
        cur.execute(
            f"SELECT id, type, name FROM name WHERE name = %s ORDER BY FIELD(type, {order}), id",
            (bare,),
        )
        rows = cur.fetchall()
        for nid, typ, nm in rows[1:]:
            if typ == "res":
                raise _migrate().Migrate1163Refused("refusing to rename a res name")
            candidate = _migrate().free_name_suffix(str(nm), lambda c: _migrate()._name_taken(cur, c))
            cur.execute("UPDATE name SET name = %s WHERE id = %s", (candidate, nid))
            renamed += 1
    return renamed


def _preflight_name_types(cur) -> None:
    bad = []
    for table, column, kind in _migrate()._NAME_POINTERS_1163:
        if not _migrate()._table_exists(cur, table) or not _migrate()._column_exists(cur, table, column):
            continue
        cur.execute(
            f"SELECT COUNT(*) FROM `{table}` t JOIN name n ON n.id = t.`{column}` WHERE n.type <> %s",
            (kind,),
        )
        n = int(cur.fetchone()[0])
        if n:
            bad.append(f"{table}.{column} has {n} {kind} mismatch")
    if bad:
        raise _migrate().Migrate1163Refused("; ".join(bad))


def _drop_index_if(cur, table: str, name: str) -> None:
    cols = _migrate()._index_cols(cur, table, name)
    if not cols:
        return
    if name == "PRIMARY":
        cur.execute(f"ALTER TABLE `{table}` DROP PRIMARY KEY")
    else:
        cur.execute(f"ALTER TABLE `{table}` DROP INDEX `{name}`")


def _reshape_1163(cur) -> None:
    for table, _column, index_name, _want, _ddl, fk, _fk_ddl in _migrate()._RESHAPE_1163:
        _migrate()._drop_fk(cur, table, fk)
    if _migrate()._index_exists(cur, "name", "idx_type"):
        cur.execute("ALTER TABLE name DROP INDEX idx_type")
    if _migrate()._index_exists(cur, "name", "idx_id_type"):
        cur.execute("ALTER TABLE name DROP INDEX idx_id_type")
    if _migrate()._index_cols(cur, "name", "idx_name") != ["name"]:
        _migrate()._drop_index_if(cur, "name", "idx_name")
        cur.execute("ALTER TABLE name ADD UNIQUE KEY idx_name (name)")
    for table, column, index_name, want, ddl, fk, fk_ddl in _migrate()._RESHAPE_1163:
        if _migrate()._column_exists(cur, table, column):
            _migrate()._drop_kind_checks(cur, table, column)
            cols = _migrate()._index_cols(cur, table, index_name)
            if column in cols:
                _migrate()._drop_index_if(cur, table, index_name)
            cur.execute(f"ALTER TABLE `{table}` DROP COLUMN `{column}`")
        # Card 1214 drops score.roster_id and score.desk_key. Do not put that
        # index back once those columns are gone.
        if any(not _migrate()._column_exists(cur, table, col) for col in want):
            continue
        if _migrate()._index_cols(cur, table, index_name) != list(want):
            _migrate()._drop_index_if(cur, table, index_name)
            cur.execute(ddl)
        if not _migrate()._fk_exists(cur, table, fk):
            cur.execute(fk_ddl)


def name_type_trigger_sql(text: str) -> list[tuple[str, str]]:
    """The card 1163 triggers between the markers. Leading comments are not part of the statement."""
    start = text.index("-- card 1163 name-type triggers BEGIN")
    end = text.index("-- card 1163 name-type triggers END")
    out: list[tuple[str, str]] = []
    for part in text[start:end].split("//"):
        lines: list[str] = []
        started = False
        for line in part.splitlines():
            if not started:
                if not line.strip().upper().startswith("CREATE TRIGGER"):
                    continue
                started = True
            lines.append(line)
        stmt = "\n".join(lines).strip()
        if not stmt.upper().startswith("CREATE TRIGGER"):
            continue
        out.append((stmt.split()[2], stmt))
    return out


def _install_name_type_triggers(cur) -> int:
    found = _migrate().name_type_trigger_sql((_migrate().sql_dir() / "tables.sql").read_text(encoding="utf-8-sig"))
    if len(found) != 24:
        raise _migrate().Migrate1163Refused(f"expected 24 name-type triggers, parsed {len(found)}")
    for name, stmt in found:
        cur.execute(f"DROP TRIGGER IF EXISTS `{name}`")
        cur.execute(stmt)
    return len(found)


def _drop_kind_checks(cur, table: str, column: str) -> None:
    """Drop a CHECK that names the kind column. DROP COLUMN does not always take it."""
    cur.execute(
        "SELECT c.CONSTRAINT_NAME, c.CHECK_CLAUSE "
        "FROM information_schema.CHECK_CONSTRAINTS c "
        "JOIN information_schema.TABLE_CONSTRAINTS t "
        "ON t.CONSTRAINT_SCHEMA = c.CONSTRAINT_SCHEMA AND t.CONSTRAINT_NAME = c.CONSTRAINT_NAME "
        "WHERE c.CONSTRAINT_SCHEMA = DATABASE() AND t.TABLE_NAME = %s AND t.CONSTRAINT_TYPE = 'CHECK'",
        (table,),
    )
    for name, clause in cur.fetchall():
        if column in (clause or "").replace("`", ""):
            cur.execute(f"ALTER TABLE `{table}` DROP CHECK `{name}`")


def apply_1163(cn) -> list[str]:
    """One name string in the office. Plain id pointers, type triggers, collision suffixes.

    Idempotent. migrate_080.sql is not changed. A wrong name.type on an existing pointer
    refuses the run; name.type is not rewritten.
    """
    cur = cn.cursor()
    try:
        if not _migrate()._table_exists(cur, "name"):
            return []
        already = _migrate()._book_is_1163(cn)
        _migrate()._preflight_name_types(cur)
        # The trigger on an older book refuses a retired rename. Install the flag form first.
        _migrate()._install_name_fixed(cur)
        _migrate()._ensure_focus_label_column(cur)
        renamed = 0
        if not already:
            _migrate()._link_focus_labels(cur)
            cur.execute("SET @mill_allow_retired_rename = 1")
            try:
                renamed = _migrate()._rename_name_collisions(cur)
            finally:
                cur.execute("SET @mill_allow_retired_rename = NULL")
            _migrate()._reshape_1163(cur)
            cur.execute("ALTER TABLE name AUTO_INCREMENT = 100")
        _migrate()._install_name_type_triggers(cur)
        cn.commit()
        if already:
            return []
        return [f"migrate_1163:renamed({renamed})"]
    except Exception:
        cn.rollback()
        raise
    finally:
        cur.close()
