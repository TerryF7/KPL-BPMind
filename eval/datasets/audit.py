"""审计修订发布库、队伍与时间范围。只读核对已解析的发布库。"""

import hashlib
import json
from collections import Counter
from contextlib import closing

from kpl_core.dataset import connect, resolve_database

from .cohorts import cohorts, table
from .records import reviewed, roster_coverage, verify_public


def _count(db, sql):
    return db.execute(sql).fetchone()[0]


def integrity(db):
    if _count(db, "PRAGMA quick_check") != "ok" or db.execute("PRAGMA foreign_key_check").fetchone():
        raise ValueError("发布库完整性或外键异常")
    checks = {
        "duplicate_slot": """
            SELECT count(*) FROM (SELECT match_key, game_number FROM games
            GROUP BY match_key,game_number HAVING count(*)<>1)""",
        "invalid_game": """
            SELECT count(*) FROM games JOIN matches USING(match_key) WHERE (
            date(start_time) IS NULL OR coalesce(win_camp,0) NOT IN (1,2) OR order_status NOT IN ('turn_ranges', 'blind_pick')
            OR blue_team_id IS red_team_id
            OR NOT ((blue_team_id IS team1_id AND red_team_id IS team2_id)
                 OR (red_team_id IS team1_id AND blue_team_id IS team2_id))
            OR (blue_team_id IS NULL AND coalesce(blue_team_name,'')='')
            OR (red_team_id IS NULL AND coalesce(red_team_name,'')=''))""",
        "invalid_lineup": """
            SELECT count(*) FROM (SELECT g.game_key FROM games g JOIN matches USING(match_key) LEFT JOIN lineups l USING(game_key)
            GROUP BY g.game_key HAVING
            count(l.hero_id)<>10 OR sum(l.camp=1)<>5 OR sum(l.camp=2)<>5
            OR count(nullif(trim(l.player_name),''))<>10)""",
        "unmatched_picks": """
            SELECT count(*) FROM (SELECT g.game_key FROM games g JOIN matches USING(match_key)
            LEFT JOIN bp_actions a ON a.game_key=g.game_key AND a.action='pick'
            LEFT JOIN lineups l ON l.game_key=a.game_key AND l.hero_id=a.hero_id AND l.camp=a.camp
            WHERE g.order_status='turn_ranges'
            GROUP BY g.game_key HAVING count(l.hero_id)<>10 OR count(DISTINCT a.hero_id)<>10)""",
        "invalid_blind_pick": """
            SELECT count(*) FROM (SELECT game_key FROM games LEFT JOIN bp_actions USING(game_key)
            WHERE order_status='blind_pick' GROUP BY game_key HAVING
            count(action)<>10 OR count(DISTINCT CASE WHEN action='pick' THEN camp||':'||hero_id END)<>10
            OR count(turn_number)+count(order_min)+count(order_max)<>0)""",
        "invalid_turn_ranges": """
            SELECT count(*) FROM (SELECT game_key FROM games LEFT JOIN bp_actions USING(game_key)
            WHERE order_status='turn_ranges' GROUP BY game_key HAVING
            count(turn_number)<>ban_count+10 OR count(order_min)<>ban_count+10
            OR count(order_max)<>ban_count+10 OR min(order_min)<>1 OR max(order_max)<>ban_count+10
            OR count(DISTINCT turn_number)<>ban_count+7 OR min(order_max-order_min)<0
            OR max(order_max-order_min)>1)""",
    }
    for name, query in checks.items():
        n = _count(db, query)
        if n:
            raise ValueError(f"{name} 异常记录数 {n}")
    result = dict(db.execute("""
        SELECT count(*) AS games, count(DISTINCT league_id) AS events, count(DISTINCT match_key) AS series,
            min(date(start_time)) AS first_date, max(date(start_time)) AS last_date,
            sum(blue_team_id IS NULL OR red_team_id IS NULL) AS match_only_team_games FROM games JOIN matches USING(match_key)
    """).fetchone())
    result["repeated_lane_games"] = _count(db, """
        SELECT count(DISTINCT game_key) FROM (
            SELECT game_key,camp FROM lineups WHERE nullif(trim(position_name), '') IS NOT NULL AND trim(position_name)<>'未知'
            GROUP BY game_key, camp, trim(position_name) HAVING count(*)>1)
    """)
    result["missing_lane_games"] = _count(db, """
        SELECT count(DISTINCT game_key) FROM lineups
        WHERE nullif(nullif(trim(position_name), ''), '未知') IS NULL
    """)
    return result


def coverage(db, games):
    ids = json.dumps([game.id for game in games])
    measures = dict(db.execute("""
        SELECT count(*) AS actions, count(order_min) AS bounded,
               count(CASE WHEN order_min=order_max THEN 1 END) AS exact,
               count(CASE WHEN action='pick' THEN hero_id END) AS picks,
               count(CASE WHEN action='ban' THEN hero_id END) AS bans,
               count(CASE WHEN action='ban' AND hero_id IS NULL THEN 1 END) AS empty_bans
        FROM bp_actions WHERE game_id IN (SELECT value FROM json_each(?))
    """, (ids,)).fetchone())
    return {
        "games": len(games), "series": len({g.match for g in games}),
        "first": games[0].start, "last": games[-1].start,
        "by_group": dict(Counter(g.group for g in games)), **measures,
    }


def input_digest(db, games):
    """只在离线审计读出场与禁选证据。忽略接口数组次序，不读取胜负。"""
    ids = json.dumps([g.id for g in games])
    payload = [
        [tuple(r) for r in db.execute(query, (ids,))]
        for query in (
            """SELECT game_id, bp_status, order_status FROM games
               WHERE game_id IN (SELECT value FROM json_each(?)) ORDER BY game_id""",
            """SELECT game_id, camp, hero_id, player_name, position_name FROM lineups
               WHERE game_id IN (SELECT value FROM json_each(?)) ORDER BY game_id, camp, hero_id""",
            """SELECT game_id, camp, action, hero_id, hero_name, turn_number, order_min, order_max
               FROM bp_actions WHERE game_id IN (SELECT value FROM json_each(?))
               ORDER BY game_id, camp, action, hero_id, turn_number""",
        )
    ]
    return hashlib.sha256(json.dumps(payload, separators=(",", ":")).encode()).hexdigest()


def evidence_status(db, batch):
    schedule = "replication.csv" if batch.split == "replication" else "calendar.csv"
    record, = (r for r in table(schedule) if r["membership_sha256"] == batch.fingerprint)
    result = {}
    for k in ("reference", "target"):
        digest = input_digest(db, getattr(batch, k))
        result[k] = {"sha256": digest, "matches": digest == record[k + "_evidence_sha256"]}
    return result


def verify_evidence(db, batches):
    """只保护汇总报告的历史可比性。模型请求不依赖目标期摘要。"""
    for b in batches:
        for name, item in evidence_status(db, b).items():
            if not item["matches"]:
                raise ValueError(f"{b.key} {name} 的阵容或禁选证据已修订，请先运行数据审计")


def pool_issues(db, games):
    """每一场按战队消耗英雄。存疑局仍有完整 Pick 时可继续检查下局。"""
    return {game.id: issue for game, _, _, issue in reviewed(db, games) if issue}


def audit(path=None, *, include_replication=False):
    if path is None:
        path = resolve_database()
    with closing(connect(path)) as db:
        full = integrity(db)
        rows = []
        batches = cohorts(db)
        if include_replication:
            batches += cohorts(db, "replication")
        for batch in batches:
            verify_public(db, batch)
            rows.append({
                "key": batch.key, "split": batch.split, "stage": batch.stage,
                "reference": coverage(db, batch.reference), "target": coverage(db, batch.target),
                "evidence": evidence_status(db, batch),
                "pool_issues": {"reference": pool_issues(db, batch.reference),
                                "target": pool_issues(db, batch.target)},
                "same_team_players_seen": dict(Counter(roster_coverage(db, batch))),
            })
        events = {}
        for league, in db.execute("SELECT league_id FROM leagues ORDER BY league_id"):
            events[league] = dict(db.execute("""
                SELECT count(*) AS games, sum(order_status='blind_pick') AS blind,
                       sum(bp_status='count_complete') AS complete,
                       sum(bp_status='missing') AS missing
                FROM games JOIN matches USING(match_key) WHERE league_id=?
            """, (league,)).fetchone())
            events[league].update(dict(db.execute("""
                SELECT count(*) AS actions, count(order_min) AS order_labels,
                       count(CASE WHEN order_min=order_max THEN 1 END) AS exact
                FROM bp_actions JOIN games USING(game_key) JOIN matches USING(match_key) WHERE league_id=?
            """, (league,)).fetchone()))
    with path.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    return {
        "release_sha256": digest, "integrity": full, "events": events, "windows": rows,
        "time_zone": "Asia/Shanghai",
        "competition_version": "unknown",
    }
