"""网页、CLI 和离线评估共用的 BP 局面及问答协议。"""

from datetime import date, datetime, timedelta
from typing import Annotated, Literal, Self
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, StringConstraints, model_validator
from pydantic.alias_generators import to_camel

from kpl_core.competitions import MAX_DAYS, REFERENCE_LEAGUES
from kpl_core.lanes import LaneSample
from kpl_core.rules import TURNS, blocked_by_pick

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
HeroId = Annotated[str, StringConstraints(pattern=r"^[1-9][0-9]{0,9}$")]
MatchId = Annotated[str, StringConstraints(pattern=r"^[0-9]{1,32}$")]
ISODate = Annotated[str, StringConstraints(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")]
REFERENCE_WINDOW = timedelta(days=MAX_DAYS)
Side = Literal["blue", "red"]
Kind = Literal["ban", "pick"]
BestOf = Literal[1, 3, 5, 7, 9]


def is_blind_decider(best_of: BestOf, game: int, global_bp: bool) -> bool:
    return game == best_of and (best_of == 9 or (best_of == 7 and global_bp))


class WireModel(BaseModel):
    model_config = ConfigDict(extra="forbid", alias_generator=to_camel, strict=True)


class Action(WireModel):
    side: Side
    kind: Kind
    hero_id: HeroId
    hero: Name
    roles: list[Name] | None = Field(default=None, max_length=12)
    lanes: list[Name] | None = Field(default=None, max_length=12)


class Hero(WireModel):
    id: HeroId
    name: Name
    roles: list[Name] = Field(max_length=12)
    lanes: list[Name] = Field(default_factory=list, max_length=12)


class BPReference(WireModel):
    """按上海日期取 [start, before) 内的参考系列赛，决策当日不纳入。"""

    decision_date: ISODate
    league_id: Literal[*REFERENCE_LEAGUES] | None = None
    start: ISODate | None = None
    before: ISODate | None = None
    match_ids: list[MatchId] | None = Field(default=None, min_length=1, max_length=256)

    @property
    def since(self) -> date:
        if self.start is not None:
            return date.fromisoformat(self.start)
        return date.fromisoformat(self.decision_date) - REFERENCE_WINDOW

    @property
    def cutoff(self) -> date:
        return date.fromisoformat(self.before or self.decision_date)

    @property
    def uses_season(self) -> bool:
        """仅提供决策日时使用自然年统计，历史决策日也可以冻结全年样本。"""
        return self.league_id is None and self.match_ids is None and self.start is None and self.before is None

    @property
    def preference_start(self) -> date:
        # 近期搭配查询仍用 since，不随全年偏好的起点变化。
        return self.cutoff.replace(month=1, day=1) if self.uses_season else self.since

    @property
    def live(self) -> bool:
        # 全库分路工具无法限定到参考系列赛，回放时不能开放。
        return self.uses_season and self.cutoff == datetime.now(ZoneInfo("Asia/Shanghai")).date()

    @model_validator(mode="after")
    def check_scope(self) -> Self:
        decision = date.fromisoformat(self.decision_date)
        if decision > datetime.now(ZoneInfo("Asia/Shanghai")).date():
            raise ValueError("决策日期不能晚于上海今日。")
        if (decision < date.min + REFERENCE_WINDOW
                or not decision - REFERENCE_WINDOW <= self.since < self.cutoff <= decision):
            raise ValueError(f"参考范围须在决策日前 {MAX_DAYS} 天内，起始日须早于截止日。")
        if self.match_ids is not None and self.league_id is None:
            raise ValueError("指定参考系列赛时须同时指定赛事。")
        return self


class Context(WireModel):
    game: int = Field(ge=1, le=9)
    turn: int = Field(ge=1, le=len(TURNS))
    side: Side
    team: Literal["A", "B"]
    kind: Kind
    phase: Name
    history: list[Action] = Field(max_length=len(TURNS) - 1)
    legal_heroes: list[Hero] = Field(max_length=256)
    best_of: BestOf
    global_bp: bool = Field(alias="globalBP")
    game_version: Name
    bp_reference: BPReference | None = None
    blue_team_id: HeroId | None = None
    red_team_id: HeroId | None = None
    # 本手合法池中，双方都未在前局消耗的英雄。未提供时不能假定对方也能选。
    shared_pick_ids: list[HeroId] | None = Field(default=None, max_length=256)
    # 只由服务端生成，不接受客户端传入的样本数。
    _lane_sample: LaneSample | None = PrivateAttr(default=None)

    @property
    def lane_sample(self) -> LaneSample | None:
        return self._lane_sample

    @property
    def lane_source(self) -> str:
        sample = self._lane_sample
        if sample is None:
            return ""
        if not sample["games"]:
            return "暂无可核对的职业普通局分路样本。"
        return f"分路取自{sample['name']} {sample['games']} 局普通局的战报。"

    @model_validator(mode="after")
    def check_position(self) -> Self:
        if self.blue_team_id and self.blue_team_id == self.red_team_id:
            raise ValueError("双方不能选择同一战队。")
        if self.turn != len(self.history) + 1:
            raise ValueError("手数与已确认局面不符。")
        _check_public_pool(self)
        if self.shared_pick_ids is not None:
            shared = set(self.shared_pick_ids)
            if len(shared) != len(self.shared_pick_ids) or not shared <= {h.id for h in self.legal_heroes}:
                raise ValueError("双方可选英雄必须是本手合法池中不重复的英雄。")
        return self


class FinishedPosition(WireModel):
    game: int = Field(ge=1, le=9)
    turn: Literal[21]
    best_of: BestOf
    global_bp: bool = Field(alias="globalBP")
    game_version: Name
    history: list[Action] = Field(min_length=len(TURNS), max_length=len(TURNS))
    legal_heroes: list[Hero] = Field(max_length=0)

    @model_validator(mode="after")
    def check_position(self) -> Self:
        _check_public_pool(self)
        return self


def _check_public_pool(position: Context | FinishedPosition) -> None:
    if position.game > position.best_of or is_blind_decider(position.best_of, position.game, position.global_bp):
        raise ValueError("仅支持普通局已公开的禁选。")
    # 历史动作和当前待操作手都必须遵守模拟器采用的普通局手序。
    prefix = [*position.history, position] if isinstance(position, Context) else position.history
    for number, action in enumerate(prefix, 1):
        if (1 if action.side == "blue" else 2, action.kind) != TURNS[number - 1]:
            raise ValueError(f"第 {number} 手阵营或操作类型不符。")
    occupied = set()
    for action in position.history:
        if action.hero_id in occupied:
            raise ValueError("本局英雄已被禁选。")
        occupied.update(blocked_by_pick(action.hero_id) if action.kind == "pick" else {action.hero_id})
    if any(hero.id in occupied for hero in position.legal_heroes):
        raise ValueError("已禁选英雄与合法池不一致。")
    if len({hero.id for hero in position.legal_heroes}) != len(position.legal_heroes):
        raise ValueError("候选英雄 ID 不可重复。")


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ReviewBase(StrictModel):
    """只传递可重新查证的标识，不传递上一次的数字或工具权限。"""

    leagueId: MatchId


class EventReview(ReviewBase):
    topic: Literal["event"]


class HeroReview(ReviewBase):
    topic: Literal["hero"]
    hero: HeroId | None = None
    turn: int | None = Field(default=None, ge=1, le=17)


class PairReview(ReviewBase):
    topic: Literal["relations"]
    trigger: HeroId
    candidate: HeroId | None = None
    context: Literal["own", "enemy"]
    turn: int | None = Field(default=None, ge=1, le=17)


# 复盘允许沿用战队历史中的单场标识，原始比赛 ID 仍须为数字。
ReviewTeamId = Annotated[str, StringConstraints(pattern=r"^(?:series-(?:api|report)-)?[0-9]{1,32}$")]


class TeamReview(ReviewBase):
    topic: Literal["team"]
    team: ReviewTeamId


class PlayerReview(ReviewBase):
    topic: Literal["player"]
    team: ReviewTeamId
    player: Name
    hero: HeroId | None = None


ReviewScope = Annotated[EventReview | HeroReview | PairReview | TeamReview | PlayerReview, Field(discriminator="topic")]


Lane = Literal["对抗路", "中路", "打野", "发育路", "游走"]
Metric = Literal["普通局胜率", "普通局 BP 率", "蓝方可一抢时选用", "选用 / 禁用", "巅峰对决胜率"]


class ComparisonMemory(StrictModel):
    leagueId: MatchId
    ids: list[HeroId] = Field(min_length=1, max_length=3)
    pool: bool
    previous: bool
    metrics: list[Metric] = Field(max_length=5)
    lane: Lane | None = None

    @model_validator(mode="after")
    def check_subjects(self) -> Self:
        if len(set(self.ids)) != len(self.ids) or self.pool == bool(self.metrics) or (not self.pool and self.lane):
            raise ValueError("对比条件不一致。")
        return self


class MessagePosition(WireModel):
    """历史提问时的普通局位置。连选取提问时的起始手。"""

    game: int = Field(ge=1, le=9)
    turn: int = Field(ge=1, le=len(TURNS))


class Message(WireModel):
    role: Literal["user", "assistant"]
    content: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
    review: ReviewScope | None = None
    comparison: ComparisonMemory | None = None
    position: MessagePosition | None = None

    @property
    def prompt_content(self) -> str:
        if self.position is None:
            return self.content
        return f"第 {self.position.game} 局 · 第 {self.position.turn} 手：{self.content}"

    @model_validator(mode="after")
    def check_metadata(self) -> Self:
        if self.comparison and (self.role != "assistant" or self.review):
            raise ValueError("对比范围仅由独立的助手消息传递。")
        if self.role != "assistant" and self.review is not None:
            raise ValueError("只有助手的历史复盘消息可以携带查询范围。")
        if self.role != "user" and self.position is not None:
            raise ValueError("只有历史提问可以携带局面位置。")
        return self


class ChatRequest(WireModel):
    context: Context
    messages: list[Message] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def ends_with_question(self) -> Self:
        if self.messages[-1].role != "user":
            raise ValueError("对话应以用户问题结束。")
        if self.messages[-1].position is not None:
            raise ValueError("本次提问的局面以 context 为准。")
        return self


class RosterHero(WireModel):
    id: HeroId
    name: Name


class ReviewInputs(WireModel):
    """独立于聊天消息。当前双方各自的消耗按本局蓝红方传入。"""

    context: Context
    roster: list[RosterHero] = Field(min_length=1, max_length=256)
    blue_spent: list[HeroId] = Field(max_length=40)
    red_spent: list[HeroId] = Field(max_length=40)


class PairReviewRequest(ReviewInputs):
    mode: Literal["pairReview"]

    @model_validator(mode="after")
    def double_pick_start(self) -> Self:
        turn = self.context.turn
        if self.context.kind != "pick" or TURNS[turn:turn + 1] != TURNS[turn - 1:turn]:
            raise ValueError("评审只在双选第一手开放。")
        return self


PairRole = Literal["lineup", "opponent"]
ReviewStrategy = Literal["single", "dual", "adaptive"]


class DraftReviewRequest(ReviewInputs):
    mode: Literal["draftReview"]
    strategy: ReviewStrategy


class ReviewRoute(WireModel):
    turn: int = Field(ge=1, le=len(TURNS))
    strategy: ReviewStrategy
    execution: Literal["local", "single", "dual"]
    reason: str


class PairFact(WireModel):
    # 模型只接收同一事实的紧凑表示。界面和回放仍保留完整原文。
    _brief: str = PrivateAttr(default="")
    id: str
    role: PairRole
    text: str


class PairOption(WireModel):
    _ban: bool = PrivateAttr(default=False)
    _team_games: dict[str, int] = PrivateAttr(default_factory=dict)
    _contest_lanes: frozenset[str] | None = PrivateAttr(default=None)
    _matchup: tuple[Lane, str] | None = PrivateAttr(default=None)
    _last_fits: int | None = PrivateAttr(default=None)
    _last_legal: int | None = PrivateAttr(default=None)
    _last_missing: int | None = PrivateAttr(default=None)
    _filled: frozenset[str] = PrivateAttr(default_factory=frozenset)
    _enemy_gaps: frozenset[str] | None = PrivateAttr(default=None)
    id: str
    hero_ids: list[HeroId] = Field(min_length=1, max_length=2)
    lanes: list[Lane] = Field(min_length=1, max_length=2)
    title: str
    facts: list[PairFact]

    def facts_for(self, role: PairRole) -> list[PairFact]:
        return [fact for fact in self.facts if fact.role == role]

    def required_refs(self, role: PairRole) -> list[str]:
        """短语菜单和自由输出使用相同的必引项，顺序与题面一致。"""
        if role == "lineup":
            return [self.id + "_fit"]
        refs = [self.id + "_contest"]
        last = self.id + "_last"
        if any(fact.id == last for fact in self.facts_for(role)):
            refs.append(last)
        return refs

    @model_validator(mode="after")
    def assignment(self) -> Self:
        if (len(self.hero_ids) != len(self.lanes) or len(set(self.hero_ids)) != len(self.hero_ids)
                or len(set(self.lanes)) != len(self.lanes)):
            raise ValueError("每名候选英雄应对应一个独立分路。")
        return self


class PairOpinion(WireModel):
    comparison: str | None = None
    background_ref: str | None = None
    role: PairRole
    option_id: str
    refs: list[str]
    judgment: str
    risk: str
    response: str


class PairReviewResult(WireModel):
    _turn: int = PrivateAttr(default=0)
    _comparison: str = PrivateAttr(default="")
    _position: str = PrivateAttr(default="")
    _enemies: tuple[str, ...] = PrivateAttr(default=())
    status: Literal["agree", "disagree", "partial", "local", "empty"]
    source: str
    options: list[PairOption] = Field(max_length=3)
    reviews: list[PairOpinion] = Field(max_length=2)


class EvidenceHero(StrictModel):
    id: str
    name: str
    lanes: list[str]


class CandidateEvidence(StrictModel):
    callId: str
    lane: Lane | None
    heroes: list[EvidenceHero]
    unknownLaneCount: int


class AnalyticsFact(StrictModel):
    label: str
    value: str
    numerator: int | None = None
    denominator: int | None = None


class AnalyticsEvidence(StrictModel):
    callId: str
    leagueId: str
    league: str
    sourceVersion: str
    facts: list[AnalyticsFact]
    notes: list[str]
    scope: ReviewScope | None = None

    @model_validator(mode="after")
    def check_league(self) -> Self:
        if self.scope and self.scope.leagueId != self.leagueId:
            raise ValueError("复盘范围与证据赛事不一致。")
        return self


class ChatAnswer(StrictModel):
    reply: str
    comparison: ComparisonMemory | None = None
    evidence: CandidateEvidence | None = None
    analyticsEvidence: AnalyticsEvidence | None = None
    pairReview: PairReviewResult | None = None
    reviewRoute: ReviewRoute | None = None
