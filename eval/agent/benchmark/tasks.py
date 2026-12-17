"""用发布库独立还原一抢机会；不依赖被测工具及其返回的事实行。"""

from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass
from itertools import groupby

from analytics.catalog import full_candidates
from bpmind.schemas import Context
from kpl_core import dataset
from kpl_core.rules import blocked_by_pick

CURRENT, PREVIOUS = "20250002", "20240002"
LANES = ("游走", "中路", "打野", "发育路", "对抗路")
HEROES = "鲁班大师 沈梦溪 杨戬 公孙离 空空儿 太乙真人 铠 少司缘 裴擒虎 阿古朵 张良 孙尚香 大司命 镜 狂铁 甄姬 苍 戈娅 夏侯惇 不知火舞 朵莉亚 司空震 关羽 张飞 海月 杨玉环 大乔 苏烈 夏洛特 曹操".split()
TARGET = ("北京 WB 梓墨在 2025 年夏季赛普通局最常使用的三名英雄是谁？"
          "比较这些英雄在本届和上一届夏季赛的一抢率，并总结他的英雄池特点。")


def position():
    return Context(game=1, bestOf=5, globalBP=True, gameVersion="合成场景，赛后复盘", phase="第一轮禁用",
                   turn=2, side="red", team="B", kind="ban",
                   history=[dict(side="blue", kind="ban", heroId="101", hero="合成已禁")],
                   legalHeroes=[dict(id=str(110+i), name=f"合成{i}", roles=[], lanes=lanes)
                                for i, lanes in enumerate([[l] for l in LANES] + [list(LANES), []])])


@dataclass(frozen=True)
class Step:
    question: str
    intent: str
    lane: str = ""
    hero: str = ""
    league: str = CURRENT


@dataclass(frozen=True)
class Task:
    name: str
    steps: tuple[Step, ...]
    variant: str = ""
    fault: str = ""


def tasks():
    items = []
    for index, hero in enumerate(HEROES):
        review = f"2025 年夏季赛{hero}的一抢率是多少"
        if index < 20:
            lane = LANES[index % 5]
            pool = f"本手还能禁哪些{lane}？"
            def add(text, variant=""):
                items.append(Task(f"mixed-{index}", (Step(text, "mixed", lane, hero),), variant))
            add(f"{review}，{pool}")
            if not index:
                add(f"{review}？{pool}", "问号")
                add(f"{pool}{review}？", "逆序")
                add(f"{review}；当前还能禁哪些游走？", "当前")
                add(f"{review}，本手有哪些游走可禁？", "同义")
        else:
            steps = (Step(review+"？", "review", hero=hero),)
            if index >= 27:
                steps += (Step("那上一届呢？", "review", hero=hero, league=PREVIOUS),)
            items.append(Task(f"rate-{index}", steps))
    for i, text in enumerate(("2025 年夏季赛他的一抢率是多少？", "那上一届呢？")):
        items.append(Task(f"clarify-{i}", (Step(text, "clarify"),)))
    items.append(Task("comparison", (Step(TARGET, "comparison"),)))
    items += [Task("comparison", (Step(TARGET, "comparison"),), fault=f) for f in ("retry", "partial")]
    for i, lane in enumerate(LANES):
        items.append(Task(f"pool-{i}", (Step(f"本手还能禁哪些{lane}？", "local", lane),)))
    items.append(Task("lanes", (Step("双方分路", "local"),)))
    return items


def _rates(db, league):
    rows = db.execute("""
        SELECT match_key, game_key, blue_team_id, red_team_id, turn_number, camp, action, hero_id
        FROM matches JOIN games USING(match_key) JOIN bp_actions USING(game_key)
        WHERE league_id=? AND order_status='turn_ranges'
        ORDER BY match_key, game_number, turn_number
    """, (league,))
    used, chosen, unavailable = defaultdict(set), Counter(), Counter()
    games = 0
    for _, group in groupby(rows, lambda r: r["game_key"]):
        actions = list(group)
        match, _, blue, red = actions[0][:4]
        blocked = used[match, blue] | {r["hero_id"] for r in actions if r["turn_number"] < 5}
        first, = [r["hero_id"] for r in actions if r["turn_number"] == 5]
        games += 1
        unavailable.update(blocked)
        if first not in blocked:
            chosen[first] += 1
        for r in actions:
            if r["action"] == "pick":
                used[match, blue if r["camp"] == 1 else red].update(blocked_by_pick(r["hero_id"]))
    return chosen, unavailable, games


def gold():
    base = dataset.RELEASE / dataset.ASSET
    dataset.check(base)
    snapshot, _ = next(full_candidates())
    result = {}
    with closing(dataset.connect(base)) as db, closing(dataset.connect(snapshot)) as full:
        for league in (CURRENT, PREVIOUS):
            chosen, blocked, games = _rates(db, league)
            result[league] = {}
            for hero, name, hits, n in full.execute("""
                SELECT hero,name,eligible_first_picks,available_first FROM heroes WHERE league=?
            """, (league,)):
                if (hits, n) != (chosen[hero], games - blocked[hero]):
                    raise ValueError(f"{league} / {hero} 发布库与复盘统计不一致")
                result[league][name] = [hero, hits, n]
        top = db.execute("""
            SELECT hero_name,count(*) AS n FROM lineups JOIN games USING(game_key) JOIN matches USING(match_key)
            WHERE league_id=? AND order_status='turn_ranges' AND team_id='10003' AND player_name='梓墨'
            GROUP BY hero_id ORDER BY n DESC,CAST(hero_id AS INT) LIMIT 3
        """, (CURRENT,))
        result["top"] = dict(top)
    return result
