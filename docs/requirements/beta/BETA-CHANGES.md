# BETA-CHANGES: beta_ddl.sql against main's tables.sql

Main's `tables.sql` is the baseline (owner rule, 2026-10-24): its table names, column names, types and keys stay
unless a row below says why. Allowed reasons: the three rules (composite (type, id) references, nested-set trees,
label rank), the name restore, trust in the procedures, a measured lab result, or an owner decision. Every row is
**proposed, needs the owner**. A diff to `tables.sql` or `beta_ddl.sql` must update this file, or
`docs/requirements/schema-design.md` for a design change (test F160). Design: `docs/requirements/schema-design.md`.

Card 1163 (office human, 2026-11-12): `name` is UNIQUE on `name` alone (`idx_name`), retired and trashed rows included. `idx_type` and `idx_id_type` are gone. The eleven `*_kind` columns are gone. Each foreign key to `name` is a plain id, and a BEFORE INSERT / BEFORE UPDATE trigger requires the type, including `seat.desk_id` (desk) and `seat.focus_label_id` (label). `name_fixed` refuses a type change, and refuses an id change unless `@mill_allow_name_id_change` is 1 (card 1200). It also refuses a retired rename unless the collision step sets `@mill_allow_retired_rename`. `seat.focus_label_id` is the desk's focus list; commands still address it by the desk name. Rows below that describe the 0.8.0 kind columns are the shape this card replaced.

Card 1212 (office human, 2026-11-13): `score_view` is one row per score per viewer desk, a count and a last-seen time. A wall read does not write it. A desk read increments it and does not wake.

Card 1214 (office human, 2026-11-14): a score is one desk and one kpi. `roster_id`, `desk_key`, `value`, `target`, `note`, `better`, and `unit` are gone. `desk_id` is required. The unique key is `(desk_id, kpi)`. `meta` is JSON markup and is not searched. The latest number and remark are the newest `score_point`. `fk_score_desk` is ON UPDATE CASCADE now that `desk_key` is gone. `score_view` is `(score_id, viewer_id)` and references `score`. The score roster triggers are gone. Office rows are not seeded.

Card 1200 (office human, 2026-11-13): every foreign key keeps its ON DELETE rule and gains ON UPDATE CASCADE, including `fk_seat_doing`. `fk_score_desk` does not: `score.desk_id` feeds the stored `desk_key`, and MySQL refuses ON UPDATE CASCADE on that column. `migrations.sql` is the step for a book that already exists. `mill_import_bearer_salts` copies this book's desk `token_hash` values onto an uploaded book, matched by unique desk name.

Header note (card 906 / F195): the tables.sql and beta_ddl.sql headers no longer claim a read-committed isolation level. Join reads `name.deleted` under `FOR UPDATE` (see schema-design.md section 10); nothing sets a session level.

Rows 1-46 (rows 1, 2, 5, 6, 12, 18, 25 and 36 withdrawn; rows 29, 31-34 removed by the owner on 2026-10-26; row 40
is lane A's). `beta_ddl.sql` keeps main's table order, except that seat, the desk kind table, comes right after name
(row 37). There are no new tables: the book has main's 22.

| # | main (table.column / key) | beta | why | status |
|---|---|---|---|---|
| 1 | every `BIGINT UNSIGNED` id and id reference (all tables) | ~~`INT UNSIGNED`~~: same as main, `BIGINT UNSIGNED`; the beta-only tables use it too | withdrawn: the owner decision 2026-10-24, ids stay BIGINT UNSIGNED as on main (sizes below) | withdrawn |
| 2 | `name` keys: PRIMARY (id), UNIQUE `idx_type` (type, name) | ~~adds UNIQUE `idx_type_id` (type, id)~~: same as main | withdrawn: same as main since the kind-table rework (the owner decision 2026-10-24); nothing references (type, id) any more | withdrawn |
| 3 | `member`.fk_member_name, fk_member_desk: `(col) REFERENCES name (id)` | fk_member_name `(name_id, name_kind) REFERENCES name (id, type)` (row 38), fk_member_desk `(desk_id) REFERENCES seat (desk_id)`, same names and ON DELETE rule | kind tables (the owner rule 2026-10-25): a desk column FKs to seat, the desk kind table, which has real desk data; a roster has no data of its own, so roster columns FK to name with a kind check (row 38) | proposed, needs the owner |
| 4 | `activity`.fk_activity_desk, fk_activity_roster: `(col) REFERENCES name (id)` | `(desk_id) REFERENCES seat (desk_id)`, `(roster_id, roster_kind) REFERENCES name (id, type)` (row 38) | kind tables (the owner rule 2026-10-25): a desk column FKs to seat, the desk kind table, which has real desk data; a roster has no data of its own, so roster columns FK to name with a kind check (row 38) | proposed, needs the owner |
| 5 | `label`.fk_label_name: `(name_id) REFERENCES name (id)` | ~~typed composite FK~~: same as main | withdrawn: same as main since the kind-table rework (the owner decision 2026-10-24); label has no kind table on main (open question Q1) | withdrawn |
| 6 | `tree`.fk_tree_name: `(name_id) REFERENCES name (id)` | ~~typed composite FK~~: same as main | withdrawn: same as main since the kind-table rework (the owner decision 2026-10-24); tree has no kind table on main (open question Q1) | withdrawn |
| 7 | `watcher`.fk_watcher_desk: `(desk_id) REFERENCES name (id)` | `(desk_id) REFERENCES seat (desk_id)` | kind tables (the owner rule 2026-10-25): a desk column FKs to seat, the desk kind table, which has real desk data; a roster has no data of its own, so roster columns FK to name with a kind check (row 38) | proposed, needs the owner |
| 8 | `mail`.fk_mail_desk, fk_mail_roster: `(col) REFERENCES name (id)` | `(desk_id) REFERENCES seat (desk_id)`, `(roster_id, roster_kind) REFERENCES name (id, type)` (row 38) | kind tables (the owner rule 2026-10-25): a desk column FKs to seat, the desk kind table, which has real desk data; a roster has no data of its own, so roster columns FK to name with a kind check (row 38) | proposed, needs the owner |
| 9 | `mail_to`.fk_mail_to_desk: `(desk_id) REFERENCES name (id)` | `(desk_id) REFERENCES seat (desk_id)` | kind tables (the owner rule 2026-10-25): a desk column FKs to seat, the desk kind table, which has real desk data; a roster has no data of its own, so roster columns FK to name with a kind check (row 38) | proposed, needs the owner |
| 10 | `tree_read`.fk_tree_read_desk: `(desk_id) REFERENCES name (id)` | `(desk_id) REFERENCES seat (desk_id)`; fk_tree_read_tree `(tree_id, tree_kind) REFERENCES name (id, type)` (row 38) | kind tables (the owner rule 2026-10-25): a desk column FKs to seat, the desk kind table, which has real desk data; a roster has no data of its own, so roster columns FK to name with a kind check (row 38) | proposed, needs the owner |
| 11 | `todo`.fk_todo_roster, fk_todo_updated, fk_todo_creator, fk_todo_assigned: `(col) REFERENCES name (id)` | `(roster_id, roster_kind) REFERENCES name (id, type)` (row 38); updated_id, creator_id, assigned_id `REFERENCES seat (desk_id)` | kind tables (the owner rule 2026-10-25): a desk column FKs to seat, the desk kind table, which has real desk data; a roster has no data of its own, so roster columns FK to name with a kind check (row 38) | proposed, needs the owner |
| 12 | `seat`.fk_seat_desk: `(desk_id) REFERENCES name (id)` | ~~typed composite FK~~: same as main; seat is now the desk kind table (row 37) | withdrawn: same as main since the kind-table rework (the owner decision 2026-10-24) | withdrawn |
| 13 | `doing`.fk_doing_desk, fk_doing_roster: `(col) REFERENCES name (id)` | `(desk_id) REFERENCES seat (desk_id)`, `(roster_id, roster_kind) REFERENCES name (id, type)` (row 38) | kind tables (the owner rule 2026-10-25): a desk column FKs to seat, the desk kind table, which has real desk data; a roster has no data of its own, so roster columns FK to name with a kind check (row 38) | proposed, needs the owner |
| 14 | `hold`.fk_hold_desk: `(desk_id) REFERENCES name (id)` | `(desk_id) REFERENCES seat (desk_id)`; fk_hold_res `(resource_id, resource_kind) REFERENCES name (id, type)` (row 38) | kind tables (the owner rule 2026-10-25): a desk column FKs to seat, the desk kind table, which has real desk data; a roster has no data of its own, so roster columns FK to name with a kind check (row 38) | proposed, needs the owner |
| 15 | `score`.fk_score_roster, fk_score_desk: `(col) REFERENCES name (id)` | `(roster_id, roster_kind) REFERENCES name (id, type)` (row 38), `(desk_id) REFERENCES seat (desk_id)` | kind tables (the owner rule 2026-10-25): a desk column FKs to seat, the desk kind table, which has real desk data; a roster has no data of its own, so roster columns FK to name with a kind check (row 38) | proposed, needs the owner |
| 16 | `score_point`.fk_score_point_desk: `(desk_id) REFERENCES name (id)` | `(desk_id) REFERENCES seat (desk_id)` | kind tables (the owner rule 2026-10-25): a desk column FKs to seat, the desk kind table, which has real desk data; a roster has no data of its own, so roster columns FK to name with a kind check (row 38) | proposed, needs the owner |
| 17 | `human_desk`.fk_human_desk_desk: `(desk_id) REFERENCES name (id)` ON DELETE CASCADE | `(desk_id) REFERENCES seat (desk_id)`, same ON DELETE rule | kind tables (the owner rule 2026-10-25): a desk column FKs to seat, the desk kind table, which has real desk data; a roster has no data of its own, so roster columns FK to name with a kind check (row 38) | proposed, needs the owner |
| 18 | `human_member`.fk_human_member_name: `(name_id) REFERENCES name (id)` ON DELETE CASCADE | ~~`(name_id) REFERENCES roster (id)`~~: same as main | withdrawn with row 36 (the owner rule 2026-10-25): a roster has no kind table | withdrawn |
| 19 | `push_queue`.fk_push_queue_desk: `(desk_id) REFERENCES name (id)` | `(desk_id) REFERENCES seat (desk_id)` | kind tables (the owner rule 2026-10-25): a desk column FKs to seat, the desk kind table, which has real desk data; a roster has no data of its own, so roster columns FK to name with a kind check (row 38) | proposed, needs the owner |
| 20 | `activity.desk_id` NOT NULL | NULL allowed (NULL = the office itself) | forced by the desk FK to seat (desk_id): main's system-score activity rows store roster id 2 (Admin) in desk_id, and a roster is not a seat | proposed, needs the owner |
| 21 | `score.desk_id` NOT NULL; UNIQUE `idx_score_who` (roster_id, desk_id, kpi) | desk_id NULL allowed; generated `desk_key` = IFNULL(desk_id, 0); UNIQUE `idx_score_who` (roster_id, desk_key, kpi) | forced by the desk FK to seat (system scores used roster id 2 as their desk); desk_key keeps one office row per kpi | proposed, needs the owner |
| 22 | system score seed rows: desk_id = 2 | desk_id = NULL | same reason as the row above | proposed, needs the owner |
| 23 | trigger `name_no_delete` text names mill_name_delete | text names sp_name_retire (same behavior) | name restore: retire is sp_name_retire | proposed, needs the owner |
| 24 | (none) | trigger `name_fixed`: type and id are fixed; a retired name is not renamed | name restore (the owner decision 2026-10-24); admin.md section 4 | proposed, needs the owner |
| 25 | (none) | ~~table `name_event` (append-only name history) + 2 seed rows + triggers `name_event_fixed`, `name_event_kept`~~ | withdrawn: the owner decision 2026-10-24, no name history (see Names below) | withdrawn |
| 26 | `label` comment: 'Gaps stay. Never renumber.' | ordinals with a periodic renumber routine (sp_label_renumber), 0 and 65535 kept | the owner rule (label rank with periodic renumber) | proposed, needs the owner |
| 27 | `push_queue` comment: 30-day delete | 7-day delete (the purge procedure follows) | the owner decision: push retention 7 days | proposed, needs the owner |
| 28 | (none) | `todo.done_when` VARCHAR(1000) NULL | the owner decision: acceptance line on a card (lab gaps, RESULTS.md line 172) | proposed, needs the owner |
| 29 | (none) | ~~table `todo_event` (status history, evidence on ship/done)~~ | removed: the owner (2026-10-26), doing rows are the card's history (row 42) | removed |
| 30 | `doing` keys | adds UNIQUE `idx_id_desk` (id, desk_id) | target of `seat.fk_seat_doing` (row 43): the focus pointer stays on the desk's own row | approved by the owner (2026-10-26) |
| 31 | (none) | ~~table `doing_now` (the desk's current doing)~~ | removed: the owner (2026-10-26), folded into `seat.doing_id` (row 43) | removed |
| 32 | (none) | ~~tables `vote`, `vote_option`, `vote_cast` + triggers `vote_cast_open`, `vote_cast_change`~~ | removed: the owner (2026-10-26), votes stay letters for now (a GO cannot be edited); design later | removed |
| 33 | (none) | ~~table `glance_cache` (relaxed tier, 30 s)~~ | removed: the owner (2026-10-26), the glance is computed live; the reply keeps the keys the client reads (`at`, `letters_1d`, `card_moves_1d`, `doings_1d`, `holds_1d`, `points_1d`); `open_votes` is gone; no office-wide unread | removed |
| 34 | (none) | ~~table `sp_deploy` (SP version stamp)~~ | removed: the owner (2026-10-26) | removed |
| 35 | header comment | adds the BETA blocks: three rules, names, kind tables, trust, ids | documentation of the rows above | proposed, needs the owner |
| 36 | (none) | ~~table `roster` (id = name.id, FK to `name (id)`) + seed rows 1 (Office), 2 (Admin), written by `b_name_mint`~~ | withdrawn: the owner rule (2026-10-25), a name kind gets its own table only if the thing has its own data; a roster has none, so the eight roster columns keep main's FK to `name (id)` (F167) | withdrawn |
| 37 | table order: `seat` after `todo` | `seat` right after `name` (the desk kind table first) | kind tables: the desk columns of member, activity, mail and the rest FK to seat (desk_id), so seat is created before them | proposed, needs the owner |
| 38 | `name` keys; the eleven single-kind name references (member.name_id, human_member.name_id; roster_id on activity, mail, todo, doing, score; tree.name_id, tree_read.tree_id; label.name_id; hold.resource_id): `(col) REFERENCES name (id)` | `name` adds UNIQUE `idx_id_type` (id, type); each of the eleven tables adds a `<x>_kind` ENUM('desk','roster','label','tree','res') NOT NULL with DEFAULT and CHECK pinned to its kind, and its FK is `(col, <x>_kind) REFERENCES name (id, type)`, same constraint name and ON DELETE rule (human_member CASCADE, the rest RESTRICT); `seat.desk_id` stays `(desk_id) REFERENCES name (id)` | the owner's review (2026-10-25): the database refuses a wrong-kind name id (F168); UNIQUE only because MySQL 8.4 needs a unique key as an FK target (id is already the PK) | approved by the owner |
| 39 | keys covering the FKs (1de63ea had 23 indexes MySQL created for FKs, not declared in the DDL) | folded: member PRIMARY (name_id, desk_id) -> (name_id, name_kind, desk_id); activity idx_roster (roster_id, type, updated) -> (roster_id, roster_kind, type, updated); label idx_label_ord (name_id, ord, created) -> (name_id, name_kind, ord, created); tree PRIMARY (name_id, type, id) -> (name_id, name_kind, type, id); mail idx_mail_roster (roster_id) -> (roster_id, roster_kind); tree_read idx_tree (tree_id) -> (tree_id, tree_kind); todo idx_roster (roster_id, status, updated) -> (roster_id, roster_kind, status, updated); hold UNIQUE idx_hold (resource_id) -> (resource_id, resource_kind); score UNIQUE idx_score_who (roster_id, desk_key, kpi) -> (roster_id, roster_kind, desk_key, kpi); human_member idx_role (name_id, human_id) -> (name_id, name_kind, human_id). Declared: todo idx_updated (updated_id), idx_creator (creator_id), idx_assigned (assigned_id); doing idx_roster (roster_id, roster_kind); hold idx_desk (desk_id); score idx_desk (desk_id). (The keys of the removed tables went with them; rows 42-43 add doing idx_peer and seat idx_doing.) | owner rule: no implicit indexes beyond PK/UNIQUE (2026-10-25); a kind column is constant, so a PRIMARY or UNIQUE key extended by it keeps the same uniqueness; an FK that leads a PRIMARY or UNIQUE key needs no idx_* | approved by the owner |
| 40 | `agent_coord/server/sql/tables.sql` is main's 22 tables | `tables.sql` is this DDL (0.8.0 lane A): same tables, columns, keys, FKs and triggers; comments say 0.8.0 for BETA and the header names all 22 tables. A main book moves in place with `migrate_080.sql` (F170, F180); `mill_activity_put` takes the act in place of the weight (callers pass act literals; lane B and C refine them) | the release ships the reviewed schema; a fresh install and a migrated book are the same (information_schema) | lane A, PR into release/0.8.0 |
| 41 | `activity` (no such column) | `act` ENUM (the act list below) NOT NULL DEFAULT 'create': the item's latest move; `desk_id` is who made it. `mill_activity_put` takes the act in place of the weight | the owner (2026-10-26): "who did what, when" with no join; one byte a row | approved by the owner (2026-10-26) |
| 42 | `doing`: an entry per --doing text; card history in `todo_event`; hold history none | `doing.act` (the same list as `activity.act`), `doing.peer_id` (FK `fk_doing_peer` to seat (desk_id), RESTRICT, `idx_peer`), `doing.evidence` VARCHAR(2000) NULL utf8mb4 (move rows only; CHECK/`chk_doing_evidence` so focus/clear/finish keep it NULL), `idx_on` (on_type, on_id) -> (on_type, on_id, id). Every card status or volunteer change and every hold take and drop appends a move row by the acting desk on that item; a focus row is the desk's own --doing text. `doing.text` stays VARCHAR(512) for focus; ship/done evidence lives in `doing.evidence` (EVIDENCE_MAX 2000, same as today's `todo.evidence`) | the owner (2026-10-26 ~2:33 AM PDT): doing is the history, so no `todo_event` and no `hold_event`; peer_id because `waiting_*` means "blocked on", and a move's second desk is not that; (on_type, on_id, id) reads an item's moves in order with no filesort; a separate nullable evidence column (not a widened text) after first leaning toward widening text | approved by the owner (2026-10-26) |
| 43 | (none; was `doing_now`) | `seat.doing_id` BIGINT UNSIGNED NULL, `idx_doing` (doing_id, desk_id), `fk_seat_doing` (doing_id, desk_id) REFERENCES doing (id, desk_id) ON DELETE RESTRICT, added after `doing` (the two reference each other). It names the desk's newest focus row (act focus or clear), never a move row | the owner (2026-10-26): seat already has one row per desk and every doing write already updates it, so no new table | approved by the owner (2026-10-26) |
| 44 | `activity` keys | adds `idx_updated` (updated) | the owner (2026-10-26): the Wall's newest list is a reverse index read, not a sort of the whole table (lab: over 100x faster; schema-lab act-vs-join.md) | approved by the owner (2026-10-26) |
| 45 | `activity.weight` INT, `activity.n` SMALLINT | dropped (and `MILL_WEIGHT`, once no caller is left) | the owner (2026-10-26): both approximated token use; per-command reply bytes measure it, and `activity.bytes` stays as an item's read cost. Timeline buckets count items touched | approved by the owner (2026-10-26) |
| 46 | `todo.evidence` VARCHAR(2000) | dropped; a card's evidence is `doing.evidence` on its ship or done move row (byte-equal on migrate; EVIDENCE_MAX 2000). Superseded by card 1207 (1207b): `todo.meta.evidence`, no cap | the owner (2026-10-26): doing is the card's history (row 42) | approved by the owner (2026-10-26) |
| 47 | trigger `name_no_delete` always refuses DELETE; no `name.trashed` | `name.trashed` DATETIME(6) NULL; trigger allows DELETE only when `@mill_allow_name_hard_delete=1` and type in (roster,label,tree); `sp_name_trash` / `_restore` / `_purge`; acts delete/restore/purge on doing+activity | card 879 (the owner 2026-10-30): Jira-style trash + purge; retire stays archive | proposed, needs the owner |

## Names (the owner decision 2026-10-24)

`name` exists only so names cannot confuse or mislead agents or humans. No name history (row 25 withdrawn). Deletion
is hard: Admin retire, the name stays reserved while retired, and reclaim restores the same id. A rename is a plain
update of `name.name`, and related records follow through the id. UNIQUE (type, name) prevents duplicates. A desk may
rename itself. **No hold on a renamed-away name, for any type** (names belong to agents, not humans): the old string
is free for a new mint at once.

## Kind tables (the owner rule 2026-10-25)

**A name kind gets its own table only if the thing has its own data; otherwise references go to `name`, kind-checked.** A name
is not a first-class object, just an isolated column managed in `name`. seat (desk_id, UNIQUE as on main) has real
desk data (token, wake, connect stamps), so it is the desk kind table: it links to `name (id)` with one FK (kind id =
name.id), and every desk column FKs to seat (desk_id), so a desk column cannot hold a roster id. A roster, label, tree
or res has no data of its own (a roster's desk count is `name.n`, as on main), so none of them has a kind table.
Their eleven columns are kind-checked instead (row 38, the owner's review 2026-10-25): the seven roster columns
(member.name_id, activity, mail, todo, doing, score roster_id, human_member.name_id) and label.name_id,
tree.name_id, tree_read.tree_id, hold.resource_id each sit next to a plain `<x>_kind` ENUM pinned by DEFAULT and
CHECK, and the FK is `(col, <x>_kind) REFERENCES name (id, type)`, against `name`'s UNIQUE `idx_id_type` (id, type).
A wrong-kind name id is refused by the database (F168). Every column keeps holding the name id, so no id changes and
no join changes, and a writer that leaves the kind column out gets its DEFAULT (no procedure changes). The older
typed composite FKs to `name (type, id)` (33 at dbef70f, 32 once `name_event` went) and the generated `t_*` columns
stay gone. f316ac0f (2026-10-24) had a `roster` kind table; the owner
dropped it on 2026-10-25 (row 36).

| measure (fresh book, information_schema) | main `tables.sql` (943b3c2) | dbef70f (before) | PR #199 head (5d350b9) | f316ac0f (roster table) | no roster table (a1cda5f) | kind-checked (1de63ea) | explicit indexes (dadd30c) | no new tables (now) |
|---|---|---|---|---|---|---|---|---|
| tables | 22 | 30 | 31 (with `office_setting`) | 30 (name_event out, roster in) | 29 (roster out) | 29 | 29 | 22 |
| FKs, all | 35 | 48 | 49 | 47 | 46 | 46 | 46 | 37 |
| FKs to `name` | 27 | 34 (33 typed (type, id) + name_event.name_id) | 35 | 6 (seat, roster; label, tree, tree_read, hold) | 13 (seat; 8 roster columns; label, tree, tree_read, hold) | 13 (seat plain; 12 kind-checked) | 13 | 12 (seat plain; 11 kind-checked) |
| FKs to `seat (desk_id)` / `roster (id)` | 0 / 0 | 0 / 0 | 0 / 0 | 19 / 8 | 19 / 0 | 19 / 0 | 19 / 0 | 16 / 0 |
| indexes, all (incl. PRIMARY) | 68 | 115 | 117 | 89 | 88 | 100 | 89 | 73 |
| secondary indexes | 46 | 85 | 86 | 59 | 59 | 71 | 60 | 51 |
| indexes MySQL adds for an FK (named fk_*) | 6 | 36 | 37 | 12 | 12 | 23 | 0 | 0 |
| kind columns (`*_kind`) / CHECK constraints | | | | | 0 / 7 | 12 / 19 | 12 / 19 | 11 / 11 |
| generated `t_*` columns | 0 | 30 | 31 | 0 | 0 | 0 | 0 | 0 |
| id columns BIGINT / INT UNSIGNED | 49 / 0 | | 1 / 66 | 64 / 0 (row 1 withdrawn) | 63 / 0 | 63 / 0 | 63 / 0 | 51 / 0 |

Indexes at dadd30c (row 39): 89, one more than a1cda5f (`name.idx_id_type`), and none of them implicit. At 1de63ea MySQL
created 23 indexes for FKs (not declared in the DDL): 12 already at a1cda5f on desk and other FKs, and 11 for the new
composite FKs. Row 39 folds each kind column into the PRIMARY, UNIQUE or idx_* key that leads with its column (9
keys plus 2 PRIMARY keys) and declares an idx_* key for the 12 FKs no key covered (test F169).

Reads on a folded key (measured with EXPLAIN on a fresh MySQL 8.4 book): the kind
column now sits right after the referenced column, and MySQL does not read a CHECK as a constant. A read that
filters only the column uses the first key part, so `label` by `ord` sorts with a filesort, and the score, member
and tree key lookups become a lookup on the first column instead of the whole key. Adding `AND <x>_kind = '<kind>'`
to the read restores the full key (no filesort; const lookups). Procedures ported onto this schema add that
predicate to reads on these keys.

Id width, measured on a throwaway book (MySQL 8.4, 200,000 letters: `mail`, `mail_to` and `activity` rows each,
data + index after ANALYZE): BIGINT ids 102.3 MB, the same as main to the tenth; INT ids 81.2 MB (21% less).
The owner kept BIGINT (row 1 withdrawn).

Scope: only single-kind columns moved (a desk column always holds a desk, a roster column a roster). Every
multi-kind (type, id) composite reference (label, tree, watcher, doing.on_* / waiting_*, activity) is unchanged.

### Open questions for the owner

- Q1 and Q2 are answered by the rule above (2026-10-25): no kind table for label, tree, res or roster, and
  `name.n` stays on `name`. Since the owner's review (row 38) the database also stops a wrong-kind id in those
  eleven columns (F168).
- Q3. Typing at the kind table: `seat.desk_id` FKs to `name (id)`, so only the minting procedure makes
  sure a seat row is a desk name (the app user is EXECUTE-only). The database could
  check it too with the row 38 pattern (`name.idx_id_type` is already there, so the cost is a `desk_kind`
  column and CHECK on seat, folded into its UNIQUE `idx_desk`), or a BEFORE INSERT trigger. Not done: the owner
  kept `seat.desk_id` a plain FK (2026-10-25).

### Drop when ported (main's guards the kind-checked FKs make redundant)

Main lacks row 38, so main's procedures stay as they are. When they are ported onto this schema, these by-id kind
checks can become the constant they confirm. Office (id 1) is never retired, and `roster_id` is kind-checked by
fk_*_roster, so `SELECT id FROM name WHERE id = 1 AND type = 'roster'` can only return 1:

- `agent_coord/server/sql/sp_activity.sql:226` (Office by id, also `AND deleted IS NULL`; fk_activity_roster)
- `agent_coord/server/sql/sp_score.sql:93`, `:529`, `:636` (Office by id; fk_score_roster)

These stay: name lookups within a kind (`mill_roster_id`, the mint, rename, retire and reclaim selects), the
desk-or-roster routing in `sp_mail.sql:28`, `:74`, `:149` (mail_to recipients and add/remove WHO are not among the
twelve columns), and read filters and sorts (`sp_activity.sql:92`, `sp_tree.sql:404`, `sp_score.sql:367-415`).
`beta_sp.sql` has no such guard: its `name` selects are lookups by name within a kind, plus the Admin row lock in
`sp_admin_set`.

## Main tables with no change beyond rows 3-19 and 38 (kind-table FKs, kind-checked name FKs)

name (rows 23-24 triggers, row 38 key), member, activity (rows 20, 41, 44, 45), label (row 26 is a comment), tree,
watcher, mail, mail_to, tree_read, todo (rows 28, 46), seat (rows 37, 43), doing (rows 30, 42), hold, score (rows 21-22), score_point,
score_evidence, human, human_desk, human_member, push_queue (row 27 is a comment).

Unchanged entirely: `mill_invite`, `mill_invite_join` (no id columns, no reference to name). See finding F1.

## Not in any book yet

(none) Lane C of 0.8.0 defines `uc_a6_glance` in `agent_coord/server/sql/sp_glance.sql`, listed in
`apply_order.txt`. A book without that procedure still refuses with "glance: the glance is not installed"
(test `test_glance_refuses_when_the_read_is_missing`). Test F166 fails if the client calls a procedure
that is neither defined in a book nor listed here.

## The act list (activity.act and doing.act)

One list, the only source: `activity.act` and `doing.act` are this ENUM in this order (test F173). One byte a row.
A value is the CLI command a desk types to repeat the move where one exists. "Folds to" is what the move does to
the item, so reading an item's move rows in id order (`idx_on`) rebuilds `todo.status`, the volunteer
(`todo.assigned_id`) and `hold.desk_id` (test F175). Move rows are by the acting desk; `peer_id` is the second desk.

| act | the move | folds to |
|---|---|---|
| `create` | a card was filed (`mill todo`, open), a score defined, or another item's first row | card: open, no volunteer |
| `send` | a letter was sent (`mill send`) | activity only |
| `reply` | a letter was sent under another (`mill reply`) | activity only |
| `note` | a card's or a letter's body changed with no move (`mill replace-body`, or `mill todo ROSTER NEED --eta/--started/--progress/--done-when`) | activity only; no doing row |
| `park` | a card was filed parked (status parked at create); no command parks a filed card | card: parked |
| `claim` | a desk became the volunteer (`mill claim`, a take-over too; peer = the previous volunteer) | card: claimed, volunteer = desk |
| `unclaim` | the volunteer let go (`mill unclaim`) | card: open, no volunteer |
| `assign` | another desk named the volunteer (`mill assign`; peer = the new volunteer) | card: claimed, volunteer = peer |
| `unpark` | a parked card was opened (`mill unpark`) | card: open |
| `ship` | `mill pass` (evidence = the evidence) | card: shipped |
| `done` | `mill pass --done` (evidence = the evidence, or the ship's) | card: done |
| `back` | `mill pass --back` | card: done to shipped; shipped to claimed with a volunteer, open without |
| `hold` | a desk took a free hold (`mill hold`); a refresh writes no row | hold: desk_id = desk |
| `drop` | a hold was released (`mill drop`; reset or retire freeing it, by the acting desk) | hold: desk_id NULL |
| `focus` | a desk's own `--doing` text (on an item, or a join text) | the desk's focus (`seat.doing_id`) |
| `clear` | the desk's focus was emptied (clock-out, reset, retire, a join with no text) | the desk's focus (`seat.doing_id`) |
| `finish` | a row from before 0.8.0 that ended an entry on its item (the migration only; no writer) | nothing |
| `score` | a score value, point or definition written (`mill score`, the server's ticks) | activity only |
| `retire` | the item was retired (`mill retire`) | activity.deleted set |
| `reclaim` | the item came back (`mill reclaim`) | activity.deleted cleared |
| `remove` | the item was removed (`mill remove`) | activity.deleted set |
| `delete` | a roster/label/tree was trashed (`mill delete`; card 879) | name.trashed set |
| `restore` | a trashed name came back (`mill restore`; card 879) | name.trashed cleared |
| `purge` | a trashed unreferenced name was hard-deleted (`mill purge`; card 879) | name row removed |
| `rename` | a card's need was renamed (`mill rename todo`); evidence holds old, new, why | activity only; card id and status unchanged |
| `ring` | a wake/push was queued for a desk (card 1022) | activity only; wake payload holds cause/state |
| `task` | a desk's task-wrapper run was born (`tw.event` start; card 970); never a focus or clear | the task's transition rows; not `seat.doing_id` |
| `replace` | a letter's or a card's text was replaced (mill_body_replace; the replace-body command is card 1125); the old text is an `activity_history` row | activity only; no doing row |

Not in the list: `open` and `mark` (opening a letter writes no move: `mail_to.opened` keeps the first open and
activity is not bumped), `status` and `pass` (a pass is ship, done or back), `cast` and `close` (no votes).

Focus rows and move rows (test F174): `seat.doing_id` is the desk's newest focus row (focus or clear), never a
move row. An entry ends at the desk's next focus row (newer, or cleared), or when that desk ships, passes done or
drops the entry's own item (the move row replaces main's empty finish row). No other move ends it: a card move by
another desk, a step back, a re-take. A move with `--doing` writes two rows, the move and then the focus. Connect,
touch, socket and LAN heartbeats write no doing row and leave activity alone.

Card 1207 (0.8.15): `--doing`, `--waiting-on`, focus, clear and finish rows, `seat.doing_id` and `doing.act` are gone; the rows above are history. See card 1207 below.

## Dropped from the beta plan (the owner, 2026-10-26)

- A roster vote with database guards (one cast per member, the member check, the deadline, close and outcome):
  votes stay letters, which cannot be edited.
- `todo_event` as its own table: a card's moves are doing rows.
- `hold_event`: a hold's takes and drops are doing rows.
- The 30 s `glance_cache`: the glance is computed live.
- `activity.weight` and `activity.n`: per-command reply bytes measure token use.
- `sp_deploy`.

## Reverted to main in this push (were in beta_ddl.sql at 9ab69e3)

- Design B's split and renames: `desk`, `room` (the fold), `room_member` (left_at), `grp`, `grp_member`,
  `letter` / `letter_to` (back to `mail` / `mail_to`, `asked` instead of kind named/copied), `card` / `card_event`
  (back to `todo`; history kept as the smaller `todo_event`, itself dropped on 2026-10-26, without the status composite FK and the claimed_at
  CHECKs), `tree` + `tree_node` (back to main's one `tree`), `label_name` (a label is a name row again),
  `resource` (a resource is a name row again), `hold` "no row = free" + `hold_event` (back to main's hold),
  `doing` on_kind/wait_kind (back to main's on_type/waiting_*), `push` (back to `push_queue`), the `activity`
  sequence timeline (back to main's (type, id) activity), `decision` names (then `vote`, `vote_option`, `vote_cast`; dropped on 2026-10-26).
- Restored main tables beta had dropped: `watcher`, `tree_read`.
- Dropped beta triggers: letter sender is a current member, letter room fixed, Office stays, room_member no delete,
  thread letter in its room. Those guards move into the procedures (trust-in-SP).
- `mill_invite.created_by` back to main's VARCHAR (see F1).

## beta_sp.sql in this push

- No `name_event`: mint, rename, retire and reclaim change the `name` row only (`b_name_event` is dropped).
- `b_name_mint` writes only the `name` row for a roster (no `roster` table, row 36).
- Trust has no table: `b_trust()` installs as `RETURN 'high'` and the server re-creates it from `config.toml`
  (schema-design.md section 9). `cmd_trust` shows `b_trust()` to any seated desk; a set is guarded there (Admin, high
  or limited) and answers the level, and the server writes `config.toml` and re-creates the function.
- Every id parameter and variable is `BIGINT UNSIGNED`.

## Suggested requirement edits, needs the owner

admin.md is owned by the office human; Builder does not edit it. Suggested line, after the **Trust:** paragraph at
the top of admin.md:

- "Trust is stored in the server's `config.toml` (`trust = high|limited`). The server copies it into the SQL
  function `b_trust()` at startup and after `mill trust`; a hand edit of the file takes effect at the next restart.
  Procedures read `b_trust()` and never take trust as an argument."

## Findings (not applied; for the owner)

- F1. `mill_invite.created_by` and `mill_invite_join.party_id` store desk names as strings (or 'wall' / 'door'),
  against "no other table stores a name string". Proposal: a desk name id plus a party kind. Not applied.
- F2. On main, `mill_name_rename` / `_delete` / `_reclaim` have no Admin check in SQL (it is in `admin/catalog.py`),
  and `mill_label_put` mints a label with no trust check (it is in `rpc._h_label`). Beta puts both in the procedure.
- F3. Withdrawn: trust in config.toml is main's design and stays (owner review, PR #199). Beta keeps it there;
  the server re-creates `b_trust()` from it at startup and on `mill trust` (schema-design.md section 9).
- F4. Main writes roster id 2 (Admin) into desk columns (system score rows and their activity rows). Under typed FKs
  that is refused; beta uses NULL. Any main procedure that writes 2 as a desk must change.
- F5. Lab bad states that main permits and this baseline keeps (not applied, need a decision): a mail reaching or
  sent by a non-member (P4/P17), two read states (`tree_read` and `mail_to.opened`, P1), holds with no card link
  (H6). RESULTS.md lines 64-88 and 115.

## card 1022 (owner 2026-11-01)

| # | Was | Now | Why | Status |
|---|-----|-----|-----|--------|
| 1022a | `push_queue` stand-alone queue; delete on hand-back | `wake` activity kind table (fold); hand-back marks `taken` + `transition` row; 7-day rollup to `cause=expired` | instrument-score / transition table under 1001; owner fold decision | accepted |
| 1022b | 22 tables | 24 tables (`wake` + `transition` + `transition_edge`; `push_queue` gone) | card 1022 | accepted |
| 1022c | `activity.act` without `ring` | `activity.act` / `doing.act` gain `ring`; label/tree/watcher type gain `wake` | wake activity rows | accepted |

## card 970 (step 3)

| # | Was | Now | Why | Status |
|---|-----|-----|-----|--------|
| 970a | `activity.act` / `doing.act` end at `ring` | both gain `task` (appended; existing books via `migrate_970_task.sql`) | task-wrapper birth rows, kept apart from focus/clear | proposed |

## card 1098 (compress two-state cycles)

| # | Was | Now | Why | Status |
|---|-----|-----|-----|--------|
| 1098a | `transition` rows are one per flip | `transition.n INT UNSIGNED NOT NULL DEFAULT 1` counts compressed two-state cycles (odd=at to_state, even=at from_state); office `transition_mode`/`transition_pairs` choose compress vs capture | card 1098 instrumentation; sit/unsit middle timings are wake-interrupt artifacts | proposed |

Items 3 (tw score transitions on start/finish/fail) and 4 (required receipt / `--receipt`) need no DDL: score/transition tables and `mail_to.receipt` already exist.

## card 1133 (body history; schema part of card 1125)

| # | Was | Now | Why | Status |
|---|-----|-----|-----|--------|
| 1133a | 24 tables | 25 tables: `activity_history` (type mail or todo, activity_id, old_body full text, old_updated, old_updater_id, replaced_at, replaced_by); UNIQUE (type, activity_id, old_updated); FK (type, activity_id) to activity CASCADE, desk FKs to seat RESTRICT | a replace keeps the old text; full text, not a diff, so the write is one atomic row; the UNIQUE key refuses a second edit made from the same text; a replace with the same text refuses body:unchanged (replace did nothing: the text is the same); `mill_body_history` lists newest first, order `oldest` on request | proposed |
| 1133b | `mail.body` only | `mail.body_updated`, `mail.body_updater_id` (FK seat RESTRICT); NULL = never edited | the stamp a replace checks (body:stale) | proposed |
| 1133c | `todo.body` is one JSON document (slug, detail, progress, eta_at, started_at, aliases) | `todo.body` is the card text (the old detail); `todo.meta` JSON holds the rest; `todo.body_updated`, `todo.body_updater_id`; card state stays in status/assigned_id/claimed_at, its history in doing | the text can be replaced and kept apart from what the server keeps on a card; `migrate_1133_history.sql` splits existing cards (idempotent) | proposed |
| 1133d | `activity.act` / `doing.act` end at `task` | both gain `replace` (appended; existing books via `migrate_1133_history.sql`) | the timeline row of a replace (`mill_body_replace`) | proposed |

## card 1153 (Wall PRIORITIES tab: re-rank stamp)

| # | Was | Now | Why | Status |
|---|-----|-----|-----|--------|
| 1153a | `label` has `created` only; a re-rank (`mill label ... --ord N`) changes `ord` and writes no stamp and no transition row | `label.updated DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)`; `mill_label_put` moves it when `ord` changes to a new value, not on the same ord or a NULL ord; an existing book adds the column with `updated = created` (`_ensure_label_updated`, idempotent) | the PRIORITIES tab shows when a rank was last set (`GET /api/v1/labels` row `updated`); no other stamp in the book holds it | proposed (needs the owner's review) |

## card 1171 (mail-delete wake lock scope)

| # | Was | Now | Why | Status |
|---|-----|-----|-----|--------|
| 1171a | `wake` has no key on (cause, cause_id); `mill_mail_delete` finds wakes by extracting `payload.id` and then `JOIN JSON_TABLE` back to `wake` | `KEY idx_cause_id (cause, cause_id, state)`; the proc finds by `cause`/`cause_id` and locks, copies, and updates each row by primary key only | the JSON_TABLE join can scan `wake` PRIMARY and lock other desks' rows (the plan depends on row counts and stats); card 1171 | proposed |


## card 1207 (doing is only tw runs)

The owner (2026-11-13): doing holds what a desk is doing, not item history. Transition (card 1022) is the history of card and hold moves, a card rename and a name's trash, restore or purge. Then (2026-11-13, 0.8.15) doing became only tw runs: `--doing`, `--waiting-on`, focus, clear and finish rows, and `seat.doing_id` are gone. Rows 42, 43, 46 and 47 change as below.

| # | Was | Now | Why | Status |
|---|-----|-----|-----|--------|
| 1207a | every card status or volunteer change and every hold take or drop appends a doing move row (`mill_doing_move`); the transition row is written beside it | no doing move row; `mill_doing_move` is gone. The transition row is the record: card moves T1-T13 (Python emitters, plus `emit_assign` for T5, which had no emitter; retire T12 and reclaim T13 in `mill_todo_retire` / `_reclaim`), hold moves H1-H5 (Python emitters; a reset and a desk retire write H4/H5 in SQL, `mill_hold_free_transition`). `mill_doing_end` reads the desk's `pass_ship`, `pass_done` and `hold_drop` transition rows. The card trail (`mill_doing_history` on=ITEM) returns the item's transition rows with `act` mapped from the reason and `src` = `transition` | the owner: "transition already records it, so the copy in doing can just go" | approved by the owner (2026-11-13) |
| 1207b | ship/done evidence in `doing.evidence` VARCHAR(2000) on the move row, CHECK `chk_doing_evidence`; EVIDENCE_MAX 2000 in the server, client and `mill_doing_move` | `todo.meta.evidence`, a string key in the existing `todo.meta` JSON column, no length cap anywhere (the server's `max_allowed_packet` is the only ceiling). A ship or done sets it (the newest wins), a step back removes it, a rename keeps it. `MILL_TODO_EVIDENCE(meta)` reads it; `MILL_TODO_DOC` and `MILL_BODY_META` leave it out of the card document. `doing.evidence` and `chk_doing_evidence` are dropped | the owner: "meta.evidence"; "dont cap a json field" | approved by the owner (2026-11-13) |
| 1207c | `mill_todo_rename` writes a doing timeline row (evidence JSON old, new, why); `sp_name_trash` / `_restore` / `_purge` write doing rows act delete/restore/purge with their activity rows | rename writes transition T16 (`todo` any -> same, reason `rename`); the old slug stays in `meta.aliases`. A name's trash, restore or purge writes no row: a name is not an activity and focus rows are gone, so there is no anchor (`mill_doing_anchor` is dropped) | the owner: those rows "leave doing too"; name delete/restore/purge must not anchor on focus rows | approved by the owner (2026-11-13) |
| 1207d | `doing` = type, id, created, desk_id, roster_id, text, on_type, on_id, waiting_type, waiting_id, waiting_why, act, peer_id; `seat.doing_id` (FK `fk_seat_doing`, `idx_doing`); every desk command takes `--doing TEXT [--waiting-on WHAT]` and writes a focus row; finish, clear and supersede derive the end | `doing` = type, id, created, desk_id, roster_id, text (PK (type, id), UNIQUE `idx_id`, `idx_desk_created`, `idx_roster`, `fk_doing_desk`, `fk_doing_roster`). One row per tw run, written only by `mill_doing_task`; a run's state is its transitions (tw_start .. tw_finished / tw_failed / tw_stale / clear). `seat.doing_id`, `fk_seat_doing`, `idx_doing`, `fk_doing_peer`, `idx_peer`, `idx_on`, `idx_id_desk` and the seven columns are dropped. `--doing` and `--waiting-on` are gone from every command (a body carrying `doing` or `waiting_on` is refused); `mill_doing_put`, `_finish`, `mill_doing_end`, `_cleared` are gone. A reset, retire or clock-out ends live runs as cleared (Tsk7) | the owner: "todo should only do todo, mail, mail, hold, hold... doing only does doing" | approved by the owner (2026-11-13) |
| 1207e | (migration) | `apply_1207`: adds edge T16; copies each card's newest ship/done evidence into `todo.meta.evidence`; writes a transition row for every move row that has none (a claim row whose peer is another desk is a `take_over`; `doing.created` goes to UTC per row from the session zone, and a zone that cannot convert stops the run before any change); deletes the move rows and the name timeline rows (counted, not kept); copies a tw run's card (`on_id`) into its `tw_start` meta.card where tw had not; moves connect rows to their own anchor; clears `seat.doing_id`; deletes every non-task doing row with its watchers (and its activity row when no transition names it), except a row a tree node names, which stays with its node and gets one `cleared` row (meta.cause `migrate_1207`); then drops `doing.evidence` and its check, `seat.doing_id` with its FK and index, and the doing FK, indexes and seven columns. Idempotent | alpha: no back-compat; the owner GO 2026-11-13 | approved by the owner (2026-11-13) |

Data no longer kept: a rename's `why` text (transition meta holds no text); evidence of older ship/done steps (meta keeps the newest); name trash, restore and purge timeline rows; every focus, clear and finish row with its text, item link and `waiting_*` blocked-on; `doing.peer_id`; a tw run's `on_*` other than a todo card (the card id rides tw_start meta.card).

## card 1223 (part B: a tw run's forwarded mill calls)

| # | Was | Now | Why | Status |
|---|-----|-----|-----|--------|
| 1223a | `transition_edge` has no doing edge for a mill call a run's descendant makes | two seed rows, `('doing','active','active','tw_call')` and `('doing','waiting','waiting','tw_call')` (Tsk9); existing books via `migrate._ensure_tw_call_edges` (INSERT IGNORE) | one same-state row per forwarded call on the run's doing row (meta `watch_id`, `verb`, `ok`, `err`), read by `mill connected --run` | proposed |

No table, column or index changes. The parent-link column on the doing row waits on card 1207.

## card 1276 (reply keeps the body stamp it read)

| # | Was | Now | Why | Status |
|---|-----|-----|-----|--------|
| 1276a | a reply stores only the tree edge (`parent_id`); after `mill_body_replace` the reply still shows the new text | `mail.read_stamp DATETIME(6) NULL` after `body_updater_id`. `rpc._h_send` reads the stamp from the parent letter (`body_updated`, or `created` when never replaced); `mill_mail_insert` stores it. NULL unless the parent is a letter. A later replace copies that stamp to `activity_history.old_updated`, so the reply still resolves to the old text. Existing books: `migrate._ensure_mail_read_stamp` adds the nullable column once, before the mail procedures reload; old letters stay NULL | the reply should keep the text it answered; the column name is not an edge (no `parent` in the name; the tree already holds the link) | proposed |


## card 1224 (room turn lease)

The room is a hub the opener steers. Additive columns only; no drops and no change of meaning of existing columns.

| # | Was | Now | Why | Status |
|---|-----|-----|-----|--------|
| 1224a | `mail_to` has `asked` (named vs copied) and no per-desk turn | `mail_to.turn_until DATETIME(6) NULL` and `mail_to.turn_end VARCHAR(12) NULL` after `asked`, plus `KEY idx_turn_until (turn_until)`. A live turn is `turn_until` set and `turn_end` NULL; `turn_end` is `answered`, `expired`, `superseded`, or `closed`. Existing books: `migrate._ensure_mail_to_turn` adds the columns and key once, after `_ensure_mail_to_asked`. Old rows stay NULL (no lease) | a named desk's turn is a lease on that letter, default 30m, at most 4h; expiry rings the opener once and the desk becomes a copy | proposed |
