-- 按英雄和分路统计上场人次。未指定的筛选参数绑定为 NULL。
WITH appearances_by_lane AS (
    SELECT l.hero_id, NULLIF(trim(l.position_name), '') AS position_name,
           count(*) AS appearances
    FROM lineups AS l
    JOIN games AS g USING (game_id)
    WHERE (:hero_id IS NULL OR l.hero_id = :hero_id)
      AND (:hero_name IS NULL OR l.hero_name = :hero_name)
      AND (:league_id IS NULL OR g.league_id = :league_id)
      AND (:league_name IS NULL
           OR replace(replace(g.league_name, ' ', ''), '年', '') = :league_name COLLATE NOCASE)
      AND (:start IS NULL OR date(g.series_start) >= :start)
      AND (:end IS NULL OR date(g.series_start) <= :end)
    GROUP BY l.hero_id, NULLIF(trim(l.position_name), '')
), totals AS (
    SELECT *,
           sum(appearances) OVER hero AS total_appearances,
           sum(CASE WHEN position_name IS NULL THEN appearances ELSE 0 END) OVER hero
               AS missing_appearances
    FROM appearances_by_lane
    WINDOW hero AS (PARTITION BY hero_id)
)
SELECT hero_id, position_name, appearances, total_appearances,
       total_appearances - missing_appearances AS known_appearances,
       missing_appearances,
       CASE WHEN position_name IS NOT NULL
            THEN 1.0 * appearances / NULLIF(total_appearances - missing_appearances, 0)
       END AS share_of_known
FROM totals
ORDER BY hero_id, position_name IS NULL, appearances DESC, position_name;
