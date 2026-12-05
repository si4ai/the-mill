-- card 1022: wake activity (= former push_queue). mill_push_take returns rows and
-- marks them taken (no delete). mill_push_expire rolls old untaken hint/mail/receipt
-- into one cause=expired marker per desk (archive/rollup; taken rows stay).

DROP PROCEDURE IF EXISTS mill_push_put;
DROP PROCEDURE IF EXISTS mill_push_take;
DROP PROCEDURE IF EXISTS mill_push_expire;

DELIMITER //

CREATE PROCEDURE mill_push_put(
  IN p_desk    VARCHAR(64),
  IN p_kind    VARCHAR(16),
  IN p_payload JSON,
  IN p_outcome VARCHAR(16)
)
BEGIN
  DECLARE v_desk BIGINT UNSIGNED;
  DECLARE v_id   BIGINT UNSIGNED;
  DECLARE v_state VARCHAR(32);
  DECLARE v_cause_type VARCHAR(16);
  DECLARE v_cause_id BIGINT UNSIGNED;
  DECLARE v_route VARCHAR(512);
  DECLARE v_hint_type VARCHAR(32);
  DECLARE v_payload_id BIGINT UNSIGNED;
  SET v_desk = MILL_NAME_GET('desk', p_desk);
  IF v_desk IS NULL THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'push: desk is not seated';
  END IF;
  IF p_kind NOT IN ('hint', 'mail', 'receipt') THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'push: kind';
  END IF;
  IF p_outcome NOT IN ('sent', 'missed', 'error', 'queued') THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'push: outcome';
  END IF;
  -- Initial delivery state (compat); lifecycle also uses queued/taken via transitions.
  SET v_state = p_outcome;
  -- card 1111: fill cause_type/cause_id/route when the payload names a letter or typed item.
  -- Card 1113: "id": null is no id (CAST of 'null' raised 1292 and the wake was lost). The key is
  -- dropped from the stored payload, so later reads of payload.id never cast 'null'.
  IF JSON_TYPE(JSON_EXTRACT(p_payload, '$.id')) = 'NULL' THEN
    SET p_payload = JSON_REMOVE(p_payload, '$.id');
  END IF;
  SET v_payload_id = CAST(JSON_UNQUOTE(JSON_EXTRACT(p_payload, '$.id')) AS UNSIGNED);
  IF v_payload_id IS NULL OR v_payload_id = 0 THEN
    SET v_payload_id = NULL;
  END IF;
  SET v_route = NULLIF(NULLIF(JSON_UNQUOTE(JSON_EXTRACT(p_payload, '$.route')), 'null'), '');
  -- Card 1113: refused, never cut (a cut route can collide with another or misroute).
  IF v_route IS NOT NULL AND CHAR_LENGTH(v_route) > 32 THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'push: route is over 32 characters; nothing stored';
  END IF;
  IF p_kind IN ('mail', 'receipt') THEN
    SET v_cause_type = 'mail';
    SET v_cause_id = v_payload_id;
  ELSEIF p_kind = 'hint' THEN
    SET v_hint_type = JSON_UNQUOTE(JSON_EXTRACT(p_payload, '$.type'));
    IF v_hint_type IN ('mail', 'todo', 'doing', 'hold', 'score') THEN
      SET v_cause_type = v_hint_type;
    END IF;
    SET v_cause_id = v_payload_id;
  END IF;

  -- Card 1113: payload first (#216), as mail and todo: wake.id is AUTO_INCREMENT and LAST_INSERT_ID() is
  -- the id. MAX(id) + 1 under a named lock released before commit gave two puts one id (1062, a lost
  -- wake), and an error between GET_LOCK and RELEASE_LOCK kept the lock on the session.
  INSERT INTO wake (type, desk_id, cause, state, payload, cause_type, cause_id, route)
  VALUES ('wake', v_desk, p_kind, v_state, p_payload, v_cause_type, v_cause_id, v_route);
  SET v_id = LAST_INSERT_ID();
  -- activity.desk_id = 0 (System); wake.desk_id = target desk
  INSERT INTO activity (type, id, desk_id, roster_id, act)
  VALUES ('wake', v_id, 0, 1, 'ring');

  -- Seed transitions: none -> queued -> outcome state (when not already queued).
  -- card 1099: through mill_transition_put, no IGNORE, so an unknown edge is not hidden.
  CALL mill_transition_put('wake', v_id, 'none', 'queued', 'wake_queue', v_desk, 'office', NULL, NULL);
  IF v_state <> 'queued' THEN
    CALL mill_transition_put(
      'wake', v_id, 'queued', v_state,
      CASE v_state
        WHEN 'sent' THEN 'wake_sent'
        WHEN 'missed' THEN 'wake_owed'
        ELSE 'wake_fail'
      END,
      v_desk, 'office', NULL, NULL);
  END IF;

  SELECT v_id AS id, p_desk AS desk, p_kind AS kind, p_outcome AS outcome;
END //

CREATE PROCEDURE mill_push_take(
  IN p_desk VARCHAR(64)
)
BEGIN
  DECLARE v_desk BIGINT UNSIGNED;
  DECLARE v_max BIGINT UNSIGNED DEFAULT 0;
  DECLARE v_cut DATETIME(6);
  DECLARE v_wakes JSON;
  DECLARE v_out JSON;
  DECLARE v_wid BIGINT UNSIGNED;
  DECLARE v_i INT DEFAULT 0;
  DECLARE v_n INT DEFAULT 0;
  DECLARE v_ok INT DEFAULT 0;
  DECLARE v_bad INT DEFAULT 0;
  DECLARE v_lock BIGINT UNSIGNED;
  DECLARE v_state VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin;
  DECLARE v_wdesk BIGINT UNSIGNED;
  DECLARE v_cause VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin;
  DECLARE v_payload JSON;
  DECLARE v_created DATETIME(6);
  SET v_desk = MILL_NAME_GET('desk', p_desk);
  SET v_cut = CURRENT_TIMESTAMP(6) - INTERVAL 7 DAY;
  SET v_out = JSON_ARRAY();
  SET @mill_edge_refused = 0;

  -- Hand-back marks taken; rows stay for history/transitions.
  IF v_desk IS NULL THEN
    SELECT id, cause AS kind, payload, state AS outcome, created FROM wake WHERE 1 = 0;
  ELSE
    -- Lock order (card 1099): the desk's seat shared (mill_mail_delete takes the seat, then
    -- the wake), then the desk's waiting rows exclusive by the idx_desk scan (card 1113), then
    -- each row again by primary key in ascending id before its CALL mill_transition_put.
    SELECT COUNT(*) INTO v_lock FROM seat WHERE desk_id = v_desk FOR SHARE;
    SELECT IFNULL(MAX(id), 0) INTO v_max FROM wake FORCE INDEX (idx_desk)
     WHERE desk_id = v_desk AND state <> 'taken' FOR UPDATE;
    -- Ascending ids: MySQL has no JSON_ARRAYAGG(... ORDER BY); the ordered derived table
    -- with LIMIT keeps its ORDER BY.
    SELECT JSON_ARRAYAGG(o.id) INTO v_wakes FROM (
      SELECT p.id FROM wake p
       WHERE p.desk_id = v_desk AND p.id <= v_max AND p.state <> 'taken'
         AND (p.cause = 'expired' OR p.created >= v_cut)
       ORDER BY p.id LIMIT 18446744073709551615) AS o;
    IF v_wakes IS NOT NULL THEN
      SET v_n = JSON_LENGTH(v_wakes);
      WHILE v_i < v_n DO
        SET v_wid = CAST(JSON_UNQUOTE(JSON_EXTRACT(v_wakes, CONCAT('$[', v_i, ']'))) AS UNSIGNED);
        IF v_wid IS NOT NULL AND v_wid <> 0 THEN
          SELECT COUNT(*) INTO v_lock FROM wake WHERE type = 'wake' AND id = v_wid FOR UPDATE;
          SET v_state = NULL;
          SELECT state, desk_id, cause, payload, created INTO v_state, v_wdesk, v_cause, v_payload, v_created
            FROM wake WHERE type = 'wake' AND id = v_wid AND state <> 'taken'
              AND (cause = 'expired' OR created >= v_cut) FOR UPDATE;
          IF v_state IS NOT NULL THEN
            SAVEPOINT mill_edge;
            BEGIN
              -- Only the refusal from mill_transition_put (SQLSTATE 45000); a lock wait, a
              -- deadlock or an FK error is not a refusal and ends the call.
              DECLARE EXIT HANDLER FOR SQLSTATE '45000'
              BEGIN
                ROLLBACK TO SAVEPOINT mill_edge;
                SET @mill_edge_refused = IFNULL(@mill_edge_refused, 0) + 1;
                SET v_bad = v_bad + 1;
              END;
              CALL mill_transition_put(
                'wake', v_wid, v_state, 'taken', 'wake_deliver', v_desk, 'office', NULL, NULL);
              UPDATE wake SET state = 'taken'
               WHERE type = 'wake' AND id = v_wid AND state <> 'taken'
                 AND (cause = 'expired' OR created >= v_cut);
              -- The row as it was handed over (state before taking), kept for the result.
              SET v_out = JSON_ARRAY_APPEND(v_out, '$', JSON_OBJECT(
                'id', v_wid, 'kind', v_cause, 'payload', v_payload,
                'outcome', v_state, 'created', v_created));
              SET v_ok = v_ok + 1;
            END;
            RELEASE SAVEPOINT mill_edge;
          END IF;
        END IF;
        SET v_i = v_i + 1;
      END WHILE;
    END IF;
    IF v_ok = 0 AND v_bad > 0 THEN
      SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = 'mill_transition_put: unknown (activity_type, from_state, to_state, reason)';
    END IF;
    -- Result after the loop, from the rows taken only: a skipped row is not handed out.
    SELECT j.id, j.kind, j.payload, j.outcome, j.created
      FROM JSON_TABLE(v_out, '$[*]' COLUMNS (
             id BIGINT UNSIGNED PATH '$.id',
             kind VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin PATH '$.kind',
             payload JSON PATH '$.payload',
             outcome VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin PATH '$.outcome',
             created DATETIME(6) PATH '$.created')) j
     ORDER BY j.id;
  END IF;
END //

CREATE PROCEDURE mill_push_expire()
BEGIN
  DECLARE v_cut DATETIME(6);
  DECLARE v_gone INT DEFAULT 0;
  DECLARE v_lock BIGINT UNSIGNED;
  DECLARE EXIT HANDLER FOR SQLEXCEPTION
  BEGIN
    ROLLBACK;
    RESIGNAL;
  END;
  SET v_cut = CURRENT_TIMESTAMP(6) - INTERVAL 7 DAY;
  SET @mill_edge_refused = 0;
  IF @mill_req_tx IS NULL THEN START TRANSACTION; END IF;

  -- card 1099: the rows the roll-up below actually expired (a refused row stays and is not
  -- counted, so the next run does not count it twice). The summary reads this, after the roll-up.
  CREATE TEMPORARY TABLE IF NOT EXISTS mill_expire_gone (
    desk_id BIGINT UNSIGNED NOT NULL,
    cause   VARCHAR(16) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    state   VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    created DATETIME(6) NOT NULL
  ) ENGINE=InnoDB;
  DELETE FROM mill_expire_gone;
  -- Lock order: the summary's activity row reads name 1 (roster FK) after the roll-up locks
  -- wakes; take it shared first, as mill_mail_delete takes its names before its wakes.
  SELECT COUNT(*) INTO v_lock FROM name WHERE id = 1 FOR SHARE;

  -- Card 1456: each row the roll-up removes ends expired in the log first, from the state it was in.
  -- card 1099: per-row lock by primary key, CALL, then delete only a row that logged.
  BEGIN
    DECLARE v_wakes JSON;
    DECLARE v_wid BIGINT UNSIGNED;
    DECLARE v_i INT DEFAULT 0;
    DECLARE v_n INT DEFAULT 0;
    DECLARE v_lock BIGINT UNSIGNED;
    DECLARE v_state VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin;
    DECLARE v_wdesk BIGINT UNSIGNED;
    DECLARE v_cause VARCHAR(16) CHARACTER SET ascii COLLATE ascii_bin;
    DECLARE v_created DATETIME(6);
    SET v_gone = 0;
    SELECT JSON_ARRAYAGG(o.id) INTO v_wakes FROM (
      SELECT id FROM wake
       WHERE created < v_cut
         AND cause IN ('hint', 'mail', 'receipt')
         AND state <> 'taken'
       ORDER BY id LIMIT 18446744073709551615) AS o;
    IF v_wakes IS NOT NULL THEN
      SET v_n = JSON_LENGTH(v_wakes);
      WHILE v_i < v_n DO
        SET v_wid = CAST(JSON_UNQUOTE(JSON_EXTRACT(v_wakes, CONCAT('$[', v_i, ']'))) AS UNSIGNED);
        IF v_wid IS NOT NULL AND v_wid <> 0 THEN
          -- Lock order (card 1099): the row's desk seat shared, then the wake exclusive.
          SET v_wdesk = NULL;
          SELECT desk_id INTO v_wdesk FROM wake WHERE type = 'wake' AND id = v_wid;
          IF v_wdesk IS NOT NULL THEN
            SELECT COUNT(*) INTO v_lock FROM seat WHERE desk_id = v_wdesk FOR SHARE;
          END IF;
          SELECT COUNT(*) INTO v_lock FROM wake WHERE type = 'wake' AND id = v_wid FOR UPDATE;
          SET v_state = NULL;
          SELECT state, desk_id, cause, created INTO v_state, v_wdesk, v_cause, v_created
            FROM wake WHERE type = 'wake' AND id = v_wid AND state <> 'taken'
              AND created < v_cut AND cause IN ('hint', 'mail', 'receipt') FOR UPDATE;
          IF v_state IS NOT NULL THEN
            SAVEPOINT mill_edge;
            BEGIN
              DECLARE EXIT HANDLER FOR SQLSTATE '45000'
              BEGIN
                ROLLBACK TO SAVEPOINT mill_edge;
                SET @mill_edge_refused = IFNULL(@mill_edge_refused, 0) + 1;
              END;
              CALL mill_transition_put(
                'wake', v_wid, v_state, 'expired', 'wake_expire', v_wdesk, 'office', NULL, NULL);
              DELETE FROM wake WHERE type = 'wake' AND id = v_wid AND state <> 'taken';
              -- Counted for the summary only once it logged and left (rolled back with it).
              INSERT INTO mill_expire_gone (desk_id, cause, state, created)
              VALUES (v_wdesk, v_cause, v_state, v_created);
              SET v_gone = v_gone + 1;
            END;
            RELEASE SAVEPOINT mill_edge;
          END IF;
        END IF;
        SET v_i = v_i + 1;
      END WHILE;
    END IF;
  END;

  -- One expired marker per desk. Later windows add counts.
  UPDATE wake AS e
  JOIN (
    SELECT id FROM (
      SELECT MIN(id) AS id
        FROM wake
       WHERE cause = 'expired'
         AND state <> 'taken'
       GROUP BY desk_id
    ) AS keep_one
  ) AS one ON one.id = e.id
  JOIN (
    SELECT desk_id, n_hint, n_mail, n_receipt, n_missed, n_error, w_start
      FROM (
        SELECT desk_id,
               CAST(SUM(cause = 'hint') AS UNSIGNED) AS n_hint,
               CAST(SUM(cause = 'mail') AS UNSIGNED) AS n_mail,
               CAST(SUM(cause = 'receipt') AS UNSIGNED) AS n_receipt,
               CAST(SUM(state = 'missed') AS UNSIGNED) AS n_missed,
               CAST(SUM(state IN ('error', 'retry_armed')) AS UNSIGNED) AS n_error,
               MIN(created) AS w_start
          FROM mill_expire_gone
         GROUP BY desk_id
      ) AS grouped
  ) AS s ON s.desk_id = e.desk_id
     SET e.created = CURRENT_TIMESTAMP(6),
         e.payload = JSON_OBJECT(
           'window_start', DATE_FORMAT(
             LEAST(
               IFNULL(
                 CAST(JSON_UNQUOTE(JSON_EXTRACT(e.payload, '$.window_start')) AS DATETIME(6)),
                 s.w_start
               ),
               s.w_start
             ),
             '%Y-%m-%d %H:%i:%s.%f'
           ),
           'window_end', DATE_FORMAT(v_cut, '%Y-%m-%d %H:%i:%s.%f'),
           'hint', IFNULL(CAST(JSON_EXTRACT(e.payload, '$.hint') AS UNSIGNED), 0) + s.n_hint,
           'mail', IFNULL(CAST(JSON_EXTRACT(e.payload, '$.mail') AS UNSIGNED), 0) + s.n_mail,
           'receipt', IFNULL(CAST(JSON_EXTRACT(e.payload, '$.receipt') AS UNSIGNED), 0) + s.n_receipt,
           'missed', IFNULL(CAST(JSON_EXTRACT(e.payload, '$.missed') AS UNSIGNED), 0) + s.n_missed,
           'error', IFNULL(CAST(JSON_EXTRACT(e.payload, '$.error') AS UNSIGNED), 0) + s.n_error
         )
   WHERE e.cause = 'expired' AND e.state <> 'taken';

  -- New expired markers need activity+wake rows
  BEGIN
    DECLARE done INT DEFAULT 0;
    DECLARE d BIGINT UNSIGNED;
    DECLARE n_hint INT UNSIGNED;
    DECLARE n_mail INT UNSIGNED;
    DECLARE n_receipt INT UNSIGNED;
    DECLARE n_missed INT UNSIGNED;
    DECLARE n_error INT UNSIGNED;
    DECLARE w_start DATETIME(6);
    DECLARE v_id BIGINT UNSIGNED;
    DECLARE cur CURSOR FOR
      SELECT s.desk_id, s.n_hint, s.n_mail, s.n_receipt, s.n_missed, s.n_error, s.w_start
        FROM (
          SELECT desk_id,
                 CAST(SUM(cause = 'hint') AS UNSIGNED) AS n_hint,
                 CAST(SUM(cause = 'mail') AS UNSIGNED) AS n_mail,
                 CAST(SUM(cause = 'receipt') AS UNSIGNED) AS n_receipt,
                 CAST(SUM(state = 'missed') AS UNSIGNED) AS n_missed,
                 CAST(SUM(state IN ('error', 'retry_armed')) AS UNSIGNED) AS n_error,
                 MIN(created) AS w_start
            FROM mill_expire_gone
           GROUP BY desk_id
        ) AS s
       WHERE NOT EXISTS (
         SELECT 1 FROM wake AS already
          WHERE already.desk_id = s.desk_id AND already.cause = 'expired'
            AND already.state <> 'taken'
       );
    DECLARE CONTINUE HANDLER FOR NOT FOUND SET done = 1;
    OPEN cur;
    read_loop: LOOP
      FETCH cur INTO d, n_hint, n_mail, n_receipt, n_missed, n_error, w_start;
      IF done THEN LEAVE read_loop; END IF;
      -- card 1099: the summary wake, its activity row and its two transitions are one unit. A
      -- refused edge rolls back all four, so no summary row is left without its log rows.
      SAVEPOINT mill_edge;
      BEGIN
      DECLARE EXIT HANDLER FOR SQLSTATE '45000'
      BEGIN
        ROLLBACK TO SAVEPOINT mill_edge;
        SET @mill_edge_refused = IFNULL(@mill_edge_refused, 0) + 1;
      END;
      -- Card 1113: payload first, as mill_push_put.
      INSERT INTO wake (type, desk_id, cause, state, payload)
      VALUES (
        'wake', d, 'expired', 'missed',
        JSON_OBJECT(
          'window_start', DATE_FORMAT(w_start, '%Y-%m-%d %H:%i:%s.%f'),
          'window_end', DATE_FORMAT(v_cut, '%Y-%m-%d %H:%i:%s.%f'),
          'hint', n_hint,
          'mail', n_mail,
          'receipt', n_receipt,
          'missed', n_missed,
          'error', n_error
        )
      );
      SET v_id = LAST_INSERT_ID();
      INSERT INTO activity (type, id, desk_id, roster_id, act)
      VALUES ('wake', v_id, 0, 1, 'ring');
      -- Card 1456: the summary is born queued then missed, as mill_push_put writes a missed wake.
      CALL mill_transition_put('wake', v_id, 'none', 'queued', 'wake_queue', d, 'office', NULL, NULL);
      CALL mill_transition_put('wake', v_id, 'queued', 'missed', 'wake_owed', d, 'office', NULL, NULL);
      END;
      RELEASE SAVEPOINT mill_edge;
    END LOOP;
    CLOSE cur;
  END;

  -- orphaned activity rows for deleted wakes: leave for now (RESTRICT would block;
  -- delete wake first only when no FK from wake to activity... we have FK wake->activity,
  -- so DELETE wake is fine; activity rows remain as history.
  IF @mill_req_tx IS NULL THEN COMMIT; END IF;
  SELECT v_gone AS deleted, DATE_FORMAT(v_cut, '%Y-%m-%d %H:%i:%s.%f') AS cut;
END //

DELIMITER ;
