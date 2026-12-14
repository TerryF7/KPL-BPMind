"""按系列赛读取近期 KPL 常规 BP，只保留能按比赛规则还原的完整记录。"""

import json
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from itertools import groupby
from pathlib import Path

from ..dataset import connect
from ..draft.rules import TURNS, blocked_by_pick


# 同队双选占两手、共用一轮。历史还原和关系统计必须使用相同的决策窗口。
WINDOWS = tuple(tuple(i for i, _ in group) for _, group in groupby(
    enumerate(TURNS, 1), key=lambda entry: entry[1],
))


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
    league_id: str
    league_name: str
    drafts: tuple[Draft, ...]
    names: dict[str, str]
    skipped: int


def _draft_actions(db, game_key, lineup, previous_picks):
    rows = db.execute("""
        SELECT turn_number, order_min, order_max, camp, action, hero_id, hero_name
        FROM bp_actions WHERE game_key=? ORDER BY turn_number, hero_id
    """, (game_key,)).fetchall()
    if len(rows) != len(TURNS):
        return None

    # source_order 是来源行号。只按核验轮次还原，轮内按 ID 排列以便稳定复现。
    names, occupied = {}, set()
    for number, window in enumerate(WINDOWS, 1):
        lo, hi = window[0], window[-1]
        camp, kind = TURNS[lo - 1]
        for row in rows[lo - 1:hi]:
            if row[:5] != (number, lo, hi, camp, kind):
                return None
            hero, name = row["hero_id"], row["hero_name"]
            if kind == "ban" and hero is None and not name:
                continue
            if not hero or not name or hero in occupied:
                return None
            if kind == "pick":
                if lineup.get((camp, hero)) != name:
                    return None
                occupied.update(blocked_by_pick(hero))
            else:
                # 2026-07-25 KPL 夏季赛 2026072502：KSG 首局选坦克，TTG 次局仍可禁辅助。
                if hero in previous_picks[2 - camp]:
                    return None
                occupied.add(hero)
            names[hero] = name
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
                 match_ids: tuple[str, ...] | None = None, database: Path | None = None) -> History | None:
    """按系列赛开赛日取 [start, before) 内最近一届支持的赛事。无可用 BP 时不向前回溯。"""
    with closing(connect(database)) as db:
        games = db.execute("""
            WITH recent AS MATERIALIZED (
                SELECT league_id, league_name, COALESCE(m.match_id, m.match_key) AS match_id,
                       game_key, COALESCE(game_id, game_key) AS game_id, game_number, date(m.start_time) AS day,
                       blue_team_id, red_team_id, order_status, bp_status
                FROM games JOIN matches AS m USING (match_key) JOIN leagues USING (league_id)
                WHERE league_id IN ('20260001', '20260003', '20260004')
                  AND (:league IS NULL OR league_id=:league)
                  AND (:matches IS NULL OR COALESCE(m.match_id, m.match_key) IN (SELECT value FROM json_each(:matches)))
                  AND date(m.start_time)>=:start AND date(m.start_time)<:before
            )
            SELECT * FROM recent
            WHERE league_id=(SELECT league_id FROM recent ORDER BY day DESC, league_id DESC LIMIT 1)
            ORDER BY day, match_id, game_number
        """, {
            "league": league_id, "start": start.isoformat(), "before": before.isoformat(),
            "matches": json.dumps(match_ids) if match_ids is not None else None,
        }).fetchall()
        if not games:
            return None
        names = {}
        matches = groupby(games, key=lambda g: (g["day"], g["match_id"]))
        drafts = tuple(draft for _, series in matches for draft in _series(db, series, names))
        skipped = sum(g["order_status"] != "blind_pick" for g in games) - len(drafts)
        return History(games[0]["league_id"], games[0]["league_name"], drafts, names, skipped)
