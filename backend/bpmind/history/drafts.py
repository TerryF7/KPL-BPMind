"""按系列赛读取近期 KPL 常规 BP，只保留能按比赛规则还原的完整记录。"""

import json
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from itertools import groupby
from pathlib import Path

from kpl_core.competitions import REFERENCE_LEAGUES
from kpl_core.dataset import connect
from kpl_core.rules import CURRENT_BANS, blocked_by_pick, checked_rounds


@dataclass(frozen=True)
class Draft:
    game_id: str
    match_id: str
    day: date
    teams: tuple[str, str]
    used: tuple[frozenset[str], frozenset[str]]
    heroes: tuple[str | None, ...]  # 空 Ban 占一手，双选窗口内不表示实际先后。


@dataclass(frozen=True)
class History:
    league_id: str | None
    league_name: str
    drafts: tuple[Draft, ...]
    names: dict[str, str]
    skipped: int


def _draft_actions(db, game_key, lineup, previous_picks):
    rows = db.execute("""
        SELECT turn_number, order_min, order_max, camp, action, hero_id, hero_name
        FROM bp_actions WHERE game_key=? ORDER BY turn_number, hero_id
    """, (game_key,)).fetchall()
    # 推荐只使用当前 10 禁赛制。赛事复盘另外允许历史 8 禁。
    names = {}
    try:
        for _, camp, kind, group in checked_rounds(rows, CURRENT_BANS):
            for row in group:
                hero, name = row["hero_id"], row["hero_name"]
                if hero is None:
                    continue
                if kind == "pick" and lineup.get((camp, hero)) != name:
                    return None
                # 2026-07-25 KPL 夏季赛 2026072502：KSG 首局选坦克，TTG 次局仍可禁辅助。
                if kind == "ban" and hero in previous_picks[2 - camp]:
                    return None
                names[hero] = name
    except ValueError:
        return None
    return tuple(row["hero_id"] for row in rows), names


def _series(db, games, names):
    past = {}
    numbers = groupby(games, key=lambda g: g["game_number"])
    for expected, (number, group) in enumerate(numbers, 1):
        game = next(group)
        teams = game["blue_team_id"], game["red_team_id"]
        if (number != expected or next(group, None) or game["order_status"] == "blind_pick"
                or not all(teams) or teams[0] == teams[1] or not game["match_id"]):
            break
        if not past:
            past = {team: frozenset() for team in teams}
        if set(teams) != past.keys():
            break
        previous_picks = past[teams[0]], past[teams[1]]
        # 保留实际选过的形态供跨局禁用核对，选人和有效禁用统计按整名英雄计算。
        used = tuple(frozenset().union(*(blocked_by_pick(h) for h in side)) for side in previous_picks)
        key = game["game_key"]
        lineup = {(camp, hero): name for camp, hero, name in db.execute(
            "SELECT camp, hero_id, hero_name FROM lineups WHERE game_key=?", (key,)
        )}
        picks = [{hero for side, hero in lineup if side == camp} for camp in (1, 2)]
        if (len(lineup) != 10 or any(len(ids) != 5 or not all(ids) for ids in picks)
                or len({blocked_by_pick(hero) for _, hero in lineup}) != 10
                or any(ids & previous for ids, previous in zip(picks, used))):
            break
        if game["bp_status"] == "count_complete" and game["order_status"] == "turn_ranges":
            actions = _draft_actions(db, key, lineup, previous_picks)
            if actions:
                heroes, game_names = actions
                names.update(game_names)
                yield Draft(game["game_id"], game["match_id"], date.fromisoformat(game["day"]),
                            teams, used, heroes)
        # 只缺 Ban 的局仍可凭已结束小局的完整阵容，按战队而非阵营维护后续局的全局 BP。
        for team, ids in zip(teams, picks):
            past[team] = past[team].union(ids)


def load_history(*, start: date, before: date, league_id: str | None = None,
                 match_ids: tuple[str, ...] | None = None, database: Path | None = None,
                 across_leagues: bool = False) -> History | None:
    """只取 [start, before) 内开赛且已完赛的系列赛。无可用 BP 时不向前回溯。"""
    with closing(connect(database)) as db:
        games = db.execute("""
            WITH recent AS MATERIALIZED (
                SELECT league_id, league_name, COALESCE(m.match_id, m.match_key) AS match_id,
                       game_key, COALESCE(game_id, game_key) AS game_id, game_number, date(m.start_time) AS day,
                       blue_team_id, red_team_id, order_status, bp_status
                FROM games JOIN matches AS m USING (match_key) JOIN leagues USING (league_id)
                WHERE league_id IN (SELECT value FROM json_each(:allowed))
                  AND (:league IS NULL OR league_id=:league)
                  AND (:matches IS NULL OR COALESCE(m.match_id, m.match_key) IN (SELECT value FROM json_each(:matches)))
                  AND date(m.start_time)>=:start AND date(m.start_time)<:before
                  AND datetime(m.end_time)>datetime(m.start_time) AND date(m.end_time)<:before
            )
            SELECT * FROM recent
            WHERE :across OR league_id=(SELECT league_id FROM recent ORDER BY day DESC, league_id DESC LIMIT 1)
            ORDER BY day, league_id, match_id, game_number
        """, {
            "across": across_leagues, "allowed": json.dumps(REFERENCE_LEAGUES),
            "league": league_id, "start": start.isoformat(), "before": before.isoformat(),
            "matches": json.dumps(match_ids) if match_ids is not None else None,
        }).fetchall()
        if not games:
            return None
        names = {}
        matches = groupby(games, key=lambda g: (g["league_id"], g["day"], g["match_id"]))
        drafts = tuple(draft for _, series in matches for draft in _series(db, series, names))
        skipped = sum(g["order_status"] != "blind_pick" for g in games) - len(drafts)
        leagues = {g["league_id"]: g["league_name"] for g in games}
        league_id = next(iter(leagues)) if len(leagues) == 1 else None
        return History(league_id, "、".join(leagues.values()), drafts, names, skipped)
