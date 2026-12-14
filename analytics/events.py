"""只读发布库。以整届为单位校验赛程、阵营、出场和可还原的 BP 轮次。"""

from collections import defaultdict
from dataclasses import dataclass
from itertools import groupby
from sqlite3 import Connection

from bpmind.draft.rules import TURNS, blocked_by_pick

from .teams.membership import divisions, memberships


@dataclass(frozen=True, slots=True)
class Appearance:
    name: str
    hero: str
    lane: str


@dataclass(frozen=True, slots=True)
class Side:
    id: str
    name: str
    kpl: bool
    known: bool
    group: str | None
    lineup: tuple[Appearance, ...]
    spent: frozenset[str]

    @property
    def picks(self):
        return tuple(sorted(p.hero for p in self.lineup))

    @property
    def roster(self):
        return tuple(sorted(p.name for p in self.lineup))


@dataclass(frozen=True, slots=True)
class Turn:
    number: int
    side: int  # Python 中蓝 0 红 1。对外仍用蓝 1 红 2。
    kind: str
    heroes: tuple[str, ...]  # 同轮无先后，空 Ban 为空元组。


@dataclass(frozen=True, slots=True)
class Game:
    league: str
    stage: str
    match: str
    id: str
    start: str
    end: str | None
    number: int
    teams: tuple[Side, Side]
    winner: int
    turns: tuple[Turn, ...]
    pool_known: bool
    version: str | None

    @property
    def blind(self):
        return not self.turns

    @property
    def day(self):
        return self.start[:10]

    @property
    def timed(self):
        return self.end is not None and self.end > self.start


@dataclass(frozen=True, slots=True)
class Event:
    id: str
    name: str
    year: int
    games: tuple[Game, ...]
    heroes: dict[str, str]

    @property
    def drafts(self):
        return tuple(g for g in self.games if not g.blind)


def _turns(row, actions, lineup):
    gid = row["game_id"] or row["game_key"]
    picks = {(a["camp"], a["hero_id"], a["hero_name"]) for a in actions if a["action"] == "pick"}
    if picks != lineup or len(picks) != 10:
        raise ValueError(f"{gid} 的 BP 与出场表不符")
    if row["order_status"] == "blind_pick" and len(actions) == 10:
        return ()
    # 两种历史手序来自 v0.3.0 逐手记录。18 手少第二阶段末两个 Ban。
    size = row["ban_count"]
    pattern = TURNS if size == 10 else TURNS[:14] + TURNS[16:]
    if (row["order_status"] != "turn_ranges" or row["bp_status"] != "count_complete"
            or size not in (8, 10) or len(actions) != len(pattern)):
        raise ValueError(f"{gid} 的 BP 手数不符")
    turns, taken, lo = [], set(), 1
    for num, ((camp, kind), chunk) in enumerate(groupby(pattern), 1):
        hi = lo + len(tuple(chunk)) - 1
        heroes = []
        for act in actions[lo - 1:hi]:
            if act[:5] != (num, lo, hi, camp, kind):
                raise ValueError(f"{gid} 第 {num} 轮次序不符")
            hero = act["hero_id"]
            if kind == "ban" and hero is None and not act["hero_name"]:
                continue
            if not hero or not act["hero_name"] or hero in taken:
                raise ValueError(f"{gid} 英雄缺失或重复 {hero}")
            taken.update(blocked_by_pick(hero) if kind == "pick" else {hero})
            heroes.append(hero)
        turns.append(Turn(num, camp - 1, kind, tuple(sorted(heroes))))
        lo = hi + 1
    return tuple(turns)


# 发布库在下列赛段存在同队跨局复用。同赛段从第二局起均不假定全局池。
# 这里只标记证据范围，不根据某一局的实际 Pick 倒推该局的可选池。
_UNCERTAIN = {
    ("20220003", "常规赛", 3),
    ("20250004", "单败淘汰赛", 5),
    ("20250004", "单败淘汰赛", 7),
    ("20260002", "单败淘汰赛", 5),
    ("20260002", "单败淘汰赛", 7),  # 2026043002 连续禁用对手首局已选的 519。
}


def _series(rows, year, actions, players, starts, groups):
    first = rows[0]
    match, league = first["match_id"] or first["match_key"], first["league_id"]
    ids = first["team1_id"], first["team2_id"]
    won = dict.fromkeys(ids, 0)
    spent = {team: set() for team in ids}
    for number, row in enumerate(rows, 1):
        gid, stage = row["game_key"], row["stage_name"]
        camps = row["blue_team_id"], row["red_team_id"]
        if (number != row["game_number"] or set(camps) != set(ids) or len(set(ids)) != 2
                or row["win_camp"] not in (1, 2) or row["status"] != 2):
            raise ValueError(f"{gid} 局次、战队或赛果异常")
        lineup = {(p["camp"], p["hero_id"], p["hero_name"]) for p in players[gid]}
        turns = _turns(row, actions[gid], lineup)
        known = bool(turns) and (number == 1 or (league, stage, row["bo"]) not in _UNCERTAIN)
        sides = []
        for camp, team in enumerate(camps, 1):
            people = tuple(Appearance(p["player_name"], p["hero_id"], p["position_name"])
                           for p in players[gid] if p["camp"] == camp and p["team_id"] == team)
            joined = starts.get((year, team))
            group, published, _ = groups.get((league, stage, team), (None, "", None))
            if published >= row["start"][:10]:
                raise ValueError(f"{match} 分组材料过晚")
            side = Side(team, row["blue_team_name" if camp == 1 else "red_team_name"],
                        joined is not None, bool(joined and joined <= row["start"]),
                        group, people, frozenset(spent[team]))
            if (len(people) != 5 or len(set(side.roster)) != 5 or not all(side.roster)
                    or len(set(side.picks)) != 5 or not all(side.picks)):
                raise ValueError(f"{gid} 出场名单不完整")
            if known and side.spent.intersection(side.picks):
                raise ValueError(f"{gid} 同队复用，需要复核赛制")
            sides.append(side)
            for hero in side.picks:
                spent[team].update(blocked_by_pick(hero))
        winner = row["win_camp"] - 1
        won[camps[winner]] += 1
        yield Game(league, stage, match, row["game_id"] or gid, row["start"], row["end"], number,
                   tuple(sides), winner, turns, known, row["ver"])
    if (tuple(won.values()) != (first["team1_score"], first["team2_score"])
            or first["winner_slot"] not in (1, 2) or len(set(won.values())) != 2
            or max(won, key=won.get) != ids[first["winner_slot"] - 1]):
        raise ValueError(f"{match} 大比分与小局不符")


def events(db: Connection, league: str | None = None):
    """按开赛时间返回 2020 赛季起的赛事，含次年举行的冬冠、挑战者杯。"""
    starts, groups = memberships(db), divisions()
    rows = db.execute("""
        SELECT l.league_id, l.league_name, l.year, MIN(m.start_time) AS first
          FROM leagues l JOIN matches m USING(league_id)
         WHERE l.year >= 2020 AND (? IS NULL OR l.league_id = ?)
         GROUP BY l.league_id ORDER BY first, l.league_id
    """, (league, league)).fetchall()
    if not rows:
        raise ValueError(f"没有范围内的赛事 {league}")
    for code, title, year, _ in rows:
        actions, players, heroes = defaultdict(list), defaultdict(list), {}
        for row in db.execute("""
            SELECT turn_number, order_min, order_max, camp, action, hero_id, hero_name, game_key
              FROM bp_actions JOIN games USING(game_key) JOIN matches USING(match_key)
             WHERE league_id=? ORDER BY game_key, turn_number, hero_id
        """, (code,)):
            actions[row["game_key"]].append(row)
            hero, name = row["hero_id"], row["hero_name"]
            if hero and heroes.setdefault(hero, name) != name:
                raise ValueError(f"{code} 英雄 ID 冲突 {hero}")
        for row in db.execute("""
            SELECT u.* FROM lineups u JOIN games USING(game_key) JOIN matches USING(match_key)
             WHERE league_id=? ORDER BY game_key, camp, player_name
        """, (code,)):
            players[row["game_key"]].append(row)
        games = []
        series = db.execute("""
            SELECT g.*, m.league_id, m.stage_name, m.bo, m.start_time AS start, m.end_time AS end,
                   m.team1_id, m.team2_id, m.team1_score, m.team2_score, m.winner_slot,
                   COALESCE(g.game_version, m.game_version, l.game_version) AS ver
              FROM matches m JOIN leagues l USING(league_id) LEFT JOIN games g USING(match_key)
             WHERE m.league_id=? ORDER BY m.start_time, m.match_key, g.game_number
        """, (code,))
        for _, part in groupby(series, lambda r: r["match_key"]):
            games.extend(_series(list(part), year, actions, players, starts, groups))
        yield Event(code, title, year, tuple(games), dict(sorted(heroes.items())))
