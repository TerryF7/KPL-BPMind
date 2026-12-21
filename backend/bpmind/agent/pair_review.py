"""逐手评审。独立请求只读各自的事实投影，只有程序能合并意见。"""

import asyncio
from dataclasses import dataclass
from functools import lru_cache
from time import perf_counter
from typing import TypedDict

from langchain_core.exceptions import ModelRefusalError
from langchain_core.language_models import BaseChatModel
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langsmith import tracing_context
from openai import APIError, APITimeoutError

from ..draft.pair_review import compare_choices
from ..model.connection import CoachError
from ..schemas import ChatAnswer, PairOpinion, PairReviewResult, PairRole
from ..services import telemetry
from . import review_choices
from .replies import ReplyError, validate_response
from .review_prompts import build_request
from .review_validation import RejectedOpinion, verify_opinion

ROLE_TIMEOUT = 25.0
_ROLES: tuple[PairRole, ...] = ("lineup", "opponent")


@dataclass(frozen=True)
class _Session:
    model: BaseChatModel
    limit: int
    names: dict[str, str]
    effort: str | None
    menu: bool
    concise: bool


class _State(TypedDict, total=False):
    prepared: PairReviewResult
    lineup: PairOpinion | None
    opponent: PairOpinion | None
    answer: ChatAnswer


async def _assess(prepared: PairReviewResult, session: _Session, roles: tuple[PairRole, ...]):
    request = build_request(prepared, roles, session.names, concise=session.concise, menu=session.menu)
    start = perf_counter()
    for role in roles:
        telemetry.record(role, "running", kind="plan", deps=["pair_evidence"])
    deadline = telemetry.current().deadline if telemetry.current() else None
    timeout = ROLE_TIMEOUT
    if deadline and deadline.when() is not None:
        timeout = min(timeout, deadline.when() - asyncio.get_running_loop().time() - .25)
    try:
        if timeout <= 0:
            raise TimeoutError
        async with asyncio.timeout(timeout):
            params = {"response_format": request.response_format, "max_tokens": session.limit}
            if session.effort is not None:
                params["reasoning_effort"] = session.effort
            bound = session.model.bind(**params)
            raw = await telemetry.model_request(lambda: bound.ainvoke(request.messages),
                                                step="model_" + request.label)
        validate_response(raw)
        choices = request.decode(raw.text)
    except (TimeoutError, APITimeoutError):
        reason = "deadline"
    except CoachError as exc:
        if exc.status != 429:
            raise
        reason = "budget"
    except ReplyError as exc:
        reason = exc.reason
    except ModelRefusalError:
        reason = "refusal"
    except ValueError:
        reason = "invalid_format"
    except APIError:
        reason = "model_error"
    else:
        reason = None

    facts = [f.id for o in prepared.options for f in o.facts]
    opinions = {}
    for role in roles:
        opinion, failure = None, reason
        if not failure:
            try:
                opinion = verify_opinion(prepared, role, choices[role], session.names.values())
                if opinion is None:
                    failure = "abstain"
            except RejectedOpinion as exc:
                failure = str(exc)
        telemetry.record(role, "ok" if opinion else "partial", kind="plan", reason=failure,
                         ms=telemetry.elapsed(start), deps=["pair_evidence"],
                         refs=[facts.index(ref) for ref in opinion.refs] if opinion else [])
        opinions[role] = opinion
    return opinions


async def _lineup(state: _State, runtime: Runtime[_Session]):
    return await _assess(state["prepared"], runtime.context, ("lineup",))


async def _opponent(state: _State, runtime: Runtime[_Session]):
    return await _assess(state["prepared"], runtime.context, ("opponent",))


def _merge(state: _State, runtime: Runtime[_Session]):
    prepared = state["prepared"]
    reviews = [state[role] for role in _ROLES if state[role]]
    options = {option.id: option for option in prepared.options}
    if not reviews:
        status, reply = "local", "未获得通过核验的意见，以下是本地候选。"
    elif len(reviews) == 1:
        role = "阵容分析" if reviews[0].role == "lineup" else "对手分析"
        status, reply = "partial", f"仅{role}通过核验，建议{options[reviews[0].option_id].title}。另一方没有有效意见。"
    elif reviews[0].option_id == reviews[1].option_id:
        status, reply = "agree", "两方意见一致，建议" + options[reviews[0].option_id].title + "。"
    else:
        status = "disagree"
        left, right = (options[r.option_id] for r in reviews)
        comparison = compare_choices(left, right, runtime.context.names)
        reviews[1] = reviews[1].model_copy(update={"comparison": comparison})
        common = set(left.hero_ids) & set(right.hero_ids)
        if len(left.hero_ids) == 1:
            reply = f"两种观点不同。阵容分析建议{left.title}，对手分析建议{right.title}。"
        elif len(common) == 1:
            names = runtime.context.names
            shared, = common
            a, = set(left.hero_ids) - common
            b, = set(right.hero_ids) - common
            reply = f"双方都选{names[shared]}，分歧在搭档。阵容分析建议{names[a]}，对手分析建议{names[b]}。"
        else:
            reply = "双方选择不同。请比较己方补位收益与对手应对空间，再决定采用哪一组。"
    if reviews and runtime.context.menu:
        reply += "本次评审使用独立Prompt，模型从给定选项中选择战术建议。"
    telemetry.record("pair_merge", "ok" if len(reviews) == 2 else "partial", kind="answer",
                     deps=list(_ROLES), reason="disagree" if status == "disagree" else None)
    result = prepared.model_copy(update={"status": status, "reviews": reviews})
    return {"answer": ChatAnswer(reply=reply, pairReview=result)}


@lru_cache(maxsize=1)
def _graph():
    graph = StateGraph(_State, context_schema=_Session)
    graph.add_node("assess_lineup", _lineup)
    graph.add_node("assess_opponent", _opponent)
    graph.add_node("merge", _merge)
    graph.add_edge(START, "assess_lineup")
    graph.add_edge(START, "assess_opponent")
    graph.add_edge(["assess_lineup", "assess_opponent"], "merge")
    graph.add_edge("merge", END)
    return graph.compile()


async def run_review(prepared: PairReviewResult, model: BaseChatModel, *, names: dict[str, str],
                     single=False, output_limit=2000, effort: str | None = None, common_prompt=False) -> ChatAnswer:
    if not prepared.options:
        return ChatAnswer(reply=prepared.source, pairReview=prepared)
    # 离线对照只切换提示词和输出结构，保留供应商的推理强度与请求预算。
    menu = not common_prompt and review_choices.enabled(getattr(model, "model_name", ""), effort)
    session = _Session(model, output_limit, names, effort, menu=menu, concise=effort == "none" and not common_prompt)
    with tracing_context(enabled=False):
        if single:
            choices = await _assess(prepared, session, _ROLES)
            return _merge({"prepared": prepared, **choices}, Runtime(context=session))["answer"]
        state = await _graph().ainvoke({"prepared": prepared}, context=session, config={"recursion_limit": 4})
        return state["answer"]
