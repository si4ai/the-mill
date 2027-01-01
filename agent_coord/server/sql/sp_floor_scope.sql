-- One SELECT for one wall scope and one displayed part.
-- p_kind: role | lan. p_id: a role name, or a join.lan_ip. p_part: agents|mail|todos|holds|scores|events.
-- Desks in scope are loaded once into session temp mill_floor_desk. Each part reads that set once.

DROP PROCEDURE IF EXISTS mill_floor_scope_load;

DELIMITER //
CREATE PROCEDURE mill_floor_scope_load(
  IN p_kind VARCHAR(16),
  IN p_id   VARCHAR(64)
)
BEGIN
  DECLARE v_role BIGINT UNSIGNED DEFAULT NULL;
  -- The caller creates mill_floor_desk so the rows stay visible after this procedure returns.
  IF p_kind = 'role' THEN
    SET v_role = (
      SELECT id FROM name WHERE type = 'roster' AND name = p_id AND deleted IS NULL LIMIT 1
    );
  END IF;
  DELETE FROM mill_floor_desk;
  INSERT IGNORE INTO mill_floor_desk (desk_id)
  SELECT h.desk_id
    FROM seat h
   WHERE p_kind = 'lan' AND h.lan_ip = p_id
  UNION ALL
  SELECT h.desk_id
    FROM seat h
    JOIN member mr ON mr.name_id = v_role AND mr.desk_id = h.desk_id
   WHERE p_kind = 'role' AND v_role IS NOT NULL;
END //
DELIMITER ;

DROP PROCEDURE IF EXISTS mill_floor_part;

DELIMITER //
CREATE PROCEDURE mill_floor_part(
  IN p_kind VARCHAR(16),
  IN p_id   VARCHAR(64),
  IN p_part VARCHAR(16)
)
BEGIN
  DECLARE v_now DATETIME(6);
  -- Read the clock once: MILL_NOW() inside WHERE is NOT DETERMINISTIC and stops a range read.
  SET v_now = MILL_NOW();
  CREATE TEMPORARY TABLE IF NOT EXISTS mill_floor_desk (
    desk_id BIGINT UNSIGNED NOT NULL PRIMARY KEY
  );
  CALL mill_floor_scope_load(p_kind, p_id);
  -- Each part JOINs mill_floor_desk (PK desk_id) once; MySQL allows one reference
  -- to a temporary table per statement.
  IF p_part = 'agents' THEN
    SELECT
      IFNULL(dsk.name, '') AS owner, IFNULL(dsk.type, '') AS owner_type,
      -- Card 1207: how many doings (live tw runs) the desk is running; no focus text, no waiting_on.
      (SELECT COUNT(*) FROM doing g WHERE g.desk_id = h.desk_id AND (SELECT COUNT(*) FROM transition e
                     WHERE e.activity_type = 'doing' AND e.activity_id = g.id
                       AND e.to_state IN ('finished', 'failed', 'stale', 'cleared')) = 0) AS doing_n,
      IF(h.time_connect IS NOT NULL AND (h.time_disconnect IS NULL OR h.time_connect >= h.time_disconnect), 1, 0) AS alive,
      IFNULL(h.lan_ip, '') AS lan_ip,
      '' AS roster_id,
      '' AS role,
      '' AS root,
      DATE_FORMAT(h.updated, '%Y-%m-%dT%H:%i:%s') AS heartbeat
    FROM seat h
    JOIN name dsk ON dsk.id = h.desk_id AND dsk.deleted IS NULL AND dsk.type = 'desk'
    LEFT JOIN mill_floor_desk fd ON fd.desk_id = h.desk_id
    WHERE h.token_hash IS NOT NULL AND h.token_hash <> ''
      AND (
        (p_kind = 'lan' AND h.lan_ip = p_id AND (
            (h.time_connect IS NOT NULL AND (h.time_disconnect IS NULL OR h.time_connect >= h.time_disconnect))
            OR (h.time_disconnect IS NOT NULL
                AND h.time_disconnect >= v_now - INTERVAL 1 DAY
                AND (h.time_connect IS NULL OR h.time_disconnect > h.time_connect))
        ))
        OR (p_kind = 'role' AND fd.desk_id IS NOT NULL)
      )
    ORDER BY dsk.name;
  ELSEIF p_part = 'mail' THEN
    -- Letters in scope (sender or any dest desk), newest 500 letters. One row per letter;
    -- every dest of that letter rides along in dests (JSON_ARRAYAGG), so no per-letter dest read.
    CREATE TEMPORARY TABLE IF NOT EXISTS mill_floor_mail (
      id BIGINT UNSIGNED NOT NULL PRIMARY KEY
    );
    DELETE FROM mill_floor_mail;
    INSERT IGNORE INTO mill_floor_mail (id)
    SELECT m.id FROM mill_floor_desk d JOIN mail m ON m.desk_id = d.desk_id;
    INSERT IGNORE INTO mill_floor_mail (id)
    SELECT t.id FROM mill_floor_desk d JOIN mail_to t ON t.desk_id = d.desk_id AND t.type = 'mail';
    SELECT m.id AS id,
      IFNULL(ANY_VALUE(affn.name), '') AS roster_id, IFNULL(ANY_VALUE(affn.type), '') AS roster_id_type,
      IFNULL(ANY_VALUE(srcn.name), '') AS src, IFNULL(ANY_VALUE(srcn.type), '') AS src_type,
      IFNULL(ANY_VALUE(m.body), '') AS body,
      'note' AS kind,
      DATE_FORMAT(ANY_VALUE(m.created), '%Y-%m-%dT%H:%i:%s') AS at,
      MAX(IFNULL(t.receipt, 0)) AS human_required,
      JSON_ARRAYAGG(JSON_OBJECT(
        'desk_id', t.desk_id, 'desk', dstn.name, 'desk_type', dstn.type, 'receipt', t.receipt
      )) AS dests
    FROM (SELECT id FROM mill_floor_mail ORDER BY id DESC LIMIT 500) s
    JOIN mail m ON m.id = s.id
    JOIN mail_to t ON t.type = 'mail' AND t.id = m.id
    LEFT JOIN name srcn ON srcn.id = m.desk_id
    LEFT JOIN name dstn ON dstn.id = t.desk_id
    LEFT JOIN name affn ON affn.id = m.roster_id
    GROUP BY m.id
    ORDER BY m.id DESC;
  ELSEIF p_part = 'todos' THEN
    SELECT t.id AS id,
      CAST(t.id AS CHAR) AS need_id,  -- need_id = card id
      IFNULL(t.status, 'open') AS status,
      -- card 1133: the text is t.body and the rest t.meta; a row not yet split keeps the whole document in body.
      IFNULL(JSON_UNQUOTE(JSON_EXTRACT(MILL_TODO_DOC(t.body, t.meta), '$.doing')), '') AS doing,
      IF(t.meta IS NOT NULL, t.body,
         IF(LEFT(t.body, 1) = '{', IFNULL(JSON_UNQUOTE(JSON_EXTRACT(t.body, '$.detail')), ''), IFNULL(t.body, ''))) AS detail,
      IFNULL(JSON_UNQUOTE(JSON_EXTRACT(MILL_TODO_DOC(t.body, t.meta), '$.progress')), '') AS progress,
      IFNULL(sn.name, '') AS assigned, IFNULL(sn.type, '') AS assigned_type,
      IFNULL(cn.name, '') AS creator, IFNULL(cn.type, '') AS creator_type,
      IFNULL(an.name, '') AS roster_id, IFNULL(an.type, '') AS roster_id_type
    FROM (
      SELECT DISTINCT tt.id
        FROM mill_floor_desk d
        JOIN todo tt ON tt.assigned_id = d.desk_id OR tt.creator_id = d.desk_id
    ) s
    JOIN todo t ON t.id = s.id
    LEFT JOIN name sn ON sn.id = t.assigned_id
    LEFT JOIN name cn ON cn.id = t.creator_id
    LEFT JOIN name an ON an.id = t.roster_id
    -- card 1258: a retired card is off the wall, as in mill_todo_select (one activity row per card: PK).
    LEFT JOIN activity ra ON ra.type = 'todo' AND ra.id = t.id
    WHERE ra.deleted IS NULL
    ORDER BY t.updated DESC
    LIMIT 200;
  ELSEIF p_part = 'holds' THEN
    SELECT
      IFNULL(rn.name, '') AS resource, IFNULL(rn.type, '') AS resource_type,
      IFNULL(dn.name, '') AS owner, IFNULL(dn.type, '') AS owner_type,
      IFNULL(an.name, '') AS roster_id, IFNULL(an.type, '') AS roster_id_type,
      0 AS holder_dead
    FROM hold h
    LEFT JOIN activity act ON act.type = 'hold' AND act.id = h.id
    LEFT JOIN name dn ON dn.id = h.desk_id
    LEFT JOIN name an ON an.id = act.roster_id
    LEFT JOIN name rn ON rn.id = h.resource_id
    JOIN mill_floor_desk fd ON fd.desk_id = h.desk_id
    ORDER BY h.updated DESC
    LIMIT 200;
  ELSEIF p_part = 'scores' THEN
    SELECT
      IFNULL(dn.name, '') AS owner, IFNULL(dn.type, '') AS owner_type,
      IFNULL(s.kpi, '') AS kpi,
      IFNULL(CAST(lp.value AS CHAR), '') AS value,
      IFNULL(JSON_UNQUOTE(JSON_EXTRACT(s.meta, '$.target')), '') AS target,
      IFNULL(lp.note, '') AS note,
      IFNULL(an.name, '') AS roster_id, IFNULL(an.type, '') AS roster_id_type
    FROM score s
    LEFT JOIN name dn ON dn.id = s.desk_id
    -- card 1258: one row per score. The roster is the wall's role on a role wall; on a lan wall it is
    -- the desk's lowest-id roster other than Office, else Office (a join to member gave one row per roster).
    LEFT JOIN name an ON an.id = IF(p_kind = 'role',
      (SELECT rr.id FROM name rr WHERE rr.type = 'roster' AND rr.name = p_id AND rr.deleted IS NULL LIMIT 1),
      IFNULL((SELECT MIN(mb.name_id) FROM member mb WHERE mb.desk_id = s.desk_id AND mb.name_id <> 1),
             (SELECT MIN(mb.name_id) FROM member mb WHERE mb.desk_id = s.desk_id)))
    LEFT JOIN score_point lp ON lp.id = (
      SELECT p2.id FROM score_point p2 WHERE p2.score_id = s.id
      ORDER BY p2.created DESC, p2.id DESC LIMIT 1)
    JOIN mill_floor_desk fd ON fd.desk_id = s.desk_id
    -- card 1258: a retired or deleted score is off the wall, as in mill_score_points (activity PK: one row).
    LEFT JOIN activity ra ON ra.type = 'score' AND ra.id = s.id
    WHERE ra.deleted IS NULL
    ORDER BY s.updated DESC
    LIMIT 200;
  ELSEIF p_part = 'events' THEN
    -- Wall contract (letter 3227): state stays sent/deleted/NULL as before; act is separate.
    SELECT a.id AS id,
      a.type AS kind,
      a.type AS type,
      DATE_FORMAT(a.updated, '%Y-%m-%dT%H:%i:%s') AS at,
      IFNULL(dn.name, '') AS owner, IFNULL(dn.type, '') AS owner_type,
      IFNULL(an.name, '') AS roster_id, IFNULL(an.type, '') AS roster_id_type,
      a.act AS act,
      CASE
        WHEN a.deleted IS NOT NULL THEN 'deleted'
        WHEN a.type = 'mail' AND m.id IS NOT NULL THEN 'sent'
        ELSE NULL
      END AS state,
      a.bytes AS bytes,
      1 AS items
    FROM activity a
    LEFT JOIN name dn ON dn.id = a.desk_id
    LEFT JOIN name an ON an.id = a.roster_id
    LEFT JOIN mail m ON a.type = 'mail' AND m.id = a.id
    JOIN mill_floor_desk fd ON fd.desk_id = a.desk_id
    ORDER BY a.updated DESC
    LIMIT 120;
  END IF;
END //
DELIMITER ;


-- Cheap per-part fingerprint. Same scope predicates as mill_floor_part.
-- p_kind: role | lan | project. p_id: role name, lan_ip, or project name. p_part: agents|mail|todos|holds|scores|events|trees.
-- Trees on lan/role: fixed empty material until trees join the SP. Project trees use light structure stats.

DROP PROCEDURE IF EXISTS mill_floor_fp;

DELIMITER //
CREATE PROCEDURE mill_floor_fp(
  IN p_kind VARCHAR(16),
  IN p_id   VARCHAR(64),
  IN p_part VARCHAR(16)
)
BEGIN
  DECLARE v_proj BIGINT UNSIGNED DEFAULT NULL;
  DECLARE v_now DATETIME(6);

  -- Read the clock once: MILL_NOW() inside WHERE is NOT DETERMINISTIC and stops a range read.
  SET v_now = MILL_NOW();
  IF p_kind <> 'project' THEN
    CREATE TEMPORARY TABLE IF NOT EXISTS mill_floor_desk (
      desk_id BIGINT UNSIGNED NOT NULL PRIMARY KEY
    );
    CALL mill_floor_scope_load(p_kind, p_id);
  END IF;

  IF p_kind = 'project' THEN
    IF IFNULL(p_id, '') <> '' THEN
      -- A poll names a roster that may already be trashed. MILL_NAME_GET
      -- signals on trashed, which refuses a new write. This read keeps the id
      -- so the fingerprint of rows that still point at the roster can move.
      SELECT id INTO v_proj FROM name
       WHERE type = 'roster' AND name = TRIM(p_id)
       LIMIT 1;
    END IF;
    IF p_part = 'mail' THEN
      SELECT 'mail' AS part, MILL_FP(CONCAT_WS(':',
        COUNT(DISTINCT m.id),
        IFNULL(MAX(m.id), 0),
        IFNULL(DATE_FORMAT(MAX(m.created), '%Y%m%d%H%i%s%f'), '0'),
        IFNULL(DATE_FORMAT(MAX(t.opened), '%Y%m%d%H%i%s%f'), '0'),
        IFNULL(MAX(t.receipt), 0)
      )) AS fp
      FROM mail m
      JOIN mail_to t ON t.type = 'mail' AND t.id = m.id
      WHERE v_proj IS NOT NULL
        AND m.roster_id = v_proj;
    ELSEIF p_part = 'trees' THEN
      SELECT 'trees' AS part, MILL_FP(CONCAT_WS(':',
        COUNT(*),
        IFNULL(SUM(t.lft) + SUM(t.rgt), 0),
        IFNULL(MAX(t.id), 0)
      )) AS fp
      FROM tree t
      JOIN activity a ON a.type = t.type AND a.id = t.id
      WHERE v_proj IS NOT NULL AND a.roster_id = v_proj;
    ELSEIF p_part = 'todos' THEN
      SELECT 'todos' AS part, MILL_FP(CONCAT_WS(':',
        COUNT(*),
        IFNULL(MAX(t.id), 0),
        IFNULL(DATE_FORMAT(MAX(t.updated), '%Y%m%d%H%i%s%f'), '0')
      )) AS fp
      FROM todo t
      WHERE v_proj IS NOT NULL AND t.roster_id = v_proj;
    ELSEIF p_part = 'agents' THEN
      SELECT 'agents' AS part, MILL_FP(CONCAT_WS(':',
        COUNT(*),
        IFNULL(MAX(h.id), 0),
        IFNULL(DATE_FORMAT(MAX(h.updated), '%Y%m%d%H%i%s%f'), '0')
      )) AS fp
      FROM seat h
      WHERE h.token_hash IS NOT NULL AND h.token_hash <> ''
        AND v_proj IS NOT NULL
        AND EXISTS (
          SELECT 1 FROM member mr
          WHERE mr.desk_id = h.desk_id AND mr.name_id = v_proj
        );
    ELSEIF p_part = 'scores' THEN
      SELECT 'scores' AS part, MILL_FP(CONCAT_WS(':',
        COUNT(*),
        IFNULL(MAX(s.id), 0),
        IFNULL(DATE_FORMAT(MAX(s.updated), '%Y%m%d%H%i%s%f'), '0')
      )) AS fp
      FROM score s
      JOIN member m ON m.desk_id = s.desk_id AND m.name_id = v_proj
      WHERE v_proj IS NOT NULL
        -- card 1258: live scores only, so a retire (an activity write) moves the fp.
        AND NOT EXISTS (SELECT 1 FROM activity ra
                         WHERE ra.type = 'score' AND ra.id = s.id AND ra.deleted IS NOT NULL);
    ELSEIF p_part = 'holds' THEN
      SELECT 'holds' AS part, MILL_FP(CONCAT_WS(':',
        COUNT(*),
        IFNULL(MAX(h.id), 0),
        IFNULL(DATE_FORMAT(MAX(h.updated), '%Y%m%d%H%i%s%f'), '0')
      )) AS fp
      FROM hold h
      WHERE v_proj IS NOT NULL AND h.desk_id IS NOT NULL;
    ELSEIF p_part = 'events' THEN
      SELECT 'events' AS part, MILL_FP(CONCAT_WS(':',
        COUNT(*),
        IFNULL(MAX(a.id), 0),
        IFNULL(DATE_FORMAT(MAX(a.updated), '%Y%m%d%H%i%s%f'), '0')
      )) AS fp
      FROM activity a
      WHERE v_proj IS NOT NULL AND a.roster_id = v_proj;
    ELSE
      SELECT IFNULL(p_part, '') AS part, MILL_FP('') AS fp;
    END IF;
  ELSEIF p_part = 'trees' THEN
    SELECT 'trees' AS part, MILL_FP('trees:0') AS fp;
  ELSEIF p_part = 'agents' THEN
    SELECT 'agents' AS part, MILL_FP(CONCAT_WS(':',
      COUNT(*),
      IFNULL(MAX(h.id), 0),
      IFNULL(DATE_FORMAT(MAX(h.updated), '%Y%m%d%H%i%s%f'), '0')
    )) AS fp
    FROM seat h
    JOIN name dsk ON dsk.id = h.desk_id AND dsk.deleted IS NULL AND dsk.type = 'desk'
    WHERE h.token_hash IS NOT NULL AND h.token_hash <> ''
      AND (
        (p_kind = 'lan' AND h.lan_ip = p_id AND (
            (h.time_connect IS NOT NULL AND (h.time_disconnect IS NULL OR h.time_connect >= h.time_disconnect))
            OR (h.time_disconnect IS NOT NULL
                AND h.time_disconnect >= v_now - INTERVAL 1 DAY
                AND (h.time_connect IS NULL OR h.time_disconnect > h.time_connect))
        ))
        OR (p_kind = 'role' AND h.desk_id IN (SELECT desk_id FROM mill_floor_desk))
      );
  ELSEIF p_part = 'mail' THEN
    SELECT 'mail' AS part, MILL_FP(CONCAT_WS(':',
      COUNT(DISTINCT m.id),
      IFNULL(MAX(m.id), 0),
      IFNULL(DATE_FORMAT(MAX(m.created), '%Y%m%d%H%i%s%f'), '0'),
      IFNULL(DATE_FORMAT(MAX(t.opened), '%Y%m%d%H%i%s%f'), '0'),
      IFNULL(MAX(t.receipt), 0)
    )) AS fp
    FROM mail m
    JOIN mail_to t ON t.type = 'mail' AND t.id = m.id
    WHERE EXISTS (
      SELECT 1 FROM mill_floor_desk d
      WHERE d.desk_id = m.desk_id OR d.desk_id = t.desk_id);
  ELSEIF p_part = 'todos' THEN
    SELECT 'todos' AS part, MILL_FP(CONCAT_WS(':',
      COUNT(*),
      IFNULL(MAX(t.id), 0),
      IFNULL(DATE_FORMAT(MAX(t.updated), '%Y%m%d%H%i%s%f'), '0')
    )) AS fp
    FROM todo t
    WHERE EXISTS (
      SELECT 1 FROM mill_floor_desk d
      WHERE d.desk_id = t.assigned_id OR d.desk_id = t.creator_id);
  ELSEIF p_part = 'holds' THEN
    SELECT 'holds' AS part, MILL_FP(CONCAT_WS(':',
      COUNT(*),
      IFNULL(MAX(h.id), 0),
      IFNULL(DATE_FORMAT(MAX(h.updated), '%Y%m%d%H%i%s%f'), '0')
    )) AS fp
    FROM hold h
    WHERE h.desk_id IN (SELECT desk_id FROM mill_floor_desk);
  ELSEIF p_part = 'scores' THEN
    SELECT 'scores' AS part, MILL_FP(CONCAT_WS(':',
      COUNT(*),
      IFNULL(MAX(s.id), 0),
      IFNULL(DATE_FORMAT(MAX(s.updated), '%Y%m%d%H%i%s%f'), '0')
    )) AS fp
    FROM score s
    WHERE s.desk_id IN (SELECT desk_id FROM mill_floor_desk)
      -- card 1258: live scores only, so a retire (an activity write) moves the fp.
      AND NOT EXISTS (SELECT 1 FROM activity ra
                       WHERE ra.type = 'score' AND ra.id = s.id AND ra.deleted IS NOT NULL);
  ELSEIF p_part = 'events' THEN
    SELECT 'events' AS part, MILL_FP(CONCAT_WS(':',
      COUNT(*),
      IFNULL(MAX(a.id), 0),
      IFNULL(DATE_FORMAT(MAX(a.updated), '%Y%m%d%H%i%s%f'), '0')
    )) AS fp
    FROM activity a
    WHERE a.desk_id IN (SELECT desk_id FROM mill_floor_desk);
  ELSE
    SELECT IFNULL(p_part, '') AS part, MILL_FP('') AS fp;
  END IF;
END //
DELIMITER ;
