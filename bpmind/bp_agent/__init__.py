"""从已确认的 BP 局面启动一轮独立咨询，并按本次证据生成回答。"""

import json

from langchain.agents import AgentState, create_agent
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, ToolMessage

from ..contracts import CandidateEvidence, ChatAnswer, ChatRequest
from ..prompts import chat_instructions, model_snapshot
from ..routing import plan_turn
from ..tools.legal_heroes import Citation, verified_answer
from .bindings import BPTurn, CANDIDATES
from .middleware import restrict_to_bp_turn


def _answer(turn: BPTurn, state: AgentState[Citation]) -> ChatAnswer:
    evidence_message, latest = state["messages"][-2:]
    if isinstance(evidence_message, ToolMessage) and evidence_message.name == CANDIDATES.tool.name:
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
    turn = BPTurn(request.context, policy)
    snapshot = await model_snapshot(request.context, include_relations=policy.candidates != "required")
    agent = create_agent(
        model=model, tools=[spec.tool for spec in turn.tools], context_schema=BPTurn,
        middleware=[restrict_to_bp_turn], name="bpmind_bp",
        system_prompt=chat_instructions(policy, has_evidence="bpEvidence" in snapshot),
    )
    messages = [
        ("user", json.dumps(snapshot, ensure_ascii=False, separators=(",", ":"))),
        *((item.role, item.content) for item in request.messages),
    ]
    state = await agent.ainvoke({"messages": messages}, context=turn, config={"recursion_limit": 4})
    return _answer(turn, state)
