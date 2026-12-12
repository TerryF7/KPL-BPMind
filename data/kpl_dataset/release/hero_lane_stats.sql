-- 先限定英雄。按 ID 查询走 lineup_hero 索引，按名称或全量查询只读一次阵容。
-- 未指定的筛选参数绑定为 NULL。只比较同局同阵营的其他英雄，保留盲选镜像。
WITH selected AS (
    SELECT game_id, camp, hero_id, position_name FROM lineups
    WHERE hero_id = :hero_id AND (:hero_name IS NULL OR hero_name = :hero_name)
    UNION ALL
    SELECT game_id, camp, hero_id, position_name FROM lineups
    WHERE :hero_id IS NULL AND (:hero_name IS NULL OR hero_name = :hero_name)
), appearances AS (
    SELECT l.game_id, l.camp, l.hero_id,
           NULLIF(NULLIF(trim(l.position_name), ''), '未知') AS lane
    FROM selected AS l JOIN games AS g USING (game_id)
    WHERE (:league_id IS NULL OR g.league_id = :league_id)
      AND (:league_name IS NULL
           OR replace(replace(g.league_name, ' ', ''), '年', '') = :league_name COLLATE NOCASE)
      AND (:start IS NULL OR date(g.series_start) >= :start)
      AND (:end IS NULL OR date(g.series_start) <= :end)
), appearances_by_lane AS (
    SELECT a.hero_id, a.lane AS position_name, count(*) AS appearances,
           sum(EXISTS (
               SELECT 1 FROM lineups AS other
               WHERE other.game_id = a.game_id AND other.camp = a.camp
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
