"""把确定的查询拆成最小权限的子任务。开放式问答沿用原有的模型工具策略。"""

import asyncio
import re
from dataclasses import dataclass
from importlib import import_module
from time import perf_counter
from typing import Literal, get_args
from uuid import uuid4

from ..draft.decision import decision
from ..draft.checks import LaneCheck, local_report
from ..history.tournament import LookupProblem, query
from ..model.connection import CoachError
from ..schemas import ChatAnswer, ChatRequest, HeroReview, Lane, Message
from ..tools.legal_heroes import Citation, Lookup, lookup, verified_answer
from .routing import _EVENT, _PREVIOUS, local_query, plan_turn, report_draws, review_league
from .telemetry import current, elapsed, record, route

_RATE = re.compile(r"(?:蓝方)?(?:可)?(?:一抢|首抢|首选)(?:率|比例|频率|概率)|可一抢时.*选用")
_BREAK = re.compile(r"[，,。；;！？!?\n]+")
_QUERY = re.compile(r"哪些|名单|清单|能禁谁|可禁谁|能选谁|可选谁|列出|罗列|都有谁")
_PRONOUNS = {"", "他", "她", "它", "这名英雄", "该英雄", "这个英雄", "这位英雄", "谁"}
_LIMITED = "受限回放仅允许使用指定参考期，无法查询整届复盘。"


@dataclass(frozen=True)
class Task:
    kind: Literal["first_pick", "candidates", "comparison", "clarify", "blocked", "review", "draft", "fit", "lineups"]
    league: str | None = None
    hero: str | None = None
    previous: bool = False
    lane: Lane | None = None
    team: str | None = None
    player: str | None = None
    anchor: str | None = None
    hint: str = ""

    @property
    def tools(self):
        return {"first_pick": ("get_hero_stats",), "candidates": ("list_legal_heroes",),
                "comparison": ("get_player_stats", "get_hero_stats")}.get(self.kind, ())


def _comparison(text, prior):
    event = _EVENT.search(text)
    league = review_league(event[0], None) if event else None
    if not league or not league.startswith("20"):
        return Task("clarify", hint="请指定比较的起始赛事和年份。")
    # 支持“北京 WB 梓墨在 2025 年夏季赛…”和“2025年夏季赛北京WB梓墨…”。
    subject = text[:event.start()].removesuffix("在")
    if not subject:
        subject = re.split(r"普通局|最常|出场|使用|常用|英雄池", text[event.end():], 1)[0].rstrip("的")
    subject = re.sub(r"^(请问|请|比较|分析|查一下|选手)", "", subject)
    if subject in _PRONOUNS and prior and prior.topic == "player":
        return Task("comparison", league, team=prior.team, player=prior.player)
    match = re.fullmatch(r"(?:(.+?[A-Za-z]{2,6}|.+?狼队|.+?战队)[·.]?)?([\w·]{1,20})", subject)
    if subject in _PRONOUNS or not match:
        return Task("clarify", hint="请提供选手姓名和所在战队。")
    return Task("comparison", league, team=match[1], player=match[2])


def _pool(request, clauses):
    for clause in clauses:
        if check := local_query(clause):
            return Task(check)
        if not _QUERY.search(clause) or not re.search(r"本手|这手|当前|现在|可禁|可选|能禁|能选", clause):
            continue
        if _RATE.search(clause):
            continue
        normalized = re.sub(r"^(顺便|另外|再|也|并且|同时|那么|那|请问|并|以及)+", "", clause)
        policy = plan_turn(request.context, normalized)
        lanes = [lane for lane in get_args(Lane) if lane in clause]
        if len(lanes) > 1 or policy.candidates == "none":
            return Task("clarify", hint="请核对当前禁选方、操作类型，并指定单一分路或全部候选。")
        return Task("candidates", lane=lanes[0] if lanes else None)
    return None


def _first_pick(clause, prior, follow):
    event = review_league(clause, None)
    previous = bool(_PREVIOUS.search(clause))
    if event == "multiple":
        return Task("clarify", hint="请一次指定一届赛事。")
    anchor = None
    if previous and prior and event and not event.startswith("20"):
        anchor = prior.leagueId
    elif not event and prior:
        event = prior.leagueId
    entity = _EVENT.sub("", clause)
    entity = _PREVIOUS.sub("", entity)
    entity = re.sub(r"^(?:请问|请查一下|请查|请|再查|查一下|那么|那|同届|换成|改成|是|我说的是|在)+", "", entity)
    entity = _RATE.split(entity)[0].rstrip("的在呢是")
    if follow and previous and entity == "再看":
        entity = ""
    if entity in _PRONOUNS and isinstance(prior, HeroReview):
        entity = prior.hero
    if not entity or entity in _PRONOUNS or not re.fullmatch(r"[\w·.]{1,40}", entity):
        return Task("clarify", hint="请指定要查询一抢率的英雄全名或 ID。")
    if not event or not (anchor or event.startswith("20")):
        return Task("clarify", hint="请指定赛事和年份，以便核对一抢机会数。")
    return Task("first_pick", event, hero=entity, previous=previous, anchor=anchor)


def plan_tasks(request: ChatRequest) -> tuple[Task, ...]:
    """规则只接管可独立校验的事实型任务。其他意图由现有 TurnPolicy 处理。"""
    text = re.sub(r"\s+", "", request.messages[-1].content)
    prior = request.messages[-2].review if len(request.messages) > 1 else None
    restricted = request.context.bp_reference and not request.context.bp_reference.live
    if _PREVIOUS.search(text) and not prior and not re.search(r"20\d{2}", text):
        return (Task("clarify", hint="请先指定要参照的赛事、年份和查询对象。"),)
    if (_PREVIOUS.search(text) and _RATE.search(text) and re.search(r"使用|常用|英雄池|出场", text)
            and re.search(r"三名|三个|前三|前3|3名|TOP3", text, re.I)):
        return (Task("blocked", hint=_LIMITED) if restricted else _comparison(text, prior),)
    clauses = [part for part in _BREAK.split(text) if part]
    rates = [part for part in clauses if _RATE.search(part)]
    if len(rates) > 1:
        return (Task("clarify", hint="请一次指定一名英雄和一届赛事查询一抢率。"),)
    stat = rates[0] if rates else None
    if stat:
        stat = "".join(part for part in clauses if _EVENT.fullmatch(part)) + stat
    follow = bool(isinstance(prior, HeroReview) and len(request.messages) >= 3
                  and any(_RATE.search(m.content) for m in request.messages[:-1] if m.role == "user")
                  and (re.fullmatch(r"(?:那|再看|换成)?(?:上|前)一?届(?:呢)?[?？。]?", text)
                       or re.fullmatch(r"(?:那|换成|改成|不对[，,]?换成)[\w·]{1,18}[?？。]?", text))
                  and not re.search(r"本手|这手|当前|战队|选手|胜率|英雄池|禁用|怎么|如何|哪些|克制|配合|分路|出场", text))
    if (stat or follow) and (report_draws(stat or text) is not None
                             or (stat and re.search(r"胜率|禁用率|BP率|出场率|选用率", stat, re.I))):
        # 同一英雄的多项指标可由原有一次整届查询共同提供。
        return () if not restricted else (Task("blocked", hint=_LIMITED),)
    if not stat and not follow:
        # 有独立询问词的复盘子句才拆分，避免把“历史上对手常用打野”当作另一个问题。
        if len(clauses) > 1:
            review = next((c for c in clauses if re.search(r"多少|几局|几场|如何|怎样|查一下", c)
                           and plan_turn(request.context, c, prior).history == "analytics"), None)
            pool = _pool(request, clauses)
            if review and pool:
                return Task("review", hint=review), pool
            history = next((c for c in clauses if re.search(r"历史|赛事|20\d{2}|职业", c)
                            and re.search(r"分路|位置|哪条路|搭配|应对", c)
                            and plan_turn(request.context, c).history in {"lanes", "relations"}), None)
            if history:
                advice = next((c for c in clauses if c != history and re.search(r"本手|这手|当前", c)
                               and re.search(r"建议|推荐", c)), None)
                if pool or advice:
                    return Task("review", hint=history), pool or Task("draft", hint=advice)
        return ()
    if stat and not re.search(r"多少|如何|怎样|查|看|比例|几次|[?？]|率$|呢", stat):
        return ()  # 例如“一抢率高，本手还能禁谁”只提供背景。
    if restricted:
        primary = Task("blocked", hint=_LIMITED)
    else:
        primary = _first_pick(stat or clauses[-1], prior, follow)
    pool = _pool(request, clauses)
    if not pool:
        advice = next((c for c in clauses if not _RATE.search(c) and
                       re.search(r"本手|这手|当前", c) and re.search(r"推荐|建议", c)), None)
        if advice:
            pool = Task("draft", hint=advice)
    return (primary, pool) if pool else (primary,)


def candidate_answer(request, task):
    call = uuid4().hex
    start = perf_counter()
    result = lookup(request.context, Lookup(lane=task.lane), call)
    hero = result.heroes[0].id if result.heroes else None
    answer = verified_answer(request.context, result, Citation(callId=call, exampleHeroId=hero))
    record("candidates", "ok", call_id=call, ms=elapsed(start), refs=[0] if hero else [])
    return answer


async def _rate(task):
    call = uuid4().hex
    start = perf_counter()
    record("hero_stats", "running", call_id=call)
    try:
        stats = await asyncio.to_thread(query, call, task.league, "hero", hero=task.hero, turn=None,
                                        relative="previous" if task.previous else None, anchor=task.anchor)
    except LookupProblem as exc:
        record("hero_stats", "clarify", ms=elapsed(start), reason="lookup", call_id=call)
        return ChatAnswer(reply=str(exc))
    rows = [(i, f) for i, f in enumerate(stats.facts) if f.label.startswith("蓝方可一抢时选用")]
    fact = rows[0][1] if len(rows) == 1 else None
    if (stats.callId != call or not isinstance(stats.scope, HeroReview) or not stats.scope.hero
            or not fact or fact.numerator is None or fact.denominator is None
            or not 0 <= fact.numerator <= fact.denominator
            or task.hero.casefold() not in {stats.scope.hero, fact.label.removeprefix("蓝方可一抢时选用").casefold()}):
        record("hero_stats", "partial", reason="missing", call_id=call, ms=elapsed(start))
        return ChatAnswer(reply="缺少可核对的一抢数据。")
    record("hero_stats", "ok" if fact.denominator else "partial", ms=elapsed(start), call_id=call, refs=[rows[0][0]])
    return ChatAnswer(reply=f"【赛事复盘 · {stats.league}】\n{fact.label}  {fact.value}", analyticsEvidence=stats)


async def execute(request, tasks, ask):
    primary = tasks[0]
    if primary.kind == "comparison":
        route("comparison")
        module = await asyncio.to_thread(import_module, "..agent.comparison", __package__)
        return await module.compare_player(request, league=primary.league, team=primary.team, player=primary.player)
    route("mixed" if len(tasks) > 1 else "review" if primary.kind == "first_pick" else "clarify")
    if primary.kind in ("clarify", "blocked"):
        record("scope", primary.kind, kind="plan", reason="scope")
        answer = ChatAnswer(reply=primary.hint)
    elif primary.kind == "review":
        question = Message(role="user", content=primary.hint)
        answer = await ask(request.model_copy(update={"messages": [*request.messages[:-1], question]}))
    else:
        answer = await _rate(primary)
    if len(tasks) > 1:
        second = tasks[1]
        if second.kind == "clarify":
            record("candidates", "partial", reason="scope")
            answer.reply += "\n\n" + second.hint
        elif second.kind in ("fit", "lineups"):
            start = perf_counter()
            check = LaneCheck(context=request.context, check=second.kind)
            answer.reply += "\n\n【本手核对】\n" + await asyncio.to_thread(local_report, check)
            record("local_check", "ok", ms=elapsed(start))
        elif second.kind == "draft":
            await append_draft(answer, request, second.hint, ask)
        else:
            pool = candidate_answer(request, second)
            answer.evidence = pool.evidence
            answer.reply += "\n\n【本手候选】\n" + pool.reply
        if not answer.analyticsEvidence and primary.kind != "review":
            record("mixed", "partial", kind="answer", reason="missing")
    return answer


async def append_draft(answer, request, hint, ask):
    """本手建议独立于赛事复盘。上游失败仍可交付已核对的统计和本地候选。"""
    isolated = ChatRequest(context=request.context, messages=[Message(role="user", content=hint)])
    try:
        trace = current()
        deadline = trace.deadline.when() if trace and trace.deadline else None
        # 给已经成功的复盘保留组装结果的时间，客户端取消仍向外传播。
        async with asyncio.timeout_at(deadline - 0.5 if deadline else None):
            draft = await ask(isolated, draft_only=True)
    except (CoachError, TimeoutError):
        record("mixed", "partial", kind="answer", reason="unavailable")
        local = await asyncio.to_thread(decision, request.context)
        answer.reply += "\n\n【本手建议未完成，以下为本地方案】\n" + local.render()
        answer.reply += "\n可发送「重试本手建议」按当前局面重新分析。"
    else:
        answer.reply += "\n\n【本手建议】\n" + draft.reply
