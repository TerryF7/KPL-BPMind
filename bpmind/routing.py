"""按最后一个问题和本手局面限定工具权限，不读取模型或历史数据库。"""

import re
from dataclasses import dataclass
from typing import Literal, get_args

from .contracts import Context, Lane

CandidatePolicy = Literal["required", "auto", "none"]


@dataclass(frozen=True)
class TurnPolicy:
    candidates: CandidatePolicy
    requested_lanes: tuple[str, ...]
    history: Literal["lanes", "relations", "none"]

    @property
    def queries(self) -> tuple[str, ...]:
        """按展示顺序列出本手授权的查询，空集合直接回答。"""
        allowed = () if self.candidates == "none" else ("candidates",)
        return allowed if self.history == "none" else (*allowed, self.history)


_LIST_WORD = re.compile(
    r"本手|这(?:一)?手|当前|现在|轮到|蓝方|红方|[AB]队|第\d+[手局]|请|列出|所有|全部|"
    r"还有|目前|有|可(?:以)?|能|用|操作|挑选|选择|选人|禁用|选|禁|合法|候选|"
    r"哪些|谁|英雄|名单|清单|的|还|对抗路|中路|打野|发育路|游走|[\s，,？?。]"
)


def question_focus(question: str) -> str:
    # 教练可能先描述对手，再单独提问本手。
    clause = re.split(r"[，,。；;！!]", question.rstrip("。；;！! "))[-1].strip()
    return clause if re.search(r"本手|这(?:一)?手|当前", clause) else question


def _candidate_policy(context: Context, text: str, lanes: tuple[str, ...]) -> CandidatePolicy:
    """常见的本手清单句式强制查表，开放式问答由模型理解。"""
    if re.search(r"(?:上|下)(?:一)?(?:手|局|轮)|历史|比分|对(?:方|面|手)|胜率|推荐|建议", text):
        return "none"
    if re.search(r"坦克|战士|刺客|法师|射手|辅助", text):
        # 职业有别于图鉴分路。
        return "none"
    for number, unit in re.findall(r"第\s*(\d+)\s*(局|手)", text):
        if int(number) != (context.game if unit == "局" else context.turn):
            return "none"
    other_side = "红方" if context.side == "blue" else "蓝方"
    other_team = "B" if context.team == "A" else "A"
    if other_side in text or re.search(rf"{other_team}\s*队", text, re.I):
        return "none"
    wrong_action = r"禁用|(?:可(?:以)?|能)禁|禁谁|\bban\b" if context.kind == "pick" else r"选人|(?:可(?:以)?|能)选|选谁|\bpick\b"
    if re.search(wrong_action, text, re.I) or len(lanes) > 1:
        return "none"
    if (re.search(r"哪些|谁|列出|清单|名单", text) and re.search(r"可|能|合法|候选|列出", text)
            and not _LIST_WORD.sub("", text)):
        return "required"
    return "auto"


def plan_turn(position: Context, question: str) -> TurnPolicy:
    text = question_focus(question)
    lanes = tuple(lane for lane in get_args(Lane) if lane in text)
    candidates = _candidate_policy(position, text, lanes)
    if candidates == "required":
        return TurnPolicy(candidates, lanes, "none")

    reference = position.bp_reference
    if reference and re.search(r"搭档|搭配|配合|组合|联动|克制|反制|针对|应对|保护|拆解|双选|同队|关系|反选|拆阵", question):
        return TurnPolicy(candidates, lanes, "relations")
    # 受限回放不能经由全库分路工具读取参考范围外的信息。
    if reference and not reference.live:
        return TurnPolicy(candidates, lanes, "none")
    history = re.search(r"历史|历年|赛季|赛事|职业|KPL|总决赛|杯赛|冠军杯|挑战者杯|20[0-9]{2}", question, re.I)
    asks_lanes = re.search(r"分路|哪(?:条)?路|(?:对抗|发育|中)路|打野|游走|位置|上场|出场|登场", question)
    if (history and asks_lanes) or (reference is None and candidates == "auto"):
        return TurnPolicy(candidates, lanes, "lanes")
    return TurnPolicy(candidates, lanes, "none")


def local_query(question: str) -> Literal["lineups", "fit"] | None:
    """只匹配独立的分路核对问题，带战术条件的追问留给模型。"""
    text = re.sub(r"\s+", "", question).rstrip("。？?")
    if re.fullmatch(r"双方(?:各自|分别)?(?:还)?缺(?:哪些|什么)(?:分路|位置)|双方分路", text):
        return "lineups"
    if re.fullmatch(r"本手(?:谁|哪些英雄)(?:可以|能)补位|本手补位", text):
        return "fit"
    return None
