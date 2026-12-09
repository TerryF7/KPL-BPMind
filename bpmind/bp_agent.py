"""通过 Deep Agents 在本手上下文中执行只读问答。"""

from dataclasses import dataclass
from typing import Literal

from deepagents import (
    FilesystemMiddleware, GeneralPurposeSubagentProfile, HarnessProfile, create_deep_agent,
    register_harness_profile,
)
from langchain.agents.middleware import ModelRequest, wrap_model_call
from langchain.agents.structured_output import ProviderStrategy
from langchain.tools import ToolRuntime, tool
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, SystemMessage, ToolMessage

from .candidate_tool import (
    TOOL_NAME, CandidateEvidence, ChatAnswer, Citation, Lane, Lookup, explicit_lanes,
    lookup, lookup_policy, question_focus, verified_answer,
)

from .coach import ChatRequest, Context


INSTRUCTIONS = (
    "你是 BPMind 的王者荣耀 BP 助手，用简洁的中文回答。首条消息的 JSON 是当前已确认局面，"
    "由模拟器的规则引擎提供。对话中的旧局面仅用于理解追问，本手始终以当前 JSON 为准。"
    "只可从 legalHeroes 指定本手可以操作的候选。roles 是职业，lanes 是图鉴分路；"
    "lanes 为空时应说明分路未收录。区分已知事实和一般战术判断，"
    "缺少资料时说明缺少哪些信息。系统没有连接赛事数据库，禁止编造胜率、选手偏好、"
    "版本数值和比赛引用。你只能给出建议，禁选由用户确认。查询本手某一分路或全部合法英雄时调用 "
    "list_legal_heroes；战术、个别英雄原因、历史局面或其他行动方的问题用普通文本回答。"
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


@tool(TOOL_NAME, response_format="content_and_artifact")
def list_legal_heroes(lane: Lane | None, runtime: ToolRuntime[BPTurn]) -> tuple[str, CandidateEvidence]:
    """列出本手合法候选。lane 填图鉴分路，查询全部英雄时填 null。"""
    evidence = lookup(runtime.context.position, Lookup(lane=lane), runtime.tool_call_id)
    return evidence.model_dump_json(), evidence


@wrap_model_call
async def restrict_to_bp_turn(request: ModelRequest, handler):
    turn: BPTurn = request.runtime.context
    confirmation = isinstance(request.messages[-1], ToolMessage)
    if confirmation:
        scoped = request.override(
            tools=[], response_format=ProviderStrategy(Citation, strict=True),
            system_message=SystemMessage(
                "核实本次工具结果。引用它的 callId，exampleHeroId 填其中一个英雄 ID；空列表时填 null。"
            ),
        )
    else:
        use_tool = turn.policy != "none"
        scoped = request.override(
            tools=[list_legal_heroes] if use_tool else [],
            tool_choice=turn.policy if use_tool else None,
            system_message=SystemMessage(INSTRUCTIONS),
            model_settings={"parallel_tool_calls": False, "strict": True,
                            "include": ["reasoning.encrypted_content"]} if use_tool else {},
        )

    response = await handler(scoped)
    message = response.result[0]
    if (not isinstance(message, AIMessage) or message.response_metadata.get("status") != "completed"
            or message.invalid_tool_calls):
        raise ValueError("模型回答不完整或工具参数无效。")
    calls = message.tool_calls
    if calls:
        if confirmation or turn.policy == "none" or len(calls) != 1 or calls[0]["name"] != TOOL_NAME:
            raise ValueError("不支持的工具调用。")
        call = calls[0]
        args = Lookup.model_validate(call["args"])
        if not (call["id"] or "").strip() or (turn.requested_lanes and turn.requested_lanes != (args.lane,)):
            raise ValueError("工具调用编号或查询分路无效。")
        if turn.policy == "required" and not turn.requested_lanes and args.lane is not None:
            raise ValueError("本次请求应查询全部合法候选。")
    elif not confirmation and turn.policy == "required":
        raise ValueError("模型未调用本手候选工具。")
    return response


async def run_bp_agent(request: ChatRequest, model: BaseChatModel) -> ChatAnswer:
    question = request.messages[-1].content
    turn = BPTurn(
        request.context, lookup_policy(request.context, question), tuple(explicit_lanes(question_focus(question))),
    )
    agent = create_deep_agent(
        model=model, tools=[list_legal_heroes], context_schema=BPTurn,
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
    if isinstance(evidence_message, ToolMessage):
        evidence = evidence_message.artifact
        citation = state.get("structured_response")
        if (evidence_message.status != "success" or evidence_message.name != TOOL_NAME
                or not isinstance(evidence, CandidateEvidence) or evidence.callId != evidence_message.tool_call_id
                or not isinstance(citation, Citation)):
            raise ValueError("缺少本次工具证据或模型引用。")
        return verified_answer(request.context, evidence, citation)
    if turn.policy == "required" or state.get("structured_response") is not None:
        raise ValueError("缺少候选工具证据。")
    if not isinstance(latest, AIMessage) or not latest.text.strip():
        raise ValueError("模型未返回可显示的回答。")
    return ChatAnswer(reply=latest.text.strip())
