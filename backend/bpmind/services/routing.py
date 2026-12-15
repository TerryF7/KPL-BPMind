"""按最后一个问题和本手局面限定工具权限，不读取模型或历史数据库。"""

import re
from dataclasses import dataclass
from typing import Literal, get_args

from ..schemas import Context, Lane, ReviewScope

CandidatePolicy = Literal["required", "auto", "none"]


TOOL_REQUEST = "请调用候选工具核对，"


def detailed_advice(question: str) -> bool:
    return bool(re.search(r"详细|深入|展开", question) and re.search(r"推荐|建议|怎么[选禁拿]", question))


def tactical_advice(question: str) -> bool:
    if re.search(r"什么是|什么意思|是什么意思|历史上|复盘|举例|定义", question):
        return False
    return bool(re.search(
        r"以抢代(?:禁|ban)|留抢|抢谁|该抢|先抢谁|拆(?:谁|对方|对面|哪|搭档)|保护性禁用|封锁谁|"
        r"(?:该|怎么|如何|这轮|本轮|建议)\s*(?:禁|ban|pick)|(?:禁|ban|pick)\s*(?:谁|哪个)",
        question, re.I,
    ))


def round_advice(question: str) -> bool:
    """只识别独立的快捷问题，保留用户追加的战术条件和追问。"""
    return bool(re.fullmatch(r"(?:这(?:一)?|本)轮的?(?:BP)?推荐[。?？]?", re.sub(r"\s+", "", question), re.I))


@dataclass(frozen=True)
class TurnPolicy:
    candidates: CandidatePolicy
    requested_lanes: tuple[str, ...]
    history: Literal["lanes", "relations", "analytics", "none"]
    league: str | None = None
    relative: Literal["previous", "latest"] | None = None
    anchor: str | None = None
    repeat: ReviewScope | None = None
    report_draws: Literal[0, 500] | None = None

    @property
    def required(self):
        return self.candidates == "required" or self.history == "analytics"

    @property
    def queries(self) -> tuple[str, ...]:
        """按展示顺序列出本手授权的查询，空集合直接回答。"""
        if self.history == "analytics":
            if self.repeat:
                return ("pairs" if self.repeat.topic == "relations" else self.repeat.topic,)
            return ("event", "hero", "pairs", "team", "player")
        allowed = () if self.candidates == "none" else ("candidates",)
        return allowed if self.history == "none" else (*allowed, self.history)


_LIST_WORD = re.compile(
    r"本手|这(?:一)?手|当前|现在|轮到|蓝方|红方|[AB]队|第\d+[手局]|请|列出|罗列|所有|全部|"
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
        # 英雄职业与比赛分路分别处理。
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
    if (re.search(r"哪些|谁|列出|罗列|清单|名单", text) and re.search(r"可|能|合法|候选|列出|罗列", text)
            and not _LIST_WORD.sub("", text)):
        return "required"
    return "auto"


_EVENT = re.compile(
    r"20\d{6,7}|(?:20\d{2}年?(?:KPL|王者荣耀)?)?(?:年度总决赛|年总|春季赛(?:季前赛)?|夏季赛|"
    r"秋季赛|挑战者杯|世界冠军杯(?:正赛|选拔赛)?|冬季冠军杯|总决赛|世冠|冬冠)", re.I)
_REVIEW = re.compile(r"赛事分析|最近一届|最新一届|复盘|战绩|参赛|战队|选手|英雄池|一抢率|可一抢|禁选率|出场率|选用率|禁用率|"
                     r"BP\s*率|胜率|胜场|赢了|几局|多少局|几场|多少场|交手|对阵|热度|使用率|换人|常用英雄", re.I)
_CURRENT = re.compile(r"本手|这手|当前|这轮|现在|本局|推荐|建议|我[方们]?(?:拿|选|禁)")
_PREVIOUS = re.compile(r"(?:上|前)一?届")
_LATEST = re.compile(r"最新|最近一届")
_INTERVAL = re.compile(r"重抽|重采样|自助法|bootstrap|分位数?|稳定性|稳健性|不确定性|稳不稳|稳定吗|"
                       r"(?<!时间)(?<!日期)区间", re.I)
_DETAILED = re.compile(r"条件选择|条件频率|选择倾向|选取倾向|赛段|季后赛|常规赛|淘汰赛|小组赛|分阶段|各阶段|"
                       r"校正|调整后|对手强度|BT(?:值|分|实力|评分)?|对数胜算|有机会时选用|"
                       r"轮次|第[一二三四五六七八九十\d]+轮|怎么应对|常拿|"
                       r"(?:选|拿|锁|亮出|一抢)[^，,。；?？]{1,16}(?:后|时)", re.I)


def report_draws(question: str) -> Literal[0, 500] | None:
    """只有用户请求稳定性或区间时才触发重抽，模型不能指定计算预算。"""
    text = re.sub(r"\s", "", question)
    skip = re.search(r"(?:不要|不需要|无需|不用|跳过)(?:计算|做)?(?:重抽|重采样|区间|置信区间)", text)
    if _INTERVAL.search(text) and not skip:
        return 500
    return 0 if _DETAILED.search(text) else None


def draft_question(question: str) -> str | None:
    """混合提问只保留本手意图，整届工具结果不进入推荐上下文。"""
    for clause in reversed(re.split(r"[，,。；;！？!?]", question)):
        if _CURRENT.search(clause):
            return clause.strip()
    return None


def review_league(question: str, previous: str | None):
    text = re.sub(r"\s", "", question)
    matches = _EVENT.findall(text)
    if len(matches) > 1:
        return "multiple"
    if matches:
        name = matches[0].replace("世冠", "世界冠军杯").replace("冬冠", "冬季冠军杯")
        if name.endswith("总决赛") and "年度" not in name:
            name = name.removesuffix("总决赛").removesuffix("年") + "年度总决赛"
        year = re.search(r"20\d{2}", text)
        if year and not name.startswith("20"):
            name = year[0] + name
        return name
    year = re.search(r"20\d{2}", text)
    if year:
        return year[0]
    return None if _LATEST.search(text) else previous


def _only_period(question: str) -> bool:
    """仅切换届次时沿用查询对象和筛选项，提到新对象时由本轮重新解析。"""
    text = re.sub(r"\s", "", question)
    if not (_PREVIOUS.search(text) or _LATEST.search(text) or _EVENT.search(text) or re.search(r"20\d\d", text)):
        return False
    text = _EVENT.sub("", text)
    return not re.sub(r"20\d\d年?|(?:上|前)一?届|最新一?届?|最近一届|那|换成|换到|再看|如果是|的|看|呢|[，,？?。]", "", text)


def plan_turn(position: Context, question: str, previous: ReviewScope | None = None) -> TurnPolicy:
    text = question_focus(question.removeprefix(TOOL_REQUEST))
    lanes = tuple(lane for lane in get_args(Lane) if lane in text)
    candidates = _candidate_policy(position, text, lanes)
    if candidates == "required":
        return TurnPolicy(candidates, lanes, "none")

    reference = position.bp_reference
    compact = re.sub(r"\s", "", question)
    event = _EVENT.search(compact)
    relative = "previous" if _PREVIOUS.search(compact) else "latest" if _LATEST.search(compact) else None
    same_subject = re.fullmatch(r"(?:那|再看|看看|给出|查看)?(?:置信区间|区间|重抽区间|稳定性|校正表现|赛段表现)"
                                r"(?:呢|如何|怎样)?[?？。]?", compact)
    follows = previous and (relative or same_subject or re.search(r"呢|那|再看|同届|这届|他们|他还|她还|换成|还有|其中|这场|刚才", question))
    draws = report_draws(question)
    detailed = draws is not None and re.search(r"校正|条件选择|赛段|重抽|分位|区间|BT", compact, re.I)
    lane_only = re.search(r"分路|哪条路|打过什么位置", question) and not _REVIEW.search(question) and draws is None
    if ((not reference or reference.live) and not lane_only
            and (event or ((_REVIEW.search(question) or follows or relative == "previous" or detailed)
                           and not _CURRENT.search(question) and not tactical_advice(question))
                 or re.search(r"复盘|赛事分析|历史战绩|最近一届|最新一届", question))):
        anchor = previous.leagueId if follows else None
        if draws is None and re.search(r"分路|哪条路|打过什么位置", question):
            draws = 0
        return TurnPolicy("none", (), "analytics", review_league(question, anchor), relative,
                          anchor if relative == "previous" else None, previous if same_subject or _only_period(question) else None,
                          draws)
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
