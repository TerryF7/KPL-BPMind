-- 未指定的筛选参数绑定为 NULL。只比较同局同阵营的其他英雄，保留盲选镜像。
WITH appearances AS (
    SELECT l.game_key, l.camp, l.hero_id,
           NULLIF(NULLIF(trim(l.position_name), ''), '未知') AS lane
    FROM leagues AS e {join} matches AS m USING (league_id)
    {join} games USING (match_key) {join} lineups AS l USING (game_key)
    WHERE (:hero_id IS NULL OR l.hero_id = :hero_id)
      AND (:hero_name IS NULL OR l.hero_name = :hero_name)
      AND (:league_id IS NULL OR e.league_id = :league_id)
      AND (:league_name IS NULL
           OR replace(replace(e.league_name, ' ', ''), '年', '') = :league_name COLLATE NOCASE)
      AND (:start IS NULL OR date(m.start_time) >= :start)
      AND (:end IS NULL OR date(m.start_time) <= :end)
), appearances_by_lane AS (
    SELECT a.hero_id, a.lane AS position_name, count(*) AS appearances,
           sum(EXISTS (
               SELECT 1 FROM lineups AS other
               WHERE other.game_key = a.game_key AND other.camp = a.camp
                 AND other.hero_id <> a.hero_id AND trim(other.position_name) = a.lane
           )) AS repeated_lane_appearances
    FROM appearances AS a
    GROUP BY a.lane, a.hero_id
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
       END AS share_of_known,
       repeated_lane_appearances
FROM totals
ORDER BY hero_id, position_name IS NULL, appearances DESC, position_name;
