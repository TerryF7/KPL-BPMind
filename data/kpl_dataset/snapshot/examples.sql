-- 逐手复盘。默认取最新完赛系列赛中最近一局满足常规禁选数量条件的样本。
-- 要查指定局，可将下面的筛选条件换成 g.game_id = '1054884368_36_1790920656'。
-- source_order 是腾讯返回的数组位置。它不能单独证明每个动作的真实先后。
WITH chosen AS (
    SELECT g.game_id, g.game_number, g.blue_team_name, g.red_team_name, m.start_time, l.league_name
    FROM games g
    JOIN matches m ON m.match_id = g.match_id
    JOIN leagues l ON l.league_id = m.league_id
    WHERE m.status = 2 AND g.in_latest_schedule = 1 AND g.bp_status = 'count_complete'
    ORDER BY COALESCE(m.end_time, m.start_time) DESC, m.match_id DESC, g.game_number DESC, g.game_id DESC
    LIMIT 1
)
SELECT c.league_name, c.start_time AS series_start, c.game_number, c.game_id,
       v.game_version, v.game_version_label, v.base_season, v.version_status, a.source_order, a.camp,
       CASE a.camp WHEN 1 THEN c.blue_team_name WHEN 2 THEN c.red_team_name END AS acting_team, a.action,
       a.hero_id, a.hero_name
FROM chosen c
JOIN bp_actions a ON a.game_id = c.game_id
JOIN game_versions v ON v.game_id = c.game_id
ORDER BY a.source_order;

-- 赛事内英雄禁用率、选用率和总 BP 率。分母为该赛事满足常规禁选数量条件的小局。
-- 按英雄 ID 与小局去重，排除未取到详情、无 BP 或数量不足的小局，仅列样本中出现的英雄。
WITH eligible AS (
    SELECT m.league_id, g.game_id
    FROM games g JOIN matches m ON m.match_id = g.match_id
    WHERE g.bp_status = 'count_complete'
), denominators AS (
    SELECT league_id, COUNT(*) AS games FROM eligible GROUP BY league_id
), counts AS (
    SELECT e.league_id, a.hero_id, MAX(a.hero_name) AS hero_name,
           COUNT(DISTINCT CASE WHEN a.action = 'ban' THEN e.game_id END) AS ban_games,
           COUNT(DISTINCT CASE WHEN a.action = 'pick' THEN e.game_id END) AS pick_games,
           COUNT(DISTINCT e.game_id) AS bp_games
    FROM eligible e JOIN bp_actions a ON a.game_id = e.game_id
    WHERE a.hero_id IS NOT NULL AND a.action IN ('ban', 'pick')
    GROUP BY e.league_id, a.hero_id
)
SELECT l.league_name, c.hero_id, c.hero_name, d.games AS eligible_games,
       c.ban_games, c.pick_games, c.bp_games,
       ROUND(100.0 * c.ban_games / d.games, 2) AS ban_pct,
       ROUND(100.0 * c.pick_games / d.games, 2) AS pick_pct,
       ROUND(100.0 * c.bp_games / d.games, 2) AS bp_pct
FROM counts c
JOIN denominators d ON d.league_id = c.league_id
JOIN leagues l ON l.league_id = c.league_id
ORDER BY c.league_id, c.bp_games DESC, c.hero_id;

-- 英雄改动史。合并有依据的重复发布，分别展示发布时间和公告列明的更新窗口。
SELECT hero_id, hero_name, server, published_at, effective_date,
       effective_from, effective_until, game_version AS announcement_version,
       title, change_text, source_url
FROM hero_change_history
WHERE hero_name = '鲁班大师'
ORDER BY COALESCE(effective_from, effective_date, published_at) DESC, announcement_id DESC;
