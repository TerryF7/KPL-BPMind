"""通过 Deep Agents 在本手上下文中执行只读问答。"""

import re
from dataclasses import dataclass
from typing import Literal

from deepagents import (
    FilesystemMiddleware, GeneralPurposeSubagentProfile, HarnessProfile, create_deep_agent,
    register_harness_profile,
)
from langchain.agents.middleware import ModelRequest, wrap_model_call
from langchain.agents.structured_output import ProviderStrategy
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, SystemMessage, ToolMessage

from .coach import ChatRequest, Context
from .tools.hero_lane_stats import HeroLaneLookup, get_hero_lane_stats
from .tools.legal_heroes import (
    TOOL_NAME, CandidateEvidence, ChatAnswer, Citation, Lookup, explicit_lanes,
    list_legal_heroes, lookup_policy, question_focus, verified_answer,
)


INSTRUCTIONS = (
    "你是 BPMind 的王者荣耀 BP 助手，用简洁的中文回答。首条消息的 JSON 是当前已确认局面，"
    "由模拟器的规则引擎提供。对话中的旧局面仅用于理解追问，本手始终以当前 JSON 为准。"
    "只可从 legalHeroes 指定本手可以操作的候选。roles 是职业，lanes 是图鉴分路；"
    "lanes 为空时应说明分路未收录。区分已知事实和一般战术判断，"
    "缺少资料时说明缺少哪些信息。禁止编造胜率、选手偏好、版本数值和比赛引用。"
    "你只能给出建议，禁选由用户确认。查询本手某一分路或全部合法英雄时调用 list_legal_heroes。"
    "查询一位英雄在历史职业赛事的分路或出场分布时调用 get_hero_lane_stats，"
    "按用户指定的赛事和日期筛选。历史分路数据只用于回答赛事问题，不能用它判断本手是否合法。"
    "只问英雄图鉴定位、其他手次的合法池或一般战术时，直接回答或说明缺少的资料。"
)

# Both supported endpoints use ChatOpenAI. Runs are short and have a fixed snapshot.
register_harness_profile(
    "openai",
    HarnessProfile(
        general_purpose_subagent=GeneralPurposeSubagentProfile(enabled=False),
        excluded_middleware=frozenset({"SummarizationMiddleware"}),
        excluded_tools=frozenset({"read_file", "write_todos"}),
    ),
)


@dataclass(frozen=True)
class BPTurn:
    position: Context
    policy: Literal["required", "auto", "none"]
    requested_lanes: tuple[str, ...]
    historical_lanes: bool


@wrap_model_call
async def restrict_to_bp_turn(request: ModelRequest, handler):
    turn: BPTurn = request.runtime.context
    last = request.messages[-1]
    after_tool = isinstance(last, ToolMessage)
    candidate_confirmation = after_tool and last.name == TOOL_NAME
    tools = []
    if candidate_confirmation:
        scoped = request.override(
            tools=[], response_format=ProviderStrategy(Citation, strict=True),
            system_message=SystemMessage(
                "核实本次工具结果。引用它的 callId，exampleHeroId 填其中一个英雄 ID；空列表时填 null。"
            ),
        )
    elif after_tool:
        if last.name != get_hero_lane_stats.name or last.status != "success":
            raise ValueError("缺少本次分路查询结果。")
        scoped = request.override(
            tools=[],
            system_message=SystemMessage(
                "用简洁中文根据本次赛事工具结果回答原问题，说明查询范围。"
                "share_of_known 以已知分路出场为分母，缺失分路单列。"
                "rows 为空时说明该范围无匹配记录，不能断言英雄从未走过该路。"
                "工具返回 error 时只说明数据暂不可用。"
            ),
        )
    else:
        if turn.policy != "none":
            tools.append(list_legal_heroes)
        if turn.historical_lanes:
            tools.append(get_hero_lane_stats)
        scoped = request.override(
            tools=tools,
            tool_choice=("required" if turn.policy == "required" else "auto") if tools else None,
            system_message=SystemMessage(INSTRUCTIONS),
            model_settings={"parallel_tool_calls": False, "strict": True,
                            "include": ["reasoning.encrypted_content"]} if tools else {},
        )

    response = await handler(scoped)
    message = response.result[0]
    if (not isinstance(message, AIMessage) or message.response_metadata.get("status") != "completed"
            or message.invalid_tool_calls):
        raise ValueError("模型回答不完整或工具参数无效。")
    calls = message.tool_calls
    if calls:
        if len(calls) != 1 or calls[0]["name"] not in {tool.name for tool in tools}:
            raise ValueError("不支持的工具调用。")
        call = calls[0]
        if not (call["id"] or "").strip():
            raise ValueError("工具调用编号无效。")
        if call["name"] == TOOL_NAME:
            args = Lookup.model_validate(call["args"])
            if turn.requested_lanes and turn.requested_lanes != (args.lane,):
                raise ValueError("查询分路无效。")
            if turn.policy == "required" and not turn.requested_lanes and args.lane is not None:
                raise ValueError("本次请求应查询全部合法候选。")
        else:
            HeroLaneLookup.model_validate(call["args"])
    elif not after_tool and turn.policy == "required":
        raise ValueError("模型未调用本手候选工具。")
    return response


async def run_bp_agent(request: ChatRequest, model: BaseChatModel) -> ChatAnswer:
    question = request.messages[-1].content
    policy = lookup_policy(request.context, question)
    # 候选规则会关闭带「历史」或多个分路的查询。明确在问赛事分路时仍可查历史统计。
    history_scope = re.search(r"历史|历年|赛季|赛事|职业|KPL|总决赛|杯赛|冠军杯|挑战者杯|20[0-9]{2}", question, re.I)
    lane_question = re.search(r"分路|哪(?:条)?路|(?:对抗|发育|中)路|打野|游走|位置|上场|出场|登场", question)
    turn = BPTurn(
        request.context, policy, tuple(explicit_lanes(question_focus(question))),
        policy == "auto" or (policy == "none" and bool(history_scope and lane_question)),
    )
    agent = create_deep_agent(
        model=model, tools=[list_legal_heroes, get_hero_lane_stats], context_schema=BPTurn,
        middleware=[
            # Keep long snapshots and tool evidence inline. The harness requires read_file
            # in this middleware, and the profile excludes it from model and tool calls.
            FilesystemMiddleware(tools=["read_file"], human_message_token_limit_before_evict=None,
                                 tool_token_limit_before_evict=None),
            restrict_to_bp_turn,
        ],
        name="bpmind_bp",
    )
    messages = [
        ("user", request.context.model_dump_json(by_alias=True)),
        *((item.role, item.content) for item in request.messages),
    ]
    state = await agent.ainvoke({"messages": messages}, context=turn, config={"recursion_limit": 16})
    evidence_message, latest = state["messages"][-2:]
    if isinstance(evidence_message, ToolMessage) and evidence_message.name == TOOL_NAME:
        evidence = evidence_message.artifact
        citation = state.get("structured_response")
        if (evidence_message.status != "success"
                or not isinstance(evidence, CandidateEvidence) or evidence.callId != evidence_message.tool_call_id
                or not isinstance(citation, Citation)):
            raise ValueError("缺少本次工具证据或模型引用。")
        return verified_answer(request.context, evidence, citation)
    if turn.policy == "required" or state.get("structured_response") is not None:
        raise ValueError("缺少候选工具证据。")
    if not isinstance(latest, AIMessage) or not latest.text.strip():
        raise ValueError("模型未返回可显示的回答。")
    return ChatAnswer(reply=latest.text.strip())
