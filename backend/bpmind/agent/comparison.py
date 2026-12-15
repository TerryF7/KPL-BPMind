"""跨届复盘图。先查完整个人英雄池，再对入选英雄并行查询两届赛事的一抢机会。"""

import asyncio
import sqlite3
from functools import lru_cache
from threading import Event
from time import monotonic
from typing import TypedDict
from uuid import uuid4

from langgraph.graph import END, START, StateGraph
from langsmith import tracing_context

from kpl_core.dataset import VERSION

from ..history.comparison import Pool, Rate, player_pool, prepare_comparison, query_limit, read_rate
from ..history.tournament import LookupProblem
from ..schemas import AnalyticsEvidence, AnalyticsFact, ChatAnswer, ChatRequest, PlayerReview
from ..services.telemetry import record

# 固定 3 个节点，最多 (1 + 3 × 2) × 2 次只读查询，不发模型请求。
TOP, CONCURRENCY, ATTEMPTS = 3, 3, 2
STEP_TIMEOUT, TIMEOUT = 2.0, 8.0


class State(TypedDict, total=False):
    call_id: str
    deadline: float
    league: str
    team: str | None
    player: str
    pool: Pool
    rates: dict[str, Rate | None]
    answer: ChatAnswer


def _elapsed(start):
    return round((monotonic() - start) * 1000)


async def _query(state, step, func, args, refs):
    deps = () if step == "player_pool" else ("player_pool",)
    info = dict(call_id=state["call_id"], deps=deps)
    for attempt in range(ATTEMPTS):
        start = monotonic()
        remaining = state["deadline"] - start
        if remaining <= 0:
            record(step, "timeout", retry=attempt, reason="deadline", **info)
            raise TimeoutError
        record(step, "running", retry=attempt, **info)
        stop = Event()
        timeout = min(STEP_TIMEOUT, remaining)
        try:
            with query_limit(stop, start + timeout):
                async with asyncio.timeout(timeout):
                    value = await asyncio.to_thread(func, *args)
        except asyncio.CancelledError:
            record(step, "cancelled", retry=attempt, ms=_elapsed(start), **info)
            raise
        except PermissionError:
            record(step, "blocked", retry=attempt, reason="scope", ms=_elapsed(start), **info)
            raise
        except LookupProblem:
            status = "clarify" if step == "player_pool" else "failed"
            record(step, status, retry=attempt, reason="lookup", ms=_elapsed(start), **info)
            raise
        except (OSError, sqlite3.Error) as exc:
            reason = "timeout" if isinstance(exc, TimeoutError) else "storage"
            status = "retry" if attempt + 1 < ATTEMPTS else ("timeout" if reason == "timeout" else "failed")
            record(step, status, retry=attempt, reason=reason, ms=_elapsed(start), **info)
            if status != "retry":
                raise
        else:
            if isinstance(value, Pool):
                refs = range(2 + min(TOP, len(value.heroes)))
            cached = isinstance(value, Rate) and value.loaded < start
            record(step, "cached" if cached else "ok", refs=list(refs), retry=attempt, ms=_elapsed(start), **info)
            return value
        finally:
            stop.set()


async def _pool(state: State):
    args = state["league"], state["team"], state["player"]
    return {"pool": await _query(state, "player_pool", player_pool, args, ())}


def _tasks(pool):
    for rank, (hero, name, _) in enumerate(pool.heroes[:TOP]):
        for edition, (code, title) in enumerate(pool.events):
            step = f"hero_{rank}_" + ("previous" if edition else "current")
            yield step, code, title, hero, name


async def _rates(state: State):
    pool = state["pool"]
    gate = asyncio.Semaphore(CONCURRENCY)
    offset = 2 + min(TOP, len(pool.heroes))

    async def one(index, step, code, hero):
        async with gate:
            try:
                return await _query(state, step, read_rate, (pool.snapshot, code, hero), [offset + index])
            except (LookupProblem, OSError, sqlite3.Error):
                return None

    tasks = list(_tasks(pool))
    results = await asyncio.gather(*(one(i, step, code, hero)
                                     for i, (step, code, _, hero, _) in enumerate(tasks)))
    return {"rates": {task[0]: r for task, r in zip(tasks, results, strict=True)}}


def _answer(state: State):
    pool, rates = state["pool"], state["rates"]
    code, title = pool.events[0]
    selected = pool.heroes[:TOP]
    scope = PlayerReview(leagueId=code, topic="player", player=pool.player, team=pool.team_id)
    notes = ["普通局个人出场按英雄合并全部分路，次数相同时按英雄 ID 数值升序取前三。",
             "蓝方一抢率按整届可一抢时选用次数除以机会数计算，不代表选手个人偏好。比赛服版本未知。"]
    evidence = AnalyticsEvidence(callId=state["call_id"], leagueId=code, league=title,
                                 sourceVersion=VERSION, facts=[], notes=notes, scope=scope)
    facts = evidence.facts

    def fact(label, value, hits=None, total=None):
        facts.append(AnalyticsFact(label=label, value=value, numerator=hits, denominator=total))

    def fraction(n, d):
        return f"{n}/{d}（{n/d:.2%}）" if d else "无有效机会"

    fact(f"{pool.team} · {pool.player} · 普通局英雄池", f"{len(pool.heroes)} 名英雄，{pool.games} 局")
    uses = sum(row[2] for row in selected)
    fact(f"前 {len(selected)} 名英雄合计出场占比", fraction(uses, pool.games), uses, pool.games)
    for _, name, n in selected:
        fact(f"{name} · 个人普通局出场", f"{n} 局")
    if selected:
        rest = pool.games - uses
        evidence.notes.append(f"{pool.player}共使用 {len(pool.heroes)} 名英雄，"
                              f"前 {len(selected)} 名占出场的 {uses/pool.games:.1%}，其余英雄合计出场 {rest} 局。")
    if len(pool.heroes) > TOP and selected[-1][2] == pool.heroes[TOP][2]:
        tied = "、".join(name for _, name, n in pool.heroes[TOP:] if n == selected[-1][2])
        evidence.notes.append(f"{tied}同为 {selected[-1][2]} 局，按并列规则未列入前三。")

    partial = len(pool.events) != 2 or len(selected) < TOP
    if len(pool.events) != 2:
        evidence.notes.append("未找到上一届同类赛事，无法计算变化。")
    if len(selected) < TOP:
        evidence.notes.append("有普通局记录的英雄不足三名，仅列已查到的结果。")
    for step, _, season, _, name in _tasks(pool):
        label = f"{season} · {name} · 蓝方一抢率"
        r = rates[step]
        if r is None:
            fact(label, "记录缺失或查询失败")
            partial = True
        else:
            fact(label, fraction(r.hits, r.total), r.hits, r.total)
            partial |= not r.total
    for rank, (_, name, _) in enumerate(selected):
        a, b = rates.get(f"hero_{rank}_current"), rates.get(f"hero_{rank}_previous")
        if a and b and a.total and b.total:
            diff = 100 * (a.hits / a.total - b.hits / b.total)
            fact(f"{name} · 本届减上一届", f"{diff:+.2f} 个百分点" if abs(diff) >= .005 else "0.00 个百分点")
    lines = [f"【赛事复盘 · {title}】" + ("（部分完成）" if partial else "")]
    lines.extend(f"{row.label}  {row.value}" for row in facts)
    lines.extend(evidence.notes)
    record("comparison", "partial" if partial else "ok", kind="answer", call_id=state["call_id"],
           deps=["player_pool", *rates], refs=list(range(len(facts))))
    return {"answer": ChatAnswer(reply="\n".join(lines), analyticsEvidence=evidence)}


@lru_cache(maxsize=1)
def _graph():
    graph = StateGraph(State)
    graph.add_node("profile", _pool)
    graph.add_node("editions", _rates)
    graph.add_node("summary", _answer)
    graph.add_edge(START, "profile")
    graph.add_edge("profile", "editions")
    graph.add_edge("editions", "summary")
    graph.add_edge("summary", END)
    return graph.compile()


async def compare_player(request: ChatRequest, *, league: str, team: str | None, player: str) -> ChatAnswer:
    reference = request.context.bp_reference
    if reference and not reference.live:
        record("comparison", "blocked", kind="plan", reason="scope")
        return ChatAnswer(reply="受限回放无法访问整届复盘。")
    fields = (league, player) if team is None else (league, player, team)
    if any(not s or len(s) > 80 or not s.strip() for s in fields):
        record("comparison", "clarify", kind="plan", reason="entity")
        return ChatAnswer(reply="请提供完整赛事和选手名称，重名时请补充战队。")
    try:
        await asyncio.to_thread(prepare_comparison, league.strip())
        state = State(league=league.strip(), team=team, player=player.strip(), call_id=uuid4().hex,
                      deadline=monotonic() + TIMEOUT - 0.1)
        with tracing_context(enabled=False):
            async with asyncio.timeout(TIMEOUT):
                result = await _graph().ainvoke(state, config={"recursion_limit": 4})
        return result["answer"]
    except LookupProblem as exc:
        return ChatAnswer(reply=str(exc))
    except (OSError, sqlite3.Error):
        record("comparison", "failed", kind="answer", reason="unavailable")
        return ChatAnswer(reply="赛事报告不可用或查询超时，请稍后重试。")
