"""单手问答最多一次只读查询，工具返回后只允许回答或引用。"""

import json
from dataclasses import dataclass

from langchain.agents import create_agent
from langchain.agents.middleware import ModelRequest, wrap_model_call
from langchain.agents.structured_output import ProviderStrategy
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, SystemMessage, ToolMessage

from .contracts import CandidateEvidence, ChatAnswer, ChatRequest, Context
from .prompts import CITATION_GUIDANCE, LANE_REPLY, RELATION_REPLY, chat_instructions, model_snapshot
from .routing import TurnPolicy, plan_turn
from .tools.bp_relations import RelationLookup, get_bp_relations
from .tools.hero_lane_stats import HeroLaneLookup, get_hero_lane_stats
from .tools.legal_heroes import TOOL_NAME, Citation, Lookup, list_legal_heroes, verified_answer


@dataclass(frozen=True)
class BPTurn:
    position: Context
    policy: TurnPolicy


def _tools(policy: TurnPolicy):
    tools = [] if policy.candidates == "none" else [list_legal_heroes]
    if policy.history == "lanes":
        tools.append(get_hero_lane_stats)
    elif policy.history == "relations":
        tools.append(get_bp_relations)
    return tools


def _follow_up(request: ModelRequest, result: ToolMessage) -> ModelRequest:
    if result.status != "success":
        raise ValueError("缺少本次工具查询结果。")
    if result.name == TOOL_NAME:
        return request.override(
            tools=[], response_format=ProviderStrategy(Citation, strict=True),
            system_message=SystemMessage(CITATION_GUIDANCE),
        )
    if result.name == get_bp_relations.name:
        instructions = RELATION_REPLY
    elif result.name == get_hero_lane_stats.name:
        instructions = LANE_REPLY
    else:
        raise ValueError("未知的工具查询结果。")
    return request.override(tools=[], system_message=SystemMessage(instructions))


def _validate_call(message: AIMessage, request: ModelRequest, *, required: bool) -> None:
    calls = message.tool_calls
    if not calls:
        if required:
            raise ValueError("模型未调用本手候选工具。")
        return
    if len(calls) != 1 or calls[0]["name"] not in {tool.name for tool in request.tools}:
        raise ValueError("不支持的工具调用。")
    call = calls[0]
    if not (call["id"] or "").strip():
        raise ValueError("工具调用编号无效。")
    if call["name"] == TOOL_NAME:
        args = Lookup.model_validate(call["args"])
        lanes = request.runtime.context.policy.requested_lanes
        if lanes and lanes != (args.lane,):
            raise ValueError("查询分路无效。")
        if required and not lanes and args.lane is not None:
            raise ValueError("本次请求应查询全部合法候选。")
    elif call["name"] == get_bp_relations.name:
        RelationLookup.model_validate(call["args"])
    else:
        HeroLaneLookup.model_validate(call["args"])


@wrap_model_call
async def restrict_to_bp_turn(request: ModelRequest, handler):
    last = request.messages[-1]
    if isinstance(last, ToolMessage):
        request = _follow_up(request, last)
    elif request.tools:
        policy = request.runtime.context.policy
        request = request.override(
            tool_choice="required" if policy.candidates == "required" else "auto",
            model_settings={"parallel_tool_calls": False, "strict": True, "include": ["reasoning.encrypted_content"]},
        )
    response = await handler(request)
    message = response.result[0]
    if (not isinstance(message, AIMessage) or message.response_metadata.get("status") != "completed"
            or message.invalid_tool_calls):
        raise ValueError("模型回答不完整或工具参数无效。")
    _validate_call(message, request, required=request.tool_choice == "required")
    return response


def _answer(turn: BPTurn, state: dict) -> ChatAnswer:
    evidence_message, latest = state["messages"][-2:]
    if isinstance(evidence_message, ToolMessage) and evidence_message.name == TOOL_NAME:
        evidence = evidence_message.artifact
        citation = state.get("structured_response")
        if (evidence_message.status != "success"
                or not isinstance(evidence, CandidateEvidence) or evidence.callId != evidence_message.tool_call_id
                or not isinstance(citation, Citation)):
            raise ValueError("缺少本次工具证据或模型引用。")
        return verified_answer(turn.position, evidence, citation)
    if turn.policy.candidates == "required" or state.get("structured_response") is not None:
        raise ValueError("缺少候选工具证据。")
    if not isinstance(latest, AIMessage) or not latest.text.strip():
        raise ValueError("模型未返回可显示的回答。")
    return ChatAnswer(reply=latest.text.strip())


async def run_bp_agent(request: ChatRequest, model: BaseChatModel) -> ChatAnswer:
    policy = plan_turn(request.context, request.messages[-1].content)
    snapshot = await model_snapshot(request.context, include_relations=policy.candidates != "required")
    turn = BPTurn(request.context, policy)
    agent = create_agent(
        model=model, tools=_tools(policy), context_schema=BPTurn, middleware=[restrict_to_bp_turn],
        system_prompt=chat_instructions(policy, has_evidence="bpEvidence" in snapshot), name="bpmind_bp",
    )
    messages = [
        ("user", json.dumps(snapshot, ensure_ascii=False, separators=(",", ":"))),
        *((item.role, item.content) for item in request.messages),
    ]
    state = await agent.ainvoke({"messages": messages}, context=turn, config={"recursion_limit": 4})
    return _answer(turn, state)
