"""把本手授权的查询绑定到 LangChain，领域查询无需了解模型或工具运行时。"""

import json
from dataclasses import dataclass

from langchain.tools import BaseTool, ToolRuntime, tool

from ..model.prompts import CITATION_GUIDANCE, LANE_REPLY, RELATION_REPLY
from ..schemas import CandidateEvidence, Context, Lane, StrictModel
from ..services.routing import TurnPolicy
from ..tools.bp_relations import RelationLookup, hero_relations
from ..tools.hero_lane_stats import HeroLaneLookup, lane_stats
from ..tools.legal_heroes import Citation, Lookup, lookup
from .review import REVIEW_TOOLS, SELECT_PROMPT, Selection


@dataclass(frozen=True)
class ToolSpec:
    tool: BaseTool
    arguments: type[StrictModel]
    reply_instructions: str
    reply_schema: type[StrictModel] | None = None


@dataclass(frozen=True)
class BPTurn:
    position: Context
    policy: TurnPolicy

    @property
    def tools(self) -> tuple[ToolSpec, ...]:
        return tuple(TOOLS[query] for query in self.policy.queries)

    def require_tool(self, name: str | None) -> ToolSpec:
        for spec in self.tools:
            if spec.tool.name == name:
                return spec
        raise ValueError("本手未开放该工具。")

    def validate_query(self, name: str, arguments: dict) -> None:
        spec = self.require_tool(name)
        args = spec.arguments.model_validate(arguments)
        if isinstance(args, Lookup):
            lanes = self.policy.requested_lanes
            if lanes and lanes != (args.lane,):
                raise ValueError("查询分路无效。")
            if self.policy.candidates == "required" and not lanes and args.lane is not None:
                raise ValueError("本次请求应查询全部合法候选。")


@tool(response_format="content_and_artifact")
def list_legal_heroes(lane: Lane | None, runtime: ToolRuntime[BPTurn]) -> tuple[str, CandidateEvidence]:
    """列出本手合法候选。lane 填图鉴分路，查询全部英雄时填 null。"""
    evidence = lookup(runtime.context.position, Lookup(lane=lane), runtime.tool_call_id)
    return evidence.model_dump_json(), evidence


@tool
def get_bp_relations(hero: str, turn: int | None, runtime: ToolRuntime[BPTurn]) -> str:
    """查一位英雄在本次限定的近期 KPL 比赛里的常见搭档、后续应对、双选和禁用。

    hero 填英雄全名或 ID。turn 填要观察的后续操作手次（1–20），查全部手次及同队搭配填 null。
    不能用它判断合法性或证明胜率、因果关系。模型不能更改日期或赛事。
    """
    result = hero_relations(runtime.context.position.bp_reference, RelationLookup(hero=hero, turn=turn))
    return json.dumps(result, ensure_ascii=False, separators=(",", ":"))


@tool(args_schema=HeroLaneLookup)
def get_hero_lane_stats(hero: str, league: str | None, start: str | None, end: str | None) -> str:
    """查询一位英雄在已收录职业比赛的分路出场次数和比例。

    hero 填英雄全名或 ID。league 填带年份的腾讯赛事名称或赛事 ID。
    start 和 end 填 YYYY-MM-DD，按系列赛开赛日筛选，包含首尾。
    省略的筛选填 null。用户只指定赛年时，用对应年份的起止日期。
    """
    result = lane_stats(HeroLaneLookup(hero=hero, league=league, start=start, end=end))
    return json.dumps(result, ensure_ascii=False)


# 模型参数不包含运行时注入的局面和调用编号，执行前须用严格的业务模型核对。
CANDIDATES = ToolSpec(list_legal_heroes, Lookup, CITATION_GUIDANCE, Citation)
TOOLS = {
    **{key: ToolSpec(fn, args, SELECT_PROMPT, Selection) for key, (fn, args) in REVIEW_TOOLS.items()},
    "candidates": CANDIDATES,
    "lanes": ToolSpec(get_hero_lane_stats, HeroLaneLookup, LANE_REPLY),
    "relations": ToolSpec(get_bp_relations, RelationLookup, RELATION_REPLY),
}
