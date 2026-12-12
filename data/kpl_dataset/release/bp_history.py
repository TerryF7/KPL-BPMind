"""按系列赛读取近期 KPL 常规 BP，只保留能按比赛规则还原的完整记录。"""

import json
import sqlite3
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from itertools import groupby
from pathlib import Path

from .hero_lanes import DATABASE


# 2026 KPL 赛事规则（2026-01-14 发布，6 月版）第 6 节，与工作台 bpRules.ts 一致。
# https://pvp.qq.com/web201706/newsdetail.shtml?tid=792782
TURNS: tuple[tuple[int, str], ...] = tuple(
    (int(camp), kind)
    for kind, camps in (("ban", "1212"), ("pick", "122112"), ("ban", "212121"), ("pick", "2112"))
    for camp in camps
)
_YUANLIU = frozenset({"581", "582", "583", "584", "585"})


def blocked_by_pick(hero_id: str) -> frozenset[str]:
    return _YUANLIU if hero_id in _YUANLIU else frozenset({hero_id})


@dataclass(frozen=True)
class Draft:
    game_id: str
    match_id: str
    day: date
    teams: tuple[str, str]
    used: tuple[frozenset[str], frozenset[str]]
    heroes: tuple[str, ...]  # 同队双选窗口内的数组次序不代表实际先后。


@dataclass(frozen=True)
class History:
    league_id: str
    league_name: str
    drafts: tuple[Draft, ...]
    names: dict[str, str]
    skipped: int


def _draft_actions(db, game_id, lineup, used):
    rows = db.execute("""
        SELECT action_id, source_order, camp, action, hero_id, hero_name, verified_order_from, verified_order_to
        FROM bp_actions WHERE game_id=? ORDER BY source_order
    """, (game_id,)).fetchall()
    if [r["source_order"] for r in rows] != list(range(1, len(TURNS) + 1)):
        return None

    # 只按已核验的先后关系纠正接口顺序。没有录像依据的错位不靠赛规猜测英雄。
    predecessors = defaultdict(set)
    for earlier, later in db.execute("""
        SELECT earlier_action_id, later_action_id FROM bp_precedence WHERE game_id=?
    """, (game_id,)):
        predecessors[later].add(earlier)
    result = {}
    seen, occupied = set(), set()
    for i, (camp, kind) in enumerate(TURNS, 1):
        row = next((r for r in rows if predecessors[r["action_id"]] <= seen), None)
        if not row or (row["camp"], row["action"]) != (camp, kind):
            return None
        lo, hi = row["verified_order_from"], row["verified_order_to"]
        if lo is not None and not 1 <= lo <= i <= hi <= len(TURNS):
            return None
        hero, name = row["hero_id"], row["hero_name"]
        restricted = camp - 1 if kind == "pick" else 2 - camp
        if not hero or not name or hero in occupied or hero in used[restricted]:
            return None
        if kind == "pick":
            if lineup.get((camp, hero)) != name:
                return None
            occupied.update(blocked_by_pick(hero))
        else:
            occupied.add(hero)
        result[hero] = name
        seen.add(row["action_id"])
        rows.remove(row)
    return result


def _series(db, games, names):
    past = {}
    numbers = groupby(games, key=lambda g: g["game_number"])
    for expected, (number, group) in enumerate(numbers, 1):
        game = next(group)
        teams = game["blue_team_id"], game["red_team_id"]
        if (number != expected or next(group, None) or game["is_peak_showdown"] != 0
                or not all(teams) or teams[0] == teams[1] or not game["match_id"]):
            break
        if not past:
            past = {team: frozenset() for team in teams}
        if set(teams) != past.keys():
            break
        used = past[teams[0]], past[teams[1]]
        gid = game["game_id"]
        lineup = {(camp, hero): name for camp, hero, name in db.execute(
            "SELECT camp, hero_id, hero_name FROM lineups WHERE game_id=?", (gid,)
        )}
        picks = [{hero for side, hero in lineup if side == camp} for camp in (1, 2)]
        if (len(lineup) != 10 or any(len(ids) != 5 or not all(ids) for ids in picks)
                or len({blocked_by_pick(hero) for _, hero in lineup}) != 10
                or any(ids & previous for ids, previous in zip(picks, used))):
            break
        if game["bp_coverage"] == "count_complete":
            actions = _draft_actions(db, gid, lineup, used)
            if actions:
                names.update(actions)
                yield Draft(gid, game["match_id"], date.fromisoformat(game["day"]), teams, used, tuple(actions))
        # 只缺 Ban 的局仍可凭已结束小局的完整阵容，按战队而非阵营维护后续局的全局 BP。
        for team, ids in zip(teams, picks):
            past[team] = past[team].union(*(blocked_by_pick(hero) for hero in ids))


def load_history(*, start: date, before: date, league_id: str | None = None,
                 match_ids: tuple[str, ...] | None = None, database: Path = DATABASE) -> History | None:
    """按系列赛开赛日取 [start, before) 内最近一届支持的赛事。无可用 BP 时不向前回溯。"""
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        games = db.execute("""
            WITH recent AS MATERIALIZED (
                SELECT league_id, league_name, match_id, game_id, game_number, date(series_start) AS day,
                       blue_team_id, red_team_id, is_peak_showdown, bp_coverage
                FROM games
                WHERE league_id IN ('20260001', '20260003', '20260004')
                  AND (:league IS NULL OR league_id=:league)
                  AND (:matches IS NULL OR match_id IN (SELECT value FROM json_each(:matches)))
                  AND date(series_start)>=:start AND date(series_start)<:before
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
        skipped = sum(g["is_peak_showdown"] != 1 for g in games) - len(drafts)
        return History(games[0]["league_id"], games[0]["league_name"], drafts, names, skipped)
