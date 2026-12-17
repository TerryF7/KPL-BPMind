"""按当前授权构建查询图，核对工具证据及结构化引用。"""

from langchain.agents import AgentState, create_agent
from langchain.agents.structured_output import StructuredOutputError
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, ToolMessage
from langgraph.errors import GraphRecursionError

from ..schemas import CandidateEvidence, ChatAnswer, Context
from ..services.routing import TurnPolicy
from ..services.telemetry import record
from ..tools.legal_heroes import Citation, verified_answer
from .bindings import BPTurn, CANDIDATES
from .middleware import restrict_to_bp_turn, trace_tool
from .recovery import NoMatchAfterRepair
from .replies import text_answer
from .review import review_answer
from .statistics import statistics_answer


def _answer(turn: BPTurn, state: AgentState[Citation]) -> ChatAnswer:
    evidence_message, latest = state["messages"][-2:]
    if turn.policy.history == "analytics":
        if not isinstance(evidence_message, ToolMessage):
            raise ValueError("缺少本次赛事查询。")
        turn.require_tool(evidence_message.name)
        question = next((m.text for m in reversed(state["messages"]) if isinstance(m, HumanMessage)), "")
        return review_answer(evidence_message, state.get("structured_response"), question)
    if isinstance(evidence_message, ToolMessage) and evidence_message.name == CANDIDATES.tool.name:
        evidence = evidence_message.artifact
        citation = state.get("structured_response")
        if (evidence_message.status != "success"
                or not isinstance(evidence, CandidateEvidence) or evidence.callId != evidence_message.tool_call_id
                or not isinstance(citation, Citation)):
            raise ValueError("缺少本次工具证据或模型引用。")
        answer = verified_answer(turn.position, evidence, citation)
        refs = [i for i, h in enumerate(evidence.heroes) if h.id == citation.exampleHeroId]
        record("citation", "ok", kind="answer", call_id=evidence.callId, refs=refs)
        return answer
    if turn.policy.candidates == "required" or state.get("structured_response") is not None:
        raise ValueError("缺少候选工具证据。")
    answer = text_answer(latest)
    if isinstance(evidence_message, ToolMessage):
        return statistics_answer(turn, state["messages"], answer.reply)
    return answer


async def run_with_tools(model: BaseChatModel, position: Context, policy: TurnPolicy,
                         instructions: str, messages: list[tuple[str, str]]) -> ChatAnswer:
    turn = BPTurn(position, policy)
    agent = create_agent(
        model=model, tools=[spec.tool for spec in turn.tools], context_schema=BPTurn,
        system_prompt=instructions, middleware=[restrict_to_bp_turn, trace_tool], name="bpmind_bp",
    )
    try:
        # 调用、查询、可选的修正与重查、最终回答。请求预算另由 telemetry 限制。
        state = await agent.ainvoke({"messages": messages}, context=turn, config={"recursion_limit": 6})
    except NoMatchAfterRepair:
        return ChatAnswer(reply="修正后仍无匹配记录，请核对查询对象和赛事范围。")
    except (StructuredOutputError, GraphRecursionError) as error:
        raise ValueError("本次工具查询未通过校验。") from error
    return _answer(turn, state)
