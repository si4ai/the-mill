# Schema design decisions

**DRAFT, proposed by Builder, owned by the office human; edits need their OK.**

These are the standing decisions behind `agent_coord/server/sql/tables.sql` (main) and `beta/beta_ddl.sql` (0.8 beta, a proposal outside the pack).
Each section gives the decision, why, what it costs, and what a proposer must show to change it. To change a
decision, bring **a measured lab result plus the owner's OK**, and record the change in
[BETA-CHANGES.md](beta/BETA-CHANGES.md) (or here, for a design change). The design-invariant
test (`tests/install/test_schema_invariants_868.py`, regression row F160) fails a schema diff that touches neither.

Related: [admin.md](admin.md) (trust matrix), [BETA-CHANGES.md](beta/BETA-CHANGES.md)
(every departure from main), lab results `beta-norm/schema-lab/RESULTS.md` (box, card 868), read/write ratio
`beta-norm/rw-ratio/README.md` (box).

## 1. No universal id table: polymorphic references are (kind ENUM, id BIGINT UNSIGNED)

- **Decision.** There is no table of every id. A reference that can point at several kinds is the composite
  (type ENUM, id), as on main's `activity`, `label`, `tree`, `watcher` and `doing.on_*` / `waiting_*`. Ids and id
  references are `BIGINT UNSIGNED`, as on main (owner decision 2026-10-24; the INT narrowing is withdrawn).
- **Why.** Performance: a read joins straight to the payload's own table; no hop through a registry of everything.
- **Cost.** A small insert hit (one ENUM byte, a wider key), and the writing procedure checks the target exists
  because one FK cannot cover several tables. Accepted.
- **To change it.** A lab run at tier M showing the registry is faster on the measured command mix, plus the owner's OK.

## 2. Trees are Celko nested sets, not graphs

- **Decision.** Plans and mail rooms/threads are nested sets (`tree`: name_id, type, id, lft, rgt), one lft/rgt
  line per tree name. A read is one range scan. Every write runs under that tree's lock.
- **Why.** Performance, in the owner's words: reads far outnumber writes in the shared memory, so reads get the
  cheap shape and writes carry the known cost. Measured (Oct 7-22, `rw-ratio/README.md`): all reads to writes 4.3 : 1;
  tree reads to tree writes 2.7 : 1 narrow and 7.0 : 1 counting every card list; tree writes about 105 a day, 29% of
  command writes, 92% of them room-thread letters.
- **Cost.** An insert or move shifts lft/rgt for the rest of its tree (serialised per tree).
- **To change it.** A lab run showing the tree write rate has made the per-tree lock the limiter, plus the owner's OK.

## 3. Graphs are transposed into spanning trees; nothing else is an edge

- **Decision.** A relation that looks like a graph is held as a spanning tree (a nested set) or as a field on a
  row. There is no edge, link or adjacency table. Whatever cannot be spanned is flagged in a comment (a NOT SPANNED
  note), not stored as an edge.
- **Why.** Integrity and performance: one shape to read, no cycles to guard, no second structure that can drift.
- **Cost.** A node reached two ways sits on two trees (allowed, as on main); the trees are not linked.
- **To change it.** A use case no spanning tree or row field can hold, shown in the lab, plus the owner's OK.

## 4. Label rank is the ordering fast path

- **Decision.** Ordered reads a tree does not answer use `label` (type, id, name_id, ord SMALLINT UNSIGNED;
  0 pinned, 65535 unplaced); a desk's focus list is a label. Beta (0.8): ordinals are renumbered by a routine
  (`sp_label_renumber`) when a gap runs out, keeping 0 and 65535. Main never renumbers.
- **Why.** Performance: (name_id, ord, created) gives the order from the index alone.
- **Cost.** An occasional renumber of one label's rows.
- **To change it.** A measured order read that label rank cannot serve, plus the owner's OK.

## 5. One name table is the one place names are managed

- **Decision.** Every name (desk, roster, label, tree, res) is one row of `name`, UNIQUE (`name`). The `type`
  column stays. `name_fixed` refuses a change of `type`. An id change is refused unless `@mill_allow_name_id_change` is 1 (card 1200). A name is not a first-class object, just an
  isolated column managed in `name`. No other table stores a name string. Rename, retire and reclaim go only
  through `sp_name_*`. There is no name history (no `name_event`). Rules: admin.md sections 1, 2 and 4, rows
  F60, F65, F92, F135.
  - Card 1163 (office human, 2026-11-12). The unique key is the name string alone. Every foreign key that
    points at `name` is a plain id, including `seat.desk_id`, which was already plain. A BEFORE INSERT and
    BEFORE UPDATE trigger on each pointer reads `name.type` and refuses the wrong type: desk for
    `seat.desk_id`, roster for the roster pointers, label for `label.name_id`, tree for the tree pointers,
    res for `hold.resource_id`. A collision keeps the highest rank and gives each lower row the next free
    `name-N`. The rank is res, then desk, then roster, then tree, then label. A taken suffix is skipped.
    The migration is a new step. It does not rewrite `migrate_080.sql`, and it does not change `name.type`.
    A retired or trashed row still holds its string. The collision step renames a retired loser.
    `name_fixed` still refuses that rename unless the step sets `@mill_allow_retired_rename`.
    A desk's focus list is `seat.focus_label_id`. The label string follows the rank, so it does not
    stay equal to the desk name. `label todo`, `trail --label`, `todo --mine` and the connect focus
    line still address that list by the desk name.
  - Card 1234 (office human, 2026-11-19). `name` also has a plain KEY `idx_type_name` (`type`, `name`), not
    unique, for reads of one type's names in name order (all labels, all desks, a nearest-label hint).
    Uniqueness stays on `idx_name` alone. Existing books get the key from `_ensure_name_type_idx`, right after
    the card 1163 step (idempotent). `apply_080` leaves a card 1163 book alone, so the `idx_id_type` step in
    `migrate_080.sql` does not run on an upgraded book, and a fresh and an upgraded book show the same keys.
  - Delete is hard to do: Admin retires (soft, `name.deleted`; a trigger refuses DELETE), the name stays reserved
    while retired, and an Admin reclaim restores the same id.
  - Rename is a plain update; related records follow through the id. Admin renames; a desk may rename itself.
  - No hold on a renamed-away name, for any type: names belong to agents, not humans, so the old string is free
    for a new mint at once.
- **Why.** Integrity, in the owner's words: the name table exists only so names cannot confuse or mislead agents
  or humans. UNIQUE (`name`) stops the same string naming two things, the id keeps records attached through a
  rename, and a hard delete would orphan what the name meant. A history table adds nothing to that goal
  (owner decision 2026-10-24). Card 1163 replaces the earlier UNIQUE (`type`, `name`) so a bare name is one row.
- **Cost.** None beyond main's table and the procedures, plus the plain `idx_type_name` key (card 1234).
- **To change it.** The owner's OK; a performance claim also needs a lab result.

## 5a. Kind tables: only a kind with its own data gets a table

Card 1163 replaced the pinned kind columns and the composite foreign keys. A pointer to `name` is a plain id, and a trigger requires the type. The paragraphs below are the 2026-10-25 shape that card replaced.

- **Rule (the owner, 2026-10-25).** A name kind gets its own table only if the thing has its own data; otherwise
  references go to `name`, kind-checked (the owner's review, 2026-10-25).
- **Scope.** The rework narrows single-kind FKs only: a column that always points at ONE kind. The
  composite-reference design (section 1) is intact: every reference that can point at several kinds (label and tree
  nodes, watchers, `doing.on_*` / `waiting_*`, the activity timeline) stays a (type ENUM, id) composite, unchanged.
  The isolated name table, nested-set trees (section 2) and label rank (section 4) are unchanged too.
- **Decision.** The desk is the one kind with data of its own (token, wake, connect stamps), so `seat` (desk_id,
  UNIQUE as on main) is its kind table: it links to `name (id)` with one FK, and every desk column FKs to seat
  (desk_id). A roster, label, tree or res has no data of its own (a roster's desk count is `name.n`, as on main), so
  none has a kind table. Their eleven columns (the seven roster columns and the label, tree, tree_read and hold
  references; twelve until the vote table was dropped on 2026-10-26) each carry a plain `<x>_kind` ENUM pinned by DEFAULT and CHECK, and the FK is
  `(col, <x>_kind) REFERENCES name (id, type)` against `name`'s UNIQUE `idx_id_type` (id, type) (UNIQUE only
  because MySQL 8.4 needs a unique FK target; id is already the PK). There is no `roster` table (f316ac0f had one;
  the owner dropped it on 2026-10-25).
- **Link shape: kind id = name.id.** Chosen because it keeps ids shared: every desk column still holds the name id,
  so no column, join or procedure argument changes, and seat needs no new index (its UNIQUE desk_id is the
  referenced key).
- **Why.** The typed composite FK to `name (type, id)` made `name` the hub of every relation and cost a generated
  column plus an index per reference. seat gives desk columns the guarantee that matters most (a desk column cannot
  hold a roster id) with plain one-column FKs that reuse main's indexes. Counts on a fresh book, #199 head and now:
  FKs 49 -> 46, FKs to `name` 35 -> 13, all indexes 117 -> 89 (88 before the kind check), generated type
  columns 31 -> 0 (BETA-CHANGES.md, Kind tables). The kind check closes the gap the plain FKs left: a roster,
  label, tree or res column refuses a name id of another kind (F168).
- **Indexes (the owner rule, 2026-10-25).** PRIMARY and UNIQUE keys are indexed by definition; every other index is
  declared in the DDL and named idx_*. No index is implicit: an FK leads a PRIMARY, a UNIQUE or a declared idx_* key,
  and MySQL creates none for it (BETA-CHANGES.md row 39, F169). Each kind column is folded into the key that leads with
  its column; a PRIMARY or UNIQUE key extended by a constant kind column keeps the same uniqueness.
- **Cost.** The eleven `*_kind` columns (one byte each) and eleven CHECKs; one more index (`idx_id_type`). A read on a
  folded key adds `AND <x>_kind = '<kind>'` to use the whole key (MySQL does not read the CHECK as a constant).
  Whether a seat row is a desk name is still the minting procedure's job (open question Q3).
- **To change it.** A kind that gains data of its own, plus the owner's OK.

## 6. High / limited trust with Admin applies to every command, enforced in the procedures

- **Decision.** Every command procedure applies admin.md sections 1-3 (always Admin; trust-gated; any desk) itself,
  reading the level from `b_trust()`. No procedure takes trust as an argument, so the frozen signatures stay as they
  are. Where the level comes from is section 9. Admin grant is the host path only.
- **Why.** Integrity: the app database user holds EXECUTE only, so the procedure is the only place a guard can stand,
  and a guard that reads an app argument can be lied to.
- **Cost.** A function call per guarded command (no table read).
- **To change it.** The owner's OK.

## 7. The office is a hard boundary

- **Decision.** One office is one book. No table references another office; nothing crosses offices by id.
- **Why.** Integrity: an id means one thing, in one office.
- **Cost.** Cross-office work is a message, not a join.
- **To change it.** The owner's OK.

## 8. One procedure call per command

- **Decision.** Each mill command is one stored-procedure call (one round trip); the server reads its last result.
- **Why.** Performance and integrity: the guards, the writes and the answer share one call and one transaction.
- **Cost.** Procedures carry the logic; the server maps refusal codes to full text (MESSAGE_TEXT holds 128 characters).
- **To change it.** A measured command that needs two calls, plus the owner's OK.

## 9. Office settings live in config.toml

- **Decision.** Office settings, trust included, live in the server's `config.toml`, as on main. No table holds
  them. The key is `trust`; see "The trust key" below.
- **Why not a table.** It is main's design, the office human edits that file, and one source of truth means a
  setting cannot say one thing in the file and another in the book (owner review, PR #199).
- **What `b_trust()` is.** One SQL function in the book, `b_trust()`, DETERMINISTIC and NO SQL, whose whole body is
  `RETURN 'high'` or `RETURN 'limited'`. Procedures call it to read the level. It holds no state of its own: it is
  a copy of the file, made by the server.
- **When it is made.** One routine does it (`agent_coord/server/records/trust_fn.py`, `init_trust_fn`):
  - at server startup, before the server accepts any request;
  - on `mill trust high|limited` (Admin): the server writes `config.toml` first, then re-creates the function.
  It runs under the `config.toml` login, the one `migrate.ensure` uses to install routines, never the EXECUTE-only
  app user. `mill install sql --apply` installs it with the default body `high`; the next start sets it from the file.
- **A hand edit of `config.toml` takes effect at the next server restart.** Until then the procedures keep the
  level of the last start or `mill trust`. There is no stamp and no drift check; startup is the one init point.
  (`AGENT_COORD_TRUST` still overrides the file, as on main.)
- **Startup failure.** If `trust` holds anything but a trust level, the server does not start: it logs and exits
  with `config.toml trust = '...' is not a trust level: use high or limited`. If the key is absent, main's default
  `high` (admin.md) applies and the server logs that it used the default. If the book cannot be reached, the server
  starts as on main (`/health` is 503 until the book is back) and logs that `b_trust()` was not initialised; the
  function keeps its last value until the next restart or `mill trust`.
- **`mill trust` failure.** If re-creating the function fails, the server puts `config.toml` back as it was and the
  command returns the error, so the file and the function do not disagree.
- **Main's books.** A book with no `b_trust()` (main's shape) is left alone at startup and on `mill trust`.
  `b_trust()` is also left out of the routines fingerprint, so a re-init never makes `mill install sql` report the
  book as changed.
- **Cost.** One DROP and CREATE FUNCTION per start and per `mill trust`.
- **To change it.** The owner's OK.

### The trust key

`trust` in `config.toml`: `high` (the default when the key is absent) or `limited`. Main's spellings `low` and
`strict` also mean `limited`. Any other value stops the server at startup. Set it with `mill trust high|limited`
(Admin), or edit the file and restart the server.

## 10. Join vs retire: deleted is read under the name lock

- **Decision.** `mill_join_upsert` reads `name.deleted` in the same `SELECT ... FOR UPDATE` that takes the
  name row (card 906 / F195). The book does not set a session isolation level; the mysql default
  (repeatable read) is fine because the locking read is a current read of `deleted`.
- **Why.** A plain re-check of `deleted` after the lock can miss a retire that commits while join waits
  (spin N03). The tables.sql / beta_ddl.sql headers once claimed a read-committed isolation level; nothing
  set one, so that sentence is gone. The check is the locking read.
- **To change it.** A new spin finding plus the owner's OK.

## 11. Transition catalog edges

Allowed edges live in `transition_edge` (seeded to match `transition_enums.ALLOWED_TRANSITIONS`). Card 1111 adds `wake` `error` -> `retry_armed` / `wake_retry` so a webhook failure that arms retry can be written after `missed` -> `error` / `wake_fail`. Existing books get the row from migrate (`_ensure_wake_retry_edge`). No new columns.

Card 1469 logs the un-read a body replace causes: it adds `mail` `handled` -> `unread` / `body_replace`, written once per desk whose opened mark `notify_replaced_readers` clears, on the same connection as that UPDATE so the un-read and its row commit together. Existing books get the row from migrate (`_ensure_mail_body_replace_edge`). No new table or column.

Card 1140 records the wake lease on the wake that rang it (join key `lease:TOKEN`): it adds `wake` `ring` -> `lease_live` / `wake_sent`, `lease_live` -> `cleared` / `clear`, and moves the lease end to `lease_live` -> `done` / `wake_done` and `lease_live` -> `expired` / `wake_expire` (they were `idle` and `expire`; the wake row's own state stays `taken`). Existing books get the new rows from migrate (`_ensure_wake_lease_edges`); the old rows stay, because older transition rows still use them. No new table or column.

Card 1456 logs the 7-day wake roll-up (`mill_push_expire`): it adds `wake` `queued`, `sent`, `missed`, `error` and `retry_armed` -> `expired` / `wake_expire`, written for each untaken wake the roll-up deletes before the delete, in the same SP call. The summary wake it creates is born `none` -> `queued` -> `missed` with edges that already exist. Existing books get the five rows from migrate (`_ensure_wake_rollup_edges`). No new table or column.

Card 1454 drops 37 allowed edges no code writes: the pre-1207 `doing` focus layer, hold peek, wait and expire, the model-only `wake` states, the mail refusals that store no letter, `reply`, `preview`, `note` on a card, and `any` -> `refused` on a score. Only the `transition_edge` rows go. `_drop_unwritten_edges_1454` in `migrate.py` deletes the 37 seed rows after the older seed steps ran, and is safe to repeat. `transition` has no key to `transition_edge`, so history rows on a dropped edge stay and can still be read; only new rows on them are refused. The `tables.sql` comments on `name.trashed` and the `name_no_delete` trigger no longer say purge hard-deletes (purge was removed in card 1241). `tests/server/test_transition_edges_have_writers_1454.py` fails if an allowed edge has no writer or the `tables.sql` seed differs from the enum. It also adds `wake` `retry_armed` -> `taken` / `wake_deliver`: a wake row that armed a retry is taken by `mill_push_take`, which writes that log row with a direct insert, so the edge was written but not allowed. `tests/server/test_retry_armed_taken_1454.py` runs a real retry on a real book and reads the row.

Card 1453 logs a refused second sit and a seat taken with `mill connect --take`: it adds `doing` `connected` -> `connected` / `busy` and `connected` -> `seated` / `superseded`. The child-session list on the old socket moves onto the new sit so `mill connected` still lists those sessions. Existing books get the two rows from migrate (`_ensure_connect_take_edges_1453`). No new table or column.

## 12. Wake ids come from wake's own AUTO_INCREMENT

Card 1113. A wake is written payload first, the same way mail and todo are (#216): `wake.id` is AUTO_INCREMENT, and the activity row takes `LAST_INSERT_ID()`. The old allocator (MAX(id) + 1 under the named lock `mill_wake_alloc`, released before commit) gave two puts the same id when one transaction was still open or read from an older snapshot (1062, so a wake was lost). An error between GET_LOCK and RELEASE_LOCK also left the lock on the session. `fk_wake_activity` is dropped, because the wake row now comes before its activity row; the tables.sql header already says no payload table has an FK to activity. There is no new table. Existing books get the change from migrate (`_ensure_wake_auto_id`), which also moves the counter past every wake id in activity: rollup deletes wake rows but keeps their activity rows, and those ids must never come back.

## 13. mill_mail_delete locks wake rows by primary key (card 1171)

`wake.cause_id` is already filled from the payload id (card 1111). `mill_mail_delete` finds outstanding mail and receipt wakes with `cause IN ('mail','receipt') AND cause_id = p_id AND state <> 'taken'`, using `KEY idx_cause_id (cause, cause_id, state)`. It then locks, writes the `taken` transition, and updates each row only by `PRIMARY (type, id)`. A `FROM wake JOIN JSON_TABLE(...)` can be planned as a PRIMARY scan and take next-key locks on other desks' wake rows; the plan depends on row counts and stats. Existing books get the index from `_ensure_wake_cause_id_idx` (idempotent). No new table or column.
