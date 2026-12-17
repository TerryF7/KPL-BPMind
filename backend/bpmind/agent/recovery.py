"""给模型最小的纠错提示。原始异常、查询结果及授权判断留在服务端。"""

import json
import re
from dataclasses import dataclass

from langchain_core.messages import ToolMessage
from pydantic import ValidationError

from ..history.tournament import EntityNotFound
from ..tools.hero_lane_stats import HeroLaneLookup
from .bindings import TOOLS, ToolSpec

ENTITIES = {"hero", "team", "player", "trigger", "candidate"}


class NoMatchAfterRepair(Exception):
    """第二次查询仍无记录，由本地直接提示用户核对。"""


def _in_question(value, question: str) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    name = value.strip()
    if name.isdecimal():
        return bool(re.search(rf"(?<!\d){name}(?!\d)", question))
    return name.casefold() in question.casefold()


@dataclass(frozen=True)
class Repair:
    reason: str
    fields: frozenset[str]
    hint: str
    swap_dates: bool = False

    def feedback(self, call) -> ToolMessage:
        content = json.dumps({"error": self.reason, "fields": sorted(self.fields), "hint": self.hint},
                             ensure_ascii=False)
        return ToolMessage(content, name=call["name"], tool_call_id=call["id"], status="error", artifact=self)

    def accepts(self, original: dict, updated: dict, question: str) -> bool:
        """只允许改错项，严禁通过置空筛选条件扩大范围。"""
        changed = {k for k in original.keys() | updated.keys()
                   if k not in original or k not in updated or original[k] != updated[k]
                   or type(original[k]) is not type(updated[k])}
        if not changed or not changed <= self.fields:
            return False
        if self.swap_dates:
            return (updated.get("start"), updated.get("end")) == (original["end"], original["start"])
        for key in changed:
            value = updated.get(key)
            if value is None:
                if key in original and key != "lane":
                    return False
            elif (key in {"start", "end"} and isinstance(value, str)
                  and re.fullmatch(r"20\d{2}-(01-01|12-31)", value) and value[:4] + "年全年" in question):
                continue  # 明确全年时允许展开边界，执行前仍需再次核对起止日期。
            elif key in ENTITIES or key in {"league", "start", "end"}:
                if not _in_question(value, question):
                    return False
        return True


def invalid_arguments(spec: ToolSpec, args: dict, error: ValidationError) -> Repair | None:
    # 未声明的字段可能在试图改变授权，如注入回放截止日。不要把它当作拼写错误。
    if args.keys() - spec.arguments.model_fields.keys():
        return None
    fields = set()
    for issue in error.errors(include_input=False, include_context=False, include_url=False):
        if issue["loc"]:
            fields.add(issue["loc"][0])
        elif spec.arguments is HeroLaneLookup:
            return Repair("invalid_arguments", frozenset({"start", "end"}),
                          "起止日期颠倒，只能交换原来的两个日期。", swap_dates=True)
        else:
            return None
    hint = "按工具定义填写所有必需字段。名称或 ID 须取自本轮原问题。"
    if "turn" in fields:
        limit = 20 if spec is TOOLS["relations"] else 17
        hint += f"turn 必须是 1 至 {limit} 的整数。"
    if "lane" in fields:
        hint += "lane 使用用户指定的比赛分路，全部候选填 null。"
    if fields & {"start", "end"}:
        hint += "日期使用原问题中的有效 YYYY-MM-DD。"
    return Repair("invalid_arguments", frozenset(fields), hint)


def no_records(spec: ToolSpec, result: ToolMessage) -> bool:
    if spec is TOOLS["relations"]:
        # 关系样本不足也会返回空列表，不能据此更换英雄。
        return json.loads(result.content).get("matchedHero") is False
    if spec is TOOLS["lanes"]:
        return json.loads(result.content).get("rows") == []
    return isinstance(result.artifact, EntityNotFound)


def missing_entity(spec: ToolSpec, args: dict, result: ToolMessage, question: str) -> Repair | None:
    if not no_records(spec, result):
        return None
    if isinstance(result.artifact, EntityNotFound):
        keys = [k for k in ENTITIES if args.get(k) == result.artifact.name]
        if len(keys) != 1:
            return None
        field = keys[0]
    else:
        field = "hero"
    # 用户原样指定的对象确实没有记录时，不能换人或扩大范围来制造结果。
    if _in_question(args[field], question):
        return None
    return Repair("no_match", frozenset({field}), f"未匹配到记录，仅将 {field} 改为原问题中明确出现的全名或 ID。")
