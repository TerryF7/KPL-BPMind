-- 一行对应一条有原始赛程标记的小局。同一次移场会同时影响原场和目标场。
-- 仅识别已核验且仍与当前库一致的修订。未知标记或新增组合继续待核。
CREATE VIEW IF NOT EXISTS schedule_issues AS
WITH moves AS (
    SELECT c.game_id, c.old_value AS old_match
    FROM data_corrections AS c JOIN games AS g USING (game_id)
    WHERE g.issue_flags = 'duplicate_game_number,score_slot_count_mismatch'
      AND EXISTS (
          SELECT 1 FROM games AS previous
          WHERE previous.match_id = c.old_value AND previous.league_id = g.league_id
            AND previous.issue_flags = 'score_slot_count_mismatch'
      )
      AND c.target = 'games' AND c.row_key = '' AND c.field = 'match_id'
      AND c.new_value = g.match_id AND c.old_value <> c.new_value AND c.old_value <> ''
      AND trim(c.source_url) <> ''
)
SELECT g.game_id, g.match_id, g.issue_flags,
       CASE g.issue_flags
           WHEN 'duplicate_game_number' THEN EXISTS (
               SELECT 1 FROM data_corrections AS c
               WHERE c.game_id = g.game_id AND c.target = 'games' AND c.row_key = ''
                 AND c.field = 'game_number' AND c.new_value = CAST(g.game_number AS TEXT)
                 AND c.old_value <> c.new_value AND trim(c.source_url) <> ''
           )
           WHEN 'score_slot_count_mismatch' THEN EXISTS (
               SELECT 1 FROM moves WHERE g.match_id = old_match
           )
           WHEN 'duplicate_game_number,score_slot_count_mismatch' THEN EXISTS (
               SELECT 1 FROM moves WHERE moves.game_id = g.game_id
           )
           ELSE 0
       END AS resolved
FROM games AS g
WHERE g.issue_flags IS NOT NULL AND g.issue_flags <> '';
