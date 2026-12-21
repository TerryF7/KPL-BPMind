"""验证角色、候选和证据，再按已确认的执行者还原战术判断。"""

import re
from collections.abc import Iterable
from typing import Annotated

from pydantic import Field, StringConstraints

from ..draft.lanes import LANES
from ..model.round import TREND_CLAIM
from ..schemas import Lane, PairOpinion, PairOption, PairReviewResult, PairRole, WireModel

_Text = Annotated[str, StringConstraints(strip_whitespace=True, max_length=90)]


class _Choice(WireModel):
    option_id: str | None
    focus: Lane | None
    refs: list[str] = Field(max_length=3)


class _Lineup(_Choice):
    setup: _Text
    follow: _Text
    risk: _Text
    response: _Text


class _Opponent(_Choice):
    enemy: str | None
    threat: _Text
    counter: _Text
    risk: _Text
    response: _Text


class _Combined(WireModel):
    """一个模型在同一次请求内交付相同的两项任务。"""

    lineup: _Lineup
    opponent: _Opponent


# 类名也出现在合并请求的 JSON Schema 中。调用方只需知道角色或合并模式。
RESPONSE_MODELS = {"lineup": _Lineup, "opponent": _Opponent, "combined": _Combined}


class RejectedOpinion(ValueError):
    """只传递可安全记录的固定错误码。"""


_NUMBER = re.compile(r"[\d%％]|[一二三四五六七八九十百千万两]+(?:[成局场次胜负]|分之)|胜率")
_CERTAINTY = re.compile(r"必胜|必然|稳赢|完克|必克|一定克制")

# 比较由程序按同一批候选计算。模型不能在任一战术字段里重写统计或混用队伍口径。
_FACT_CLAIM = re.compile(
    r"持平|争抢点|争抢量|争抢数|(?:争抢|争点|末选池|合法池|补位空间).{0,10}(?:更多|更少|相同|相等|较[多少宽窄]|最[多少宽窄])"
    r"|(?:多|少)争|(?:更多|更少|没有|无)(?:争抢|争点)|记录|使用过|用过|出场|样本|共现|胜场|同队|交手|历史|数据|齐五路"
    r"|(?:本队|己方|对方|对手|队内).{0,8}(?:常用|惯用|熟练|熟悉|搭配过|配合过|擅长)"
)
_MORE_PICKS = re.compile(r"(?:补选|再选|补齐|补入|再补|后续补位|后续选人|(?:我方|己方|边路|中路|打野|游走|发育路|对抗路)可后选)")

_AVOIDED = re.compile(r"避开(对抗路|打野|中路|发育路|游走)争抢")
_CONTEST_LANE = re.compile(r"(对抗路|打野|中路|发育路|游走)(?:位)?(?:存在|可|有|是|为)?争抢")
_EMPTY_LANE = re.compile(r"(我方|己方|本队|对方|敌方|对手)(对抗路|打野|中路|发育路|游走)(?:仍空|空缺|尚缺|缺位|未补)")


def _claim_error(value: str, option: PairOption, role: PairRole, locked: bool) -> str | None:
    if _FACT_CLAIM.search(value) or TREND_CLAIM.search(value):
        return "stat_restatement"
    if locked and _MORE_PICKS.search(value):
        return "pick_stage"
    for side, lane in _EMPTY_LANE.findall(value):
        if side in ("对方", "敌方", "对手"):
            if role != "opponent" or option._enemy_gaps is None or lane not in option._enemy_gaps:
                return "lane_conflict"
        elif locked or lane in option._filled:
            return "lane_conflict"
    # 只核验明确的位置断言。未知不能当成零，阵容角色也不能借用对手角色的证据。
    if "争抢" in value:
        lanes = option._contest_lanes
        if role != "opponent":
            return "contest_scope"
        if lanes is None:
            if "争抢" in re.sub(r"争抢(?:信息|情况|与后手适配)?未知", "", value):
                return "contest_unknown"
        else:
            if "争抢未知" in value:
                return "contest_conflict"
            # “避开发育路争抢”只有在该组确实未争抢发育路时才成立。
            if any(lane in lanes for lane in _AVOIDED.findall(value)):
                return "contest_conflict"
            claim = _AVOIDED.sub("", value)
            if not lanes and "争抢" in claim.replace("无需争抢", ""):
                return "contest_conflict"
            if any(lane not in lanes for lane in _CONTEST_LANE.findall(claim)):
                return "contest_conflict"
    if re.search(r"红方末选(?:仍|还)?有(?:适配|可补位)", value):
        if role != "opponent" or not option._last_fits:
            return "last_pick_conflict"
    return None


def _action(lane: Lane, text: str) -> str:
    action = re.sub(r"^(?:我方|己方|本队)\s*", "", text)
    if action.startswith(("敌方", "对方", "对手")) or (action.startswith(LANES) and not action.startswith(lane)):
        raise RejectedOpinion("actor_conflict")
    action = action.removeprefix(lane).strip(" ，。")
    if not action:
        raise RejectedOpinion("invalid_format")
    # 模型也可能省略主语。补全后再核对一次，避免放过“仍空”等片段。
    if _EMPTY_LANE.match("我方" + lane + action):
        raise RejectedOpinion("lane_conflict")
    return lane + action


def _team_action(text: str) -> str:
    action = re.sub(r"^(?:我方|己方|本队)\s*", "", text).strip(" ，。")
    if not action or action.startswith(("对方", "敌方", "对手")):
        raise RejectedOpinion("actor_conflict")
    return "我方" + action


def _referenced_option(prepared: PairReviewResult, role: PairRole, choice: _Choice) -> PairOption:
    option = next((o for o in prepared.options if o.id == choice.option_id), None)
    if option is None:
        raise RejectedOpinion("invalid_reference")
    allowed = {fact.id for fact in option.facts_for(role)}
    refs = set(choice.refs)
    if not refs or len(refs) != len(choice.refs) or not refs <= allowed:
        raise RejectedOpinion("invalid_reference")
    if not refs.issuperset(option.required_refs(role)):
        raise RejectedOpinion("missing_reference")
    if choice.focus not in option.lanes:
        raise RejectedOpinion("focus_conflict")
    return option


def _check_text(value: str, option: PairOption, role: PairRole, locked: bool, forbidden: set[str]) -> None:
    if not value:
        raise RejectedOpinion("invalid_format")
    if "\n" in value or "\r" in value:
        raise RejectedOpinion("multiline")
    # 单字英雄“影”与“影响”重叠。此处只筛明显越界，战术推断仍由教练判断。
    prose = value.replace("影响", " ")
    if any(name in prose for name in forbidden):
        raise RejectedOpinion("hero_mention")
    if _NUMBER.search(value):
        raise RejectedOpinion("numeric_claim")
    if _CERTAINTY.search(value):
        raise RejectedOpinion("certainty_claim")
    if len(option.hero_ids) == 1 and re.search(r"已选|抢下|留抢|已禁|禁用|放出|先选|后选|补选|再选|选人|末选", value):
        raise RejectedOpinion("pick_stage")
    if reason := _claim_error(value, option, role, locked):
        raise RejectedOpinion(reason)


def _lineup_judgment(option: PairOption, choice: _Lineup) -> str:
    if option._ban:
        effect = choice.setup.removeprefix("可").strip(" ，。")
        if not effect or effect.startswith(("我方", "己方", "对方", "敌方", "对手")):
            raise RejectedOpinion("actor_conflict")
        return f"禁掉该英雄可{effect}，{_team_action(choice.follow)}"
    lead = _action(choice.focus, choice.setup)
    if len(option.lanes) == 1:
        return f"{lead}，{_team_action(choice.follow)}"
    partner, = (lane for lane in option.lanes if lane != choice.focus)
    return f"{lead}，{_action(partner, choice.follow)}"


def _opponent_judgment(option: PairOption, choice: _Opponent, locked: bool) -> str:
    threat = re.sub(r"^(?:对方|敌方|对手)?(?:可能|或将|或会)?", "", choice.threat).strip(" ，。")
    if not threat or threat in LANES or threat.startswith(("我方", "己方", "本队")):
        raise RejectedOpinion("invalid_format")
    if reason := _claim_error("对方" + threat, option, "opponent", locked):
        raise RejectedOpinion(reason)
    if re.match(r"^(?:对抗路|中路|发育路|打野|游走)?(?:可能|易|容易|会)?(?:被|遭|受制于)", threat):
        raise RejectedOpinion("passive_threat")
    if option._ban:
        return f"若对方拿到该英雄，可能{threat}，{_team_action(choice.counter)}"
    return f"对方{choice.enemy or ''}可能{threat}，我方{_action(choice.focus, choice.counter)}"


def verify_opinion(prepared: PairReviewResult, role: PairRole, choice: _Lineup | _Opponent,
                   names: Iterable[str]) -> PairOpinion | None:
    """显式弃权返回 None。任一字段越界时拒收该角色意见，只暴露固定错误码。"""
    if choice.option_id is None and not choice.refs:
        return None
    option = _referenced_option(prepared, role, choice)
    if role == "lineup" and isinstance(choice, _Lineup):
        actions = (choice.setup, choice.follow)
    elif role == "opponent" and isinstance(choice, _Opponent):
        allowed_enemies = (None,) if option._ban or not prepared._enemies else prepared._enemies
        if choice.enemy not in allowed_enemies:
            raise RejectedOpinion("unconfirmed_enemy")
        actions = (choice.threat, choice.counter)
    else:
        raise RejectedOpinion("invalid_format")

    # 受限回放可能已经出现不在赛前图鉴里的英雄，也只允许以选定对象的形式引用。
    forbidden = set(names).union(prepared._enemies)
    locked = prepared._turn == 20 or any(f.id.endswith("_last") for f in option.facts)
    for value in (*actions, choice.risk, choice.response):
        _check_text(value, option, role, locked, forbidden)

    judgment = (_lineup_judgment(option, choice) if isinstance(choice, _Lineup)
                else _opponent_judgment(option, choice, locked))
    opinion = PairOpinion(role=role, optionId=option.id, refs=choice.refs, judgment=judgment,
                          risk=choice.risk, response=choice.response)
    if isinstance(choice, _Opponent):
        # 交手记录可供比较候选，但预判的两名英雄都吻合时才能作这次反制的依据。
        versus = option.id + "_versus"
        if versus in choice.refs and option._matchup != (choice.focus, choice.enemy):
            opinion.background_ref = versus
            opinion.refs = [ref for ref in choice.refs if ref != versus]
        if prepared._comparison:
            opinion.comparison = prepared._comparison
    return opinion
