DROP PROCEDURE IF EXISTS mill_todo_insert;
DROP PROCEDURE IF EXISTS mill_todo_insert_attached;
DROP PROCEDURE IF EXISTS mill_todo_update;
DROP PROCEDURE IF EXISTS mill_todo_write;
DROP PROCEDURE IF EXISTS mill_todo_delete;
DROP PROCEDURE IF EXISTS mill_todo_select;
DROP PROCEDURE IF EXISTS mill_todo_page;
DROP PROCEDURE IF EXISTS mill_todo_get;
DROP PROCEDURE IF EXISTS mill_todo_retire;
DROP PROCEDURE IF EXISTS mill_todo_reclaim;
DROP PROCEDURE IF EXISTS mill_todo_rename;

DELIMITER //

CREATE PROCEDURE mill_todo_insert(
  IN p_project VARCHAR(64),
  IN p_desk    VARCHAR(64),
  IN p_status  VARCHAR(16),
  IN p_body    VARCHAR(4096)
)
BEGIN
  DECLARE v_ts DATETIME(6);
  DECLARE v_id BIGINT UNSIGNED;
  DECLARE v_proj BIGINT UNSIGNED;
  DECLARE v_desk BIGINT UNSIGNED;
  DECLARE v_move BIGINT UNSIGNED;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION
  BEGIN
    ROLLBACK;
    RESIGNAL;
  END;
  IF @mill_req_tx IS NULL THEN START TRANSACTION; END IF;
  SET v_ts = MILL_NOW();
  SET v_proj = MILL_NAME_GET('roster', p_project);
  SET v_desk = MILL_NAME_GET('desk', p_desk);
  IF v_proj IS NULL THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'no such project (MILL_NAME_GET)';
  END IF;
  IF v_desk IS NULL THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'no such desk (MILL_NAME_GET)';
  END IF;
  -- Lock order (F183, card 1113): the filing desk's seat first, exclusive, as every card write takes it, so
  -- two cards filed at once by one desk queue on the seat instead of each holding the FK check's shared lock.
  SELECT id INTO v_move FROM seat WHERE desk_id = v_desk FOR UPDATE;
  SET v_move = NULL;
  -- Payload first (#216). The todo table assigns the id; LAST_INSERT_ID() is that id.
  -- Then the activity row (the timeline; todo has no FK to it). No catalog read.
  -- Card 1133: p_body is the card document; the text goes to body, the rest to meta (sp_body.sql).
  INSERT INTO todo (updated, updated_id, roster_id, creator_id, status, body, meta)
  VALUES (v_ts, v_desk, v_proj, v_desk, IFNULL(NULLIF(p_status, ''), 'open'),
          MILL_BODY_TEXT(IFNULL(p_body, '')), MILL_BODY_META(IFNULL(p_body, '')));
  SET v_id = LAST_INSERT_ID();
  -- card 1207: no doing row; the create is transition T1/T2 (todo_activity.emit_create).
  CALL mill_activity_put('todo', v_id, v_ts, v_desk, v_proj, IF(p_status = 'parked', 'park', 'create'), LENGTH(IFNULL(p_body, '')));
  CALL mill_watcher_roster('todo', v_id, v_proj, v_desk);
  IF @mill_req_tx IS NULL THEN COMMIT; END IF;
  SELECT v_id AS id, v_ts AS updated, p_status AS status;
END //

-- New card plus its tree place in one transaction (#146).
-- mill_tree_add commits on its own, so a failed attach used to leave the card.
-- Do not CALL it. The parent activity row is locked before the plan is chosen.
CREATE PROCEDURE mill_todo_insert_attached(
  IN p_project     VARCHAR(64),
  IN p_desk        VARCHAR(64),
  IN p_status      VARCHAR(16),
  IN p_body        VARCHAR(4096),
  IN p_parent_type VARCHAR(16),
  IN p_parent_id   BIGINT UNSIGNED
)
BEGIN
  DECLARE v_ts DATETIME(6);
  DECLARE v_id BIGINT UNSIGNED;
  DECLARE v_proj BIGINT UNSIGNED;
  DECLARE v_desk BIGINT UNSIGNED;
  DECLARE v_name BIGINT UNSIGNED;
  DECLARE v_r INT UNSIGNED;
  DECLARE v_n INT;
  DECLARE v_lock BIGINT UNSIGNED;
  DECLARE v_move BIGINT UNSIGNED;
  DECLARE EXIT HANDLER FOR SQLEXCEPTION
  BEGIN
    ROLLBACK;
    RESIGNAL;
  END;
  IF @mill_req_tx IS NULL THEN START TRANSACTION; END IF;
  SET v_ts = MILL_NOW();
  SET v_proj = MILL_NAME_GET('roster', p_project);
  SET v_desk = MILL_NAME_GET('desk', p_desk);
  IF v_proj IS NULL THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'no such project (MILL_NAME_GET)';
  END IF;
  IF v_desk IS NULL THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'no such desk (MILL_NAME_GET)';
  END IF;
  -- Lock order (F183, card 1113): the filing desk's seat first, exclusive, as every card write takes it, so
  -- two cards filed at once by one desk queue on the seat instead of each holding the FK check's shared lock.
  SELECT id INTO v_move FROM seat WHERE desk_id = v_desk FOR UPDATE;
  SET v_move = NULL;
  -- Payload first (#216). The todo table assigns the id; LAST_INSERT_ID() is that id.
  -- Then the activity row (the timeline; todo has no FK to it). No catalog read.
  -- Card 1133: p_body is the card document; the text goes to body, the rest to meta (sp_body.sql).
  INSERT INTO todo (updated, updated_id, roster_id, creator_id, status, body, meta)
  VALUES (v_ts, v_desk, v_proj, v_desk, IFNULL(NULLIF(p_status, ''), 'open'),
          MILL_BODY_TEXT(IFNULL(p_body, '')), MILL_BODY_META(IFNULL(p_body, '')));
  SET v_id = LAST_INSERT_ID();
  -- card 1207: no doing row; the create is transition T1/T2 (todo_activity.emit_create).
  CALL mill_activity_put('todo', v_id, v_ts, v_desk, v_proj, IF(p_status = 'parked', 'park', 'create'), LENGTH(IFNULL(p_body, '')));
  CALL mill_watcher_roster('todo', v_id, v_proj, v_desk);
  SELECT id INTO v_lock FROM activity
   WHERE type = p_parent_type AND id = p_parent_id
   FOR UPDATE;
  SET v_n = 0;
  SET v_name = NULL;
  -- Card 1117: FOR UPDATE forces a current read after the parent activity lock
  -- instead of a stale REPEATABLE READ snapshot (prevents concurrent first-attach
  -- calls from creating two plans for the same parent).
  SELECT COUNT(DISTINCT name_id) INTO v_n
    FROM tree WHERE type = p_parent_type AND id = p_parent_id FOR UPDATE;
  IF v_n > 1 THEN
    SIGNAL SQLSTATE '45000'
      SET MESSAGE_TEXT = 'which TREE_* (activity is on more than one plan)';
  END IF;
  IF v_n = 1 THEN
    SELECT name_id INTO v_name
      FROM tree WHERE type = p_parent_type AND id = p_parent_id LIMIT 1 FOR UPDATE;
  END IF;
  IF v_name IS NULL THEN
    -- 0.8.0: a parent touch is the office's (desk NULL): a desk column holds a seat, never roster id 1.
    SET v_name = MILL_NAME_PUT('tree', LOWER(HEX(RANDOM_BYTES(5))));
    -- The tree insert locks name(id). Hold the plan before that shared check.
    SELECT id INTO v_lock FROM name WHERE id = v_name FOR UPDATE;
    CALL mill_activity_put(p_parent_type, p_parent_id, v_ts, NULL, NULL, NULL, NULL);
    INSERT INTO tree (name_id, type, id, lft, rgt)
    VALUES (v_name, p_parent_type, p_parent_id, 1, 2);
  END IF;
  -- INTO, so this lock is not a client result set ahead of the card id.
  SELECT id INTO v_lock FROM name WHERE id = v_name FOR UPDATE;
  SELECT rgt INTO v_r FROM tree
   WHERE name_id = v_name AND type = p_parent_type AND id = p_parent_id
   FOR UPDATE;
  IF v_r IS NULL THEN
    IF EXISTS (SELECT 1 FROM tree WHERE name_id = v_name LIMIT 1) THEN
      SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'tree parent not found';
    END IF;
    CALL mill_activity_put(p_parent_type, p_parent_id, v_ts, NULL, NULL, NULL, NULL);
    INSERT INTO tree (name_id, type, id, lft, rgt)
    VALUES (v_name, p_parent_type, p_parent_id, 1, 2);
    SELECT rgt INTO v_r FROM tree
     WHERE name_id = v_name AND type = p_parent_type AND id = p_parent_id;
  END IF;
  UPDATE tree SET rgt = rgt + 2 WHERE name_id = v_name AND rgt >= v_r ORDER BY rgt DESC;
  UPDATE tree SET lft = lft + 2 WHERE name_id = v_name AND lft > v_r ORDER BY lft DESC;
  INSERT INTO tree (name_id, type, id, lft, rgt)
  VALUES (v_name, 'todo', v_id, v_r, v_r + 1);
  IF @mill_req_tx IS NULL THEN COMMIT; END IF;
  SELECT v_id AS id, v_ts AS updated, p_status AS status, v_name AS name_id, v_r AS lft;
END //

-- One card write. It reads the old status and volunteer FOR UPDATE and names the move in activity.act (the act
-- list in BETA-CHANGES.md); a write with no move (a body edit) is act note. Card 1207 (the owner, 2026-11-13): a
-- move writes no doing row; transition is the card's history. A ship or done sets todo.meta.evidence (the newest
-- wins; a done with none keeps the ship's), a step back removes it, and any other write keeps it. Evidence is a
-- JSON key and has no length cap. mill_todo_update is this with no evidence; cmd_pass passes it.
CREATE PROCEDURE mill_todo_write(
  IN p_id        BIGINT UNSIGNED,
  IN p_desk      VARCHAR(64),
  IN p_status    VARCHAR(16),
  IN p_volunteer VARCHAR(64),
  IN p_body      VARCHAR(4096),
  IN p_evidence  LONGTEXT
)
BEGIN
  DECLARE v_ts DATETIME(6);
  DECLARE v_proj BIGINT UNSIGNED;
  DECLARE v_desk BIGINT UNSIGNED;
  DECLARE v_vol BIGINT UNSIGNED;
  DECLARE v_was VARCHAR(8);
  DECLARE v_now VARCHAR(8);
  DECLARE v_old_vol BIGINT UNSIGNED;
  DECLARE v_new_vol BIGINT UNSIGNED;
  DECLARE v_act VARCHAR(16);
  DECLARE v_ev LONGTEXT;
  DECLARE v_move BIGINT UNSIGNED;
  DECLARE v_old_body VARCHAR(4096);
  DECLARE v_old_meta JSON;
  DECLARE v_old_doc TEXT;
  DECLARE v_text_changed TINYINT DEFAULT 0;
  DECLARE EXIT HANDLER FOR SQLEXCEPTION
  BEGIN
    ROLLBACK;
    RESIGNAL;
  END;
  IF @mill_req_tx IS NULL THEN START TRANSACTION; END IF;
  SET v_ts = MILL_NOW();
  SET v_desk = MILL_NAME_GET('desk', p_desk);
  SET v_vol = CASE
    WHEN p_volunteer IS NULL OR p_volunteer = '' THEN NULL
    WHEN p_volunteer = '-' THEN NULL
    ELSE MILL_NAME_GET('desk', p_volunteer)
  END;
  -- Lock order (deadlock pairs, F183): the acting desk's seat, then the card, as retire (name, seat, hold)
  -- and the focus writers (seat) do, so a pass never waits on a seat while holding the card.
  SELECT id INTO v_move FROM seat WHERE desk_id = v_desk FOR UPDATE;
  SET v_move = NULL;
  SELECT roster_id, status, assigned_id, body, meta INTO v_proj, v_was, v_old_vol, v_old_body, v_old_meta
    FROM todo WHERE id = p_id FOR UPDATE;
  IF v_was IS NULL THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'todo: no such card';
  END IF;
  -- Card 1133: p_body is the whole card document. The text is stored in body and the rest in meta; a write
  -- that changes the text stamps body_updated and body_updater_id (mill_body_replace checks that stamp).
  SET v_old_doc = MILL_TODO_DOC(v_old_body, v_old_meta);
  SET v_text_changed = p_body IS NOT NULL
      AND NOT (CAST(MILL_BODY_TEXT(p_body) AS BINARY) <=> CAST(MILL_BODY_TEXT(v_old_doc) AS BINARY));
  -- F186 (spin T04): a retired card moves under no lock on find; refuse under the card lock.
  IF EXISTS (SELECT 1 FROM activity WHERE type = 'todo' AND id = p_id AND deleted IS NOT NULL) THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'card:deleted';
  END IF;
  -- F186 (spin T02): unpark is parked -> open with the volunteer kept. Any other status with
  -- volunteer kept and status open is refused here (assign/claim/unclaim go through cmd_*).
  IF NULLIF(p_status, '') = 'open' AND (p_volunteer IS NULL OR p_volunteer = '')
     AND v_was NOT IN ('parked', 'open') THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'card:unpark_status';
  END IF;
  -- F186 (spin T03): assign (claimed + a peer volunteer) checks open/claimed and no volunteer under the lock.
  IF NULLIF(p_status, '') = 'claimed'
     AND p_volunteer IS NOT NULL AND p_volunteer NOT IN ('', '-')
     AND NOT (MILL_NAME_GET('desk', p_volunteer) <=> v_desk)
     AND (v_was NOT IN ('open', 'claimed') OR v_old_vol IS NOT NULL) THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'card:assign_guard';
  END IF;
  -- #818 D2: claimed_at is first, so it reads the old status and volunteer
  -- (MySQL assigns left to right). A claim, a new volunteer or a step back to
  -- claimed stamps it; leaving claimed clears it; anything else keeps it.
  UPDATE todo
     SET claimed_at = CASE
           WHEN IFNULL(NULLIF(p_status, ''), status) <> 'claimed' THEN NULL
           WHEN status <> 'claimed' OR claimed_at IS NULL THEN v_ts
           WHEN p_volunteer IS NOT NULL AND p_volunteer NOT IN ('', '-')
                AND NOT (v_vol <=> assigned_id) THEN v_ts
           ELSE claimed_at
         END,
         updated = v_ts,
         updated_id = v_desk,
         status = IFNULL(NULLIF(p_status, ''), status),
         assigned_id = CASE
           WHEN p_volunteer = '-' THEN NULL
           WHEN p_volunteer IS NULL OR p_volunteer = '' THEN assigned_id
           ELSE v_vol
         END,
         body_updated = IF(v_text_changed, v_ts, body_updated),
         body_updater_id = IF(v_text_changed, v_desk, body_updater_id),
         meta = IF(p_body IS NULL, meta, MILL_BODY_META(p_body)),
         body = IF(p_body IS NULL, body, MILL_BODY_TEXT(p_body))
   WHERE id = p_id;
  SELECT status, assigned_id INTO v_now, v_new_vol FROM todo WHERE id = p_id;
  -- The act names the move so the fold rebuilds the card (BETA-CHANGES.md, the act list; F175): read in id
  -- order, back folds done to shipped, and shipped to claimed with a volunteer or open without.
  SET v_act = CASE
    WHEN v_now = v_was THEN
      CASE WHEN v_new_vol <=> v_old_vol THEN NULL
           WHEN v_new_vol IS NULL THEN 'unclaim'
           WHEN v_new_vol <=> v_desk THEN 'claim'
           ELSE 'assign' END
    WHEN v_now = 'shipped' THEN IF(v_was = 'done', 'back', 'ship')
    WHEN v_now = 'done' THEN 'done'
    WHEN v_now = 'parked' THEN 'park'
    WHEN v_was = 'shipped' AND ((v_now = 'claimed' AND v_new_vol <=> v_old_vol AND v_new_vol IS NOT NULL)
                                OR (v_now = 'open' AND v_new_vol IS NULL AND v_old_vol IS NULL)) THEN 'back'
    WHEN v_now = 'claimed' THEN IF(v_new_vol <=> v_desk, 'claim', 'assign')
    WHEN v_now = 'open' AND v_was = 'parked' THEN 'unpark'
    WHEN v_now = 'open' THEN 'unclaim'
    ELSE NULL
  END;
  -- Card 1207: the card's evidence (todo.meta.evidence). The new meta above came from the document (no evidence
  -- key: MILL_BODY_META drops it), so the old evidence is put back unless this move changes it: a ship sets what
  -- it is given (none: the key goes), a done sets what it is given or keeps the ship's, a step back removes it.
  SET v_ev = MILL_TODO_EVIDENCE(v_old_meta);
  IF v_act = 'ship' THEN
    SET v_ev = NULLIF(TRIM(p_evidence), '');
  ELSEIF v_act = 'done' THEN
    SET v_ev = IFNULL(NULLIF(TRIM(p_evidence), ''), IF(v_was = 'shipped', v_ev, NULL));
  ELSEIF v_act = 'back' THEN
    SET v_ev = NULL;
  END IF;
  -- A row the 1133 migration has not split (meta NULL) is split here first, so its document stays whole.
  UPDATE todo
     SET meta = IF(v_ev IS NULL, JSON_REMOVE(IFNULL(meta, MILL_BODY_META(body)), '$.evidence'),
                   JSON_SET(IFNULL(meta, MILL_BODY_META(body)), '$.evidence', v_ev)),
         body = IF(v_old_meta IS NULL AND p_body IS NULL, MILL_BODY_TEXT(body), body)
   WHERE id = p_id
     AND NOT (MILL_TODO_EVIDENCE(meta) <=> v_ev);
  CALL mill_activity_put('todo', p_id, v_ts, v_desk, v_proj, IFNULL(v_act, 'note'), LENGTH(p_body));
  CALL mill_watcher_roster('todo', p_id, v_proj, v_desk);
  IF v_vol IS NOT NULL THEN
    CALL mill_watcher_put('todo', p_id, v_vol);
  END IF;
  -- Card 955: first --started on the card body fills the cards score.
  BEGIN
    DECLARE v_saved INT DEFAULT @mill_req_tx;
    DECLARE CONTINUE HANDLER FOR SQLEXCEPTION BEGIN SET @mill_req_tx = v_saved; END;
    -- Card 1113: a deadlock (1213) or lock wait timeout (1205) is not a score failure. InnoDB has
    -- rolled back the caller's work by then; swallowing it returned success with nothing stored.
    DECLARE EXIT HANDLER FOR 1213, 1205 BEGIN SET @mill_req_tx = v_saved; RESIGNAL; END;
    SET @mill_req_tx = 1;
    IF p_body IS NOT NULL
       AND JSON_EXTRACT(CAST(IFNULL(NULLIF(p_body, ''), '{}') AS JSON), '$.started_at') IS NOT NULL
       AND (v_old_doc IS NULL OR v_old_doc = ''
            OR JSON_EXTRACT(CAST(IFNULL(NULLIF(v_old_doc, ''), '{}') AS JSON), '$.started_at') IS NULL) THEN
      CALL mill_card_score_event(v_proj, v_desk, 'started', NULL, NULL, NULL, NULL, v_ts);
    END IF;
    SET @mill_req_tx = v_saved;
  END;
  IF @mill_req_tx IS NULL THEN COMMIT; END IF;
  SELECT p_id AS id, v_ts AS updated;
END //

-- Public: same arguments and result as on main; a move writes no doing row (card 1207).
CREATE PROCEDURE mill_todo_update(
  IN p_id        BIGINT UNSIGNED,
  IN p_desk      VARCHAR(64),
  IN p_status    VARCHAR(16),
  IN p_volunteer VARCHAR(64),
  IN p_body      VARCHAR(4096)
)
BEGIN
  CALL mill_todo_write(p_id, p_desk, p_status, p_volunteer, p_body, NULL);
END //

CREATE PROCEDURE mill_todo_delete(
  IN p_id   BIGINT UNSIGNED,
  IN p_desk VARCHAR(64)
)
BEGIN
  -- Soft-delete: off every tree plan (children move up), watchers dropped, card deleted,
  -- activity.deleted stamped. Labels stay. No mill_activity_put; desk_id kept.
  -- #185: the stamp is not gated on DELETE ROW_COUNT. DELETE todo can drop the
  -- activity row (a trigger, or a cascade). Read the row first and put the stamp
  -- back after the card is gone. A card with no activity row still gets a
  -- tombstone from the caller desk and the card's roster. The first stamp is kept.
  DECLARE v_ts DATETIME(6);
  DECLARE v_desk BIGINT UNSIGNED;
  DECLARE v_aff BIGINT UNSIGNED;
  DECLARE v_created DATETIME(6);
  DECLARE v_bytes INT UNSIGNED;
  DECLARE v_has INT;
  DECLARE v_seat BIGINT UNSIGNED;
  DECLARE EXIT HANDLER FOR SQLEXCEPTION
  BEGIN
    ROLLBACK;
    RESIGNAL;
  END;
  IF @mill_req_tx IS NULL THEN START TRANSACTION; END IF;
  SET v_ts = MILL_NOW();
  -- Lock order (card 1113): the stamped desk's seat, then the card, before any read of the card
  -- (IF EXISTS in a routine takes a shared lock). The tombstone insert's FK check takes a shared
  -- lock on that seat; a note holds the seat and waits for the card. SELECT ... INTO is a plain read.
  SET v_seat = NULL;
  SELECT desk_id INTO v_seat FROM activity WHERE type = 'todo' AND id = p_id;
  SET v_seat = IFNULL(v_seat, MILL_NAME_GET('desk', p_desk));
  SELECT id INTO v_seat FROM seat WHERE desk_id = v_seat FOR UPDATE;
  SELECT id INTO v_seat FROM todo WHERE id = p_id FOR UPDATE;
  IF EXISTS (SELECT 1 FROM todo WHERE id = p_id) THEN
    SET v_desk = NULL;
    SET v_has = 0;
    SELECT COUNT(*) INTO v_has FROM activity WHERE type = 'todo' AND id = p_id;
    IF v_has > 0 THEN
      SELECT desk_id, roster_id, created, bytes
        INTO v_desk, v_aff, v_created, v_bytes
        FROM activity WHERE type = 'todo' AND id = p_id;
    ELSE
      SELECT roster_id INTO v_aff FROM todo WHERE id = p_id;
      SET v_desk = MILL_NAME_GET('desk', p_desk);
      SET v_created = v_ts;
      SET v_bytes = NULL;
    END IF;
    CALL mill_tree_detach('todo', p_id);
    -- activity_del_watchers fires only on a hard activity delete, so drop watchers here.
    DELETE FROM watcher WHERE type = 'todo' AND id = p_id;
    -- The card's doing rows (focus, timeline) and transition rows stay (no FK to todo).
    DELETE FROM todo WHERE id = p_id;  -- todo_no_delete_in_tree still guards
    -- 0.8.0: an office touch leaves activity.desk_id NULL, so a stored row is stamped either way.
    IF v_has > 0 OR v_desk IS NOT NULL THEN
      INSERT INTO activity (
        type, id, created, updated, deleted, desk_id, roster_id, act, bytes
      ) VALUES (
        'todo', p_id, IFNULL(v_created, v_ts), v_ts, v_ts, v_desk, v_aff, 'remove', v_bytes
      )
      ON DUPLICATE KEY UPDATE
        deleted = IFNULL(deleted, v_ts),
        act = 'remove',
        updated = v_ts;
    END IF;
  END IF;
  IF @mill_req_tx IS NULL THEN COMMIT; END IF;
  SELECT p_id AS id, 'deleted' AS op;
END //

-- #19: retire is a soft delete that keeps the card row, its status, plan,
-- labels and watchers. It stamps activity.deleted, so mill_todo_select and
-- mill_todo_page skip the card. Reclaim clears the stamp; the card comes back
-- with its old status. A card with no activity row gets one, stamped.
CREATE PROCEDURE mill_todo_retire(
  IN p_id   BIGINT UNSIGNED,
  IN p_desk VARCHAR(64)
)
BEGIN
  DECLARE v_ts DATETIME(6);
  DECLARE v_desk BIGINT UNSIGNED;
  DECLARE v_seat BIGINT UNSIGNED;
  DECLARE v_proj BIGINT UNSIGNED;
  DECLARE EXIT HANDLER FOR SQLEXCEPTION
  BEGIN
    ROLLBACK;
    RESIGNAL;
  END;
  IF @mill_req_tx IS NULL THEN START TRANSACTION; END IF;
  SET v_ts = MILL_NOW();
  SET v_desk = MILL_NAME_GET('desk', p_desk);
  SET v_proj = NULL;
  -- Lock order (card 1113): the desk's seat before the card; the activity and updated_id FK checks
  -- below take a shared lock on that seat, and a note holds the seat while it waits for the card.
  SELECT id INTO v_seat FROM seat WHERE desk_id = v_desk FOR UPDATE;
  SELECT roster_id INTO v_proj FROM todo WHERE id = p_id FOR UPDATE;
  IF v_proj IS NULL THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'retire todo: no such card';
  END IF;
  IF v_desk IS NULL THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'retire todo: no such desk';
  END IF;
  IF EXISTS (SELECT 1 FROM activity WHERE type = 'todo' AND id = p_id AND deleted IS NOT NULL) THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'retire todo: card is already retired';
  END IF;
  INSERT INTO activity (type, id, created, updated, deleted, desk_id, roster_id, act, bytes)
  VALUES ('todo', p_id, v_ts, v_ts, v_ts, v_desk, v_proj, 'retire', NULL)
  ON DUPLICATE KEY UPDATE deleted = v_ts, updated = v_ts, desk_id = v_desk, act = 'retire';
  UPDATE todo SET updated = v_ts, updated_id = v_desk WHERE id = p_id;
  -- Card 1207: the retire is transition T12 (any -> retired), in this transaction.
  CALL mill_transition_put('todo', p_id, 'any', 'retired', 'retire', v_desk, 'actor', CONCAT('card:', p_id), MILL_FX_META(v_proj));
  IF @mill_req_tx IS NULL THEN COMMIT; END IF;
  SELECT p_id AS id, 'retired' AS op;
END //

CREATE PROCEDURE mill_todo_reclaim(
  IN p_id   BIGINT UNSIGNED,
  IN p_desk VARCHAR(64)
)
BEGIN
  DECLARE v_ts DATETIME(6);
  DECLARE v_desk BIGINT UNSIGNED;
  DECLARE v_seat BIGINT UNSIGNED;
  DECLARE EXIT HANDLER FOR SQLEXCEPTION
  BEGIN
    ROLLBACK;
    RESIGNAL;
  END;
  IF @mill_req_tx IS NULL THEN START TRANSACTION; END IF;
  SET v_ts = MILL_NOW();
  SET v_desk = MILL_NAME_GET('desk', p_desk);
  IF v_desk IS NULL THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'reclaim todo: no such desk';
  END IF;
  -- Lock order (card 1113): the desk's seat before the card; the activity and updated_id FK checks
  -- below take a shared lock on that seat, and a note holds the seat while it waits for the card.
  SELECT id INTO v_seat FROM seat WHERE desk_id = v_desk FOR UPDATE;
  SELECT id INTO v_seat FROM todo WHERE id = p_id FOR UPDATE;
  IF NOT EXISTS (SELECT 1 FROM todo t
                   JOIN activity a ON a.type = 'todo' AND a.id = t.id AND a.deleted IS NOT NULL
                  WHERE t.id = p_id) THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'reclaim todo: card is not retired';
  END IF;
  UPDATE activity SET deleted = NULL, updated = v_ts WHERE type = 'todo' AND id = p_id;
  UPDATE todo SET updated = v_ts, updated_id = v_desk WHERE id = p_id;
  -- Card 1207: the reclaim is transition T13 (retired -> prior; the status stays on the card), in this transaction.
  CALL mill_transition_put('todo', p_id, 'retired', 'prior', 'reclaim', v_desk, 'actor', CONCAT('card:', p_id),
                           MILL_FX_META((SELECT roster_id FROM todo WHERE id = p_id)));
  IF @mill_req_tx IS NULL THEN COMMIT; END IF;
  SELECT p_id AS id, 'reclaimed' AS op;
END //

CREATE PROCEDURE mill_todo_get(IN p_id BIGINT UNSIGNED)
BEGIN
  SELECT t.type, t.id, t.created, t.updated, t.updated_id, t.roster_id, t.creator_id,
         t.status, t.assigned_id, MILL_TODO_DOC(t.body, t.meta) AS body,
         an.name AS roster, an.type AS roster_type, cn.name AS creator, cn.type AS creator_type, sn.name AS assigned, sn.type AS assigned_type, un.name AS updated_by, un.type AS updated_by_type,
         t.done_when,
         -- card 1207: the card's newest ship/done evidence (todo.meta.evidence; a step back removes it)
         MILL_TODO_EVIDENCE(t.meta) AS evidence,
         -- card 1133: the text stamp mill_body_replace checks (NULL = never edited; created stands)
         t.body_updated, bun.name AS body_updater
  FROM todo t
  LEFT JOIN name an ON an.id = t.roster_id
  LEFT JOIN name cn ON cn.id = t.creator_id
  LEFT JOIN name sn ON sn.id = t.assigned_id
  LEFT JOIN name un ON un.id = t.updated_id
  LEFT JOIN name bun ON bun.id = t.body_updater_id
  WHERE t.id = p_id;
END //

CREATE PROCEDURE mill_todo_select(
  IN p_project VARCHAR(64),
  IN p_status  VARCHAR(16)
)
BEGIN
  DECLARE v_proj BIGINT UNSIGNED;
  IF p_project IS NULL OR p_project = '' THEN
    SET v_proj = NULL;
  ELSE
    SET v_proj = MILL_NAME_GET('roster', p_project);
    IF v_proj IS NULL THEN
      SET v_proj = 0;
    END IF;
  END IF;
  -- List rows carry the card's plan (tree_id, tree) and its labels so the client can
  -- group them (#274). A card on several plans lists under its lowest plan id.
  -- labels is a JSON array of names in label order. tree reads tree.idx_activity;
  -- labels read the label primary key (type, id, name_id). Stable sort: plan, then id.
  SELECT t.type, t.id, t.created, t.updated, t.updated_id, t.roster_id, t.creator_id,
         t.status, t.assigned_id, MILL_TODO_DOC(t.body, t.meta) AS body,
         an.name AS roster, an.type AS roster_type, cn.name AS creator, cn.type AS creator_type, sn.name AS assigned, sn.type AS assigned_type, un.name AS updated_by, un.type AS updated_by_type,
         tr.tree_id, trn.name AS tree,
         (SELECT CONCAT('[', GROUP_CONCAT(JSON_QUOTE(IFNULL((SELECT fdn.name FROM seat fs JOIN name fdn ON fdn.id = fs.desk_id AND fdn.deleted IS NULL WHERE fs.focus_label_id = ln.id LIMIT 1), ln.name)) ORDER BY l.ord, ln.name SEPARATOR ','), ']')
            FROM label l JOIN name ln ON ln.id = l.name_id
           WHERE l.type = 'todo' AND l.id = t.id) AS labels,
         t.done_when,
         -- card 1207: the card's newest ship/done evidence (todo.meta.evidence; a step back removes it)
         MILL_TODO_EVIDENCE(t.meta) AS evidence,
         t.body_updated, bun.name AS body_updater
  FROM todo t
  LEFT JOIN name an ON an.id = t.roster_id
  LEFT JOIN name cn ON cn.id = t.creator_id
  LEFT JOIN name sn ON sn.id = t.assigned_id
  LEFT JOIN name un ON un.id = t.updated_id
  LEFT JOIN name bun ON bun.id = t.body_updater_id
  LEFT JOIN LATERAL (
    SELECT MIN(x.name_id) AS tree_id FROM tree x WHERE x.type = 'todo' AND x.id = t.id
  ) tr ON TRUE
  LEFT JOIN name trn ON trn.id = tr.tree_id
  WHERE (v_proj IS NULL OR t.roster_id = v_proj)
    AND (p_status IS NULL OR p_status = '' OR t.status = p_status)
    AND NOT EXISTS (SELECT 1 FROM activity ra
                     WHERE ra.type = 'todo' AND ra.id = t.id AND ra.deleted IS NOT NULL)
  ORDER BY tr.tree_id IS NULL, tr.tree_id, t.id;
END //

-- mill_todo_select with the board filters in SQL: p_hide_done drops done cards,
-- p_id > 0 reads that one card. Same columns and order. mill todo reads this.
CREATE PROCEDURE mill_todo_page(
  IN p_project   VARCHAR(64),
  IN p_status    VARCHAR(16),
  IN p_hide_done TINYINT,
  IN p_id        BIGINT UNSIGNED
)
BEGIN
  DECLARE v_proj BIGINT UNSIGNED;
  IF p_project IS NULL OR p_project = '' THEN
    SET v_proj = NULL;
  ELSE
    SET v_proj = MILL_NAME_GET('roster', p_project);
    IF v_proj IS NULL THEN
      SET v_proj = 0;
    END IF;
  END IF;
  -- List rows carry the card's plan (tree_id, tree) and its labels so the client can
  -- group them (#274). A card on several plans lists under its lowest plan id.
  -- labels is a JSON array of names in label order. tree reads tree.idx_activity;
  -- labels read the label primary key (type, id, name_id). Stable sort: plan, then id.
  SELECT t.type, t.id, t.created, t.updated, t.updated_id, t.roster_id, t.creator_id,
         t.status, t.assigned_id, MILL_TODO_DOC(t.body, t.meta) AS body,
         an.name AS roster, an.type AS roster_type, cn.name AS creator, cn.type AS creator_type, sn.name AS assigned, sn.type AS assigned_type, un.name AS updated_by, un.type AS updated_by_type,
         tr.tree_id, trn.name AS tree,
         (SELECT CONCAT('[', GROUP_CONCAT(JSON_QUOTE(IFNULL((SELECT fdn.name FROM seat fs JOIN name fdn ON fdn.id = fs.desk_id AND fdn.deleted IS NULL WHERE fs.focus_label_id = ln.id LIMIT 1), ln.name)) ORDER BY l.ord, ln.name SEPARATOR ','), ']')
            FROM label l JOIN name ln ON ln.id = l.name_id
           WHERE l.type = 'todo' AND l.id = t.id) AS labels,
         t.done_when,
         -- card 1207: the card's newest ship/done evidence (todo.meta.evidence; a step back removes it)
         MILL_TODO_EVIDENCE(t.meta) AS evidence,
         t.body_updated, bun.name AS body_updater
  FROM todo t
  LEFT JOIN name an ON an.id = t.roster_id
  LEFT JOIN name cn ON cn.id = t.creator_id
  LEFT JOIN name sn ON sn.id = t.assigned_id
  LEFT JOIN name un ON un.id = t.updated_id
  LEFT JOIN name bun ON bun.id = t.body_updater_id
  LEFT JOIN LATERAL (
    SELECT MIN(x.name_id) AS tree_id FROM tree x WHERE x.type = 'todo' AND x.id = t.id
  ) tr ON TRUE
  LEFT JOIN name trn ON trn.id = tr.tree_id
  WHERE (v_proj IS NULL OR t.roster_id = v_proj)
    AND (p_status IS NULL OR p_status = '' OR t.status = p_status)
    AND NOT EXISTS (SELECT 1 FROM activity ra
                     WHERE ra.type = 'todo' AND ra.id = t.id AND ra.deleted IS NOT NULL)
    AND (IFNULL(p_hide_done, 0) = 0 OR t.status <> 'done')
    AND (IFNULL(p_id, 0) = 0 OR t.id = p_id)
  ORDER BY tr.tree_id IS NULL, tr.tree_id, t.id;
END //

-- #926: guarded rename of a card's need slug. Id stays; old slug reserved in meta.aliases (card 1133).
-- activity.act=rename plus transition T16 (any -> same, rename) in the same transaction. Auth is in Python.
-- Card 1207 (the owner, 2026-11-13): no doing row. The old slug stays in meta.aliases; p_why is not stored (the
-- doing row's evidence JSON held it; transition meta holds no text). The card's todo.meta.evidence is kept.
CREATE PROCEDURE mill_todo_rename(
  IN p_id      BIGINT UNSIGNED,
  IN p_desk    VARCHAR(64),
  IN p_old     VARCHAR(64),
  IN p_new     VARCHAR(64),
  IN p_body    VARCHAR(4096),
  IN p_why     VARCHAR(1000)
)
BEGIN
  DECLARE v_ts DATETIME(6);
  DECLARE v_desk BIGINT UNSIGNED;
  DECLARE v_proj BIGINT UNSIGNED;
  DECLARE v_move BIGINT UNSIGNED;
  DECLARE EXIT HANDLER FOR SQLEXCEPTION
  BEGIN
    ROLLBACK;
    RESIGNAL;
  END;
  IF @mill_req_tx IS NULL THEN START TRANSACTION; END IF;
  SET v_ts = MILL_NOW();
  SET v_desk = MILL_NAME_GET('desk', p_desk);
  IF v_desk IS NULL THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'rename todo: no such desk';
  END IF;
  -- Lock order (card 1113): the renaming desk's seat, then the card, as every card write does. The
  -- UPDATE below sets updated_id, whose FK check takes a shared lock on that seat row; with the card
  -- first, a note on the card waited the other way.
  SELECT id INTO v_move FROM seat WHERE desk_id = v_desk FOR UPDATE;
  SET v_move = NULL;
  SELECT roster_id INTO v_proj FROM todo WHERE id = p_id FOR UPDATE;
  IF v_proj IS NULL THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'rename todo: no such card';
  END IF;
  IF EXISTS (SELECT 1 FROM activity WHERE type = 'todo' AND id = p_id AND deleted IS NOT NULL) THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'rename todo: card is retired';
  END IF;
  -- Card 1133: p_body is the card document (new slug and aliases in meta). A rename keeps the text; were it to
  -- change, the text stamp moves as in mill_todo_write (left to right: stamps before body).
  UPDATE todo
     SET body_updated = IF(CAST(MILL_BODY_TEXT(p_body) AS BINARY) <=> CAST(MILL_BODY_TEXT(MILL_TODO_DOC(body, meta)) AS BINARY),
                           body_updated, v_ts),
         body_updater_id = IF(body_updated <=> v_ts, v_desk, body_updater_id),
         meta = IF(MILL_TODO_EVIDENCE(meta) IS NULL, MILL_BODY_META(p_body),
                   JSON_SET(MILL_BODY_META(p_body), '$.evidence', MILL_TODO_EVIDENCE(meta))),
         body = MILL_BODY_TEXT(p_body),
         updated = v_ts,
         updated_id = v_desk
   WHERE id = p_id;
  CALL mill_transition_put('todo', p_id, 'any', 'same', 'rename', v_desk, 'actor', CONCAT('card:', p_id), MILL_FX_META(v_proj));
  CALL mill_activity_put('todo', p_id, v_ts, v_desk, v_proj, 'rename', LENGTH(p_body));
  CALL mill_watcher_roster('todo', p_id, v_proj, v_desk);
  IF @mill_req_tx IS NULL THEN COMMIT; END IF;
  SELECT p_id AS id, TRIM(p_new) AS need_id, TRIM(p_old) AS was, 'renamed' AS op, v_ts AS updated;
END //


DELIMITER ;
