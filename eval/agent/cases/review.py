"""整届复盘问答。用发布库独立聚合事实，核对本地完整报告，不经过被测工具。"""

import json
from contextlib import closing, contextmanager
from pathlib import Path

from analytics.catalog import full_candidates
from bpmind.schemas import Context, Hero
from kpl_core import dataset

from eval.datasets.cohorts import FINALS

from ..schemas import Case, Turn

TOOLS = ["get_event_stats", "get_hero_stats", "get_hero_relations", "get_team_stats", "get_player_stats"]
PREVIOUS = "20250003"


def _facts(db, report):
    def checked(sql, report_sql, league=FINALS):
        raw, = db.execute(sql, (league,))
        snapshot, = report.execute(report_sql, (league,))
        if tuple(raw) != tuple(snapshot) or None in raw:
            raise ValueError(f"{league} 复盘题标准事实与完整报告不一致")
        return tuple(raw)

    def rate(wins, games):
        return f"{wins}/{games}（{wins / games:.1%}）"

    facts = {}
    for key, league in [("event", FINALS), ("previous", PREVIOUS)]:
        counts = checked("""
            SELECT count(DISTINCT match_key), sum(order_status='turn_ranges'), sum(order_status='blind_pick')
            FROM matches JOIN games USING(match_key) WHERE league_id=?
        """, "SELECT series,regular,blind FROM events WHERE league=?", league)
        facts[key] = dict(zip(("系列赛", "普通局", "巅峰对决"), map(str, counts), strict=True))
    hero = checked("""
        SELECT sum(camp=win_camp),count(*) FROM matches JOIN games USING(match_key) JOIN lineups USING(game_key)
        WHERE league_id=? AND order_status='turn_ranges' AND hero_id='509'
    """, "SELECT wins,picks FROM heroes WHERE league=? AND hero='509'")
    facts["hero"] = {"盾山 普通局胜率": rate(*hero)}
    team = checked("""
        SELECT sum(iif(winner_slot=1,team1_id,team2_id)='10003'),count(*) FROM matches
        WHERE league_id=? AND '10003' IN (team1_id,team2_id)
    """, "SELECT series_wins,series FROM teams WHERE league=? AND team='10003'")
    facts["team"] = {"北京WB 系列赛胜率": rate(*team)}
    pool, = checked("""
        SELECT count(DISTINCT hero_id) FROM matches JOIN games USING(match_key) JOIN lineups USING(game_key)
        WHERE league_id=? AND order_status='turn_ranges' AND team_id='10003' AND player_name='梓墨'
    """, "SELECT pool_size FROM players WHERE league=? AND team='10003' AND player='梓墨'")
    facts["player"] = {"普通局英雄池": str(pool)}
    pair = checked("""
        SELECT sum(camp=win_camp),count(*) FROM matches JOIN games USING(match_key) JOIN lineups USING(game_key)
        WHERE league_id=? AND order_status='turn_ranges' AND hero_id='175' AND EXISTS (
            SELECT 1 FROM lineups o WHERE o.game_key=games.game_key AND o.hero_id='509' AND o.camp!=lineups.camp)
    """, "SELECT wins,games FROM opponents WHERE league=? AND hero='175' AND opponent='509'")
    facts["mixed"] = {"钟馗 对阵 盾山 胜率": rate(*pair)}
    return facts


@contextmanager
def sources():
    """复盘题同时核对发布库和完整报告，生成题面时不下载数据。"""
    cache = dataset.RELEASE / dataset.ASSET
    dataset.check(cache)
    snapshot = next(full_candidates(), None)
    if snapshot is None:
        raise ValueError("复盘题需要已校验的全量赛事报告")
    with closing(dataset.connect(cache)) as db, closing(dataset.connect(snapshot[0])) as report:
        yield db, report


def cases() -> list[Case]:
    with sources() as (db, report):
        facts = _facts(db, report)
    questions = json.loads((Path(__file__).parent / "fixtures/review.json").read_text(encoding="utf-8"))
    position = Context(game=1, turn=1, team="A", side="blue", kind="ban", phase="第一轮禁用",
                       history=[], bestOf=5, globalBP=True, gameVersion="合成局面，整届复盘使用真实数据",
                       legalHeroes=[Hero(id="525", name="鲁班大师", roles=["辅助"], lanes=["游走"]),
                                    Hero(id="509", name="盾山", roles=["辅助"], lanes=["游走"])])

    def turn(key, tool, topic, args, **scope):
        mixed = key == "mixed"
        return Turn(question=questions[key], context=position, route="mixed" if mixed else "review",
                    allowed=[tool] if key == "previous" else TOOLS, required=True, tool=tool, args=args,
                    facts=facts[key], scope={"leagueId": PREVIOUS if key == "previous" else FINALS,
                                            "topic": topic, **scope},
                    recommendation=mixed, reply="本手推荐：鲁班大师。" if mixed else "")

    return [
        Case(id="review-event", suite="review", turns=[
            turn("event", "get_event_stats", "event", {}),
            turn("previous", "get_event_stats", "event", {}),
        ]),
        Case(id="review-hero", suite="review", turns=[
            turn("hero", "get_hero_stats", "hero", {"hero": "盾山", "turn": None}, hero="509"),
        ]),
        Case(id="review-team", suite="review", turns=[
            turn("team", "get_team_stats", "team", {"team": "北京WB"}, team="10003"),
            turn("player", "get_player_stats", "player", {"team": "北京WB", "player": "梓墨", "hero": None},
                 team="10003", player="梓墨"),
        ]),
        Case(id="review-mixed", suite="review", turns=[
            turn("mixed", "get_hero_relations", "relations",
                 {"trigger": "盾山", "candidate": "钟馗", "context": "enemy", "turn": None},
                 trigger="509", candidate="175", context="enemy"),
            Turn(context=position, question="请调用候选工具核对，" + questions["reset"], route="agent",
                 allowed=["list_legal_heroes"], required=True, tool="list_legal_heroes", args={"lane": "游走"}),
        ]),
    ]
