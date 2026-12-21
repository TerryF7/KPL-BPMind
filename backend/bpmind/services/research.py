"""将明确的跨对象、跨届问题编译为有限的独立只读查询。"""

import asyncio
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from time import perf_counter
from typing import get_args
from uuid import uuid4

from kpl_core.dataset import connect

from ..history.tournament import LookupProblem, _event, query
from ..schemas import ChatAnswer, ComparisonMemory, HeroReview, Lane
from .entities import directory, explicit, team_mentions
from .routing import _EVENT, review_league
from .telemetry import elapsed, record

METRICS = {
    "普通局胜率": r"普通局胜率|(?<!巅峰)(?<!巅峰对决)胜率",
    "普通局 BP 率": r"BP率|禁选率",
    "蓝方可一抢时选用": r"一抢率|首抢率",
    "选用 / 禁用": (
        r"(?:选用|禁用|出场)(?:次数|场数|局数|数(?!据))"
        r"|(?:选用?|禁用?|出场)(?:了|过)?(?:几|多少)(?:次|局|场)"
    ),
    "巅峰对决胜率": r"巅峰(?:对决)?胜率",
}


def requested_metrics(text):
    text = re.sub(r"\s", "", text)
    return tuple(label for label, pattern in METRICS.items() if re.search(pattern, text, re.I))


@dataclass(frozen=True)
class Comparison:
    league: str
    subjects: tuple[tuple[str, str], ...]
    metrics: tuple[str, ...]
    previous: bool
    pool: bool = False
    lane: Lane | None = None


def comparison_scope(text: str) -> Comparison | None:
    """只接受明确的对象集合。模型没有增加对象、改变届次或自由生成 SQL 的权限。"""
    text = re.sub(r"\s", "", text)
    previous = bool(re.search(r"上(?:一)?届|近两届|最近两届", text))
    pool = "英雄池" in text
    if not (pool or previous or re.search(r"对比|比较|分别|相比|谁更", text)):
        return None
    if len(_EVENT.findall(text)) != 1 or not re.search(r"20\d{2}", text):
        return None
    if re.search(r"交手|对阵|搭配|选手|校正|区间|赛段|前三|前3", text):
        return None
    index = directory()
    # 带选手名的问题交回已有选手复盘，不能用全队池代替个人池。
    if pool and any(len(player) >= 2 and player in text for player in index.players):
        return None
    names = index.teams if pool else index.heroes
    found = team_mentions(text, names) if pool else explicit(text, names)
    if not found or (len(found) == 1 and not previous and not pool):
        return None
    if re.search(r"禁用率|选用率|出场率|KDA|击杀|经济|伤害", text, re.I):
        raise LookupProblem("当前对比支持胜率、BP 率、一抢率和选禁次数。请明确选择指标。")
    if pool and requested_metrics(text):
        raise LookupProblem("英雄池按出场局数统计，请将胜率或禁选指标单独提问。")
    if len(found) > 3:
        raise LookupProblem("一次最多比较三个对象，请缩小范围。")
    lanes = [lane for lane in get_args(Lane) if lane in text]
    if len(lanes) > 1 or (lanes and not pool):
        raise LookupProblem("分路对比目前支持战队英雄池，请一次指定一条分路。")
    return Comparison(review_league(text, None), tuple(sorted(found.items(), key=lambda p: text.find(p[0]))),
                      requested_metrics(text), previous, pool, lanes[0] if lanes else None)


def _pool(code, team, lane):
    with closing(connect()) as db:
        return db.execute("""
            SELECT hero_name, count(DISTINCT l.game_key) AS games
            FROM lineups l JOIN games g USING(game_key) JOIN matches m USING(match_key)
            WHERE m.league_id=? AND l.team_id=? AND g.order_status='turn_ranges'
              AND g.win_camp IN (1,2) AND (? IS NULL OR l.position_name=?)
            GROUP BY hero_name ORDER BY games DESC, hero_name LIMIT 5
        """, (code, team, lane, lane)).fetchall()


def _periods(plan):
    with closing(connect()) as db:
        current = _event(db, plan.league)[:2]
        periods = [current]
        if plan.previous:
            try:
                periods.append(_event(db, current[0], "previous", current[0])[:2])
            except LookupProblem:
                periods.append((None, "上一届"))
        return periods


async def _read(plan, event, subject):
    name, key = subject
    code, league = event
    call_id = uuid4().hex
    start = perf_counter()
    prefix = f"{league} · {name}"
    refs = []
    try:
        if code is None:
            raise LookupProblem("缺少同类完赛记录。")
        if plan.pool:
            rows = await asyncio.to_thread(_pool, code, key, plan.lane)
            refs = list(range(len(rows)))
            body = [f"{hero} {count} 局" for hero, count in rows]
            result = f"{prefix} · 普通局{plan.lane or ''}出场前五\n" + "、".join(body)
        else:
            evidence = await asyncio.to_thread(query, call_id, code, "hero", hero=key, turn=None)
            if (evidence.callId != call_id or evidence.leagueId != code
                    or not isinstance(evidence.scope, HeroReview) or evidence.scope.hero != key):
                raise LookupProblem("证据与本次查询不符。")
            body = []
            for metric in plan.metrics:
                matches = [(i, fact) for i, fact in enumerate(evidence.facts) if metric in fact.label]
                if len(matches) == 1:
                    i, fact = matches[0]
                    refs.append(i)
                    body.append(f"{metric} {fact.value}")
                else:
                    body.append(f"{metric} 暂无可核对记录")
            result = prefix + "\n" + "，".join(body)
        if not refs:
            raise LookupProblem("暂无可核对记录。")
    except (LookupProblem, sqlite3.Error, OSError):
        result = prefix + " · 未取得可核对的数据。"
    complete = bool(refs) and (plan.pool or len(refs) == len(plan.metrics))
    record("research_read", "ok" if complete else "partial", call_id=call_id, refs=refs,
           ms=elapsed(start), deps=["research_plan"], reason=None if complete else "missing_data")
    return result


async def compare(plan):
    periods = await asyncio.to_thread(_periods, plan)
    record("research_plan", "ok", kind="plan")
    # 最多两届、每届三个对象。输出顺序不受各查询耗时影响。
    results = await asyncio.gather(*(_read(plan, event, subject)
                                     for event in periods for subject in plan.subjects))
    memory = ComparisonMemory(leagueId=periods[0][0], ids=[key for _, key in plan.subjects],
                              pool=plan.pool, previous=plan.previous, metrics=list(plan.metrics), lane=plan.lane)
    return ChatAnswer(reply="【赛事对比】\n" + "\n\n".join(results), comparison=memory)


def follow_comparison(previous: ComparisonMemory, question: str) -> Comparison | None:
    """只接受明确的追问。历史 ID 重新映射、每次重查，不信任客户端携带的事实。"""
    text = re.sub(r"\s", "", question).strip("。?？")
    match = re.fullmatch(r"(?:那|改成|换成|只看|再看|对比一下)?(.{1,30}?)(?:呢)?", text)
    if not match:
        return None
    change = match[1]
    index = directory()
    names = index.teams if previous.pool else index.heroes
    by_id = {value: key for key, value in names.items()}
    metrics = tuple(previous.metrics)
    lane = previous.lane
    league = previous.leagueId
    both = previous.previous
    ids = previous.ids
    if change in ("上一届", "上届"):
        with closing(connect()) as db:
            league = _event(db, league, "previous", league)[0]
        both = False
    elif change in ("本届", "同届", "这届"):
        both = False
    elif change in ("两届", "近两届"):
        both = True
    elif previous.pool and change in get_args(Lane):
        lane = change
    elif not previous.pool and change in ("普通局", "胜率", "普通局胜率", "BP率", "禁选率", "一抢率", "巅峰胜率"):
        metrics = requested_metrics(change) or tuple(m for m in metrics if "巅峰" not in m) or ("普通局胜率",)
    elif _EVENT.fullmatch(change) and change.startswith("20"):
        league = review_league(change, None)
        both = False
    elif text.startswith(("换成", "改成", "那")) and all(n in names for n in re.split("[和与、]", change)):
        ids = [names[n] for n in re.split("[和与、]", change)]
    else:
        return None
    if len(set(ids)) != len(ids) or len(ids) > 3 or not all(key in by_id for key in ids):
        raise LookupProblem("请重新指定一至三个可核对的查询对象。")
    return Comparison(league, tuple((by_id[key], key) for key in ids), metrics, both, previous.pool, lane)
