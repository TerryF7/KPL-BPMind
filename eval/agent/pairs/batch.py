"""只冻结公开局面与核验后允许展示的意见。答卷文件独立于模型连接和赛事缓存。"""

import json
import random
from contextlib import closing
from datetime import datetime
from typing import Literal

from pydantic import Field, model_validator

from bpmind.agent import review_choices
from bpmind.draft.pair_review import prepare_review, review_route
from bpmind.schemas import PairOpinion, PairReviewResult, PairRole
from kpl_core import dataset
from kpl_core.competitions import EVALUATION_HOLDOUT
from kpl_core.rules import TURNS

from .. import records
from ..pair_review import BUDGETS, LEAGUE_START, audit, check_citations, draft_windows
from ..schemas import Record, TokenUsage
from .stages import BAN_TURNS, CONTINUATIONS, STARTS, continuation

Arm = Literal["single", "dual"]
LIMITS = {"single": BUDGETS["B_equal"][1], "dual": BUDGETS["C"][1]}
COST = {"single": 1, "dual": 2}
SEED = 20261216


class Source(Record):
    """补充赛事按公开小局 ID 留存来源，不写入本轮选择或赛果。"""

    league: str
    cutoff: str
    match: str = Field(min_length=1)
    game_id: str = Field(min_length=1)

    @model_validator(mode="after")
    def check_league(self):
        if self.league == EVALUATION_HOLDOUT or LEAGUE_START.get(self.league) != self.cutoff:
            raise ValueError("补充评审赛事或冻结日期有误")
        return self


class Question(Record):
    number: int = Field(ge=1)
    game: int = Field(ge=1)
    turn: int = Field(ge=1, le=len(TURNS))
    prepared: PairReviewResult
    dual: bool
    source: Source | None = None

    @property
    def league(self) -> str:
        return self.source.league if self.source else EVALUATION_HOLDOUT

    def check(self):
        if self.prepared.status != "local" or self.prepared.reviews or not self.prepared.options:
            raise ValueError("冻结题面含评审意见或缺少候选")
        options = self.prepared.options
        if (len({o.id for o in options}) != len(options)
                or len({frozenset(o.hero_ids) for o in options}) != len(options)):
            raise ValueError("候选编号或组合重复")
        size = 2 if self.turn + 1 in CONTINUATIONS else 1
        for o in options:
            facts = {f.id: f.role for f in o.facts}
            if (len(facts) != len(o.facts) or len(set(o.lanes)) != size or len(set(o.hero_ids)) != size
                    or any(not fid.startswith(o.id + "_") for fid in facts)
                    or facts.get(o.id + "_fit") != "lineup" or facts.get(o.id + "_contest") != "opponent"
                    or facts.get(o.id + "_last") != ("opponent" if self.turn in (18, 19) else None)):
                raise ValueError("冻结候选的分路或必引依据不符")


def sample(size: int, offset: int, *, all_turns=False, league=EVALUATION_HOLDOUT):
    """一局只取一个窗口。跳过前面整组可评审题，保证扩展题和原题没有共用小局。"""
    if size < 1 or offset < 0:
        raise ValueError("题数须为正数，起点不可为负")
    if all_turns and (size % len(TURNS) or offset % len(TURNS)):
        raise ValueError("逐手评估的题数和起点须为 20 的倍数")
    turns = tuple(range(1, len(TURNS) + 1)) if all_turns else (6, 8, 18)
    asset = dataset.RELEASE / dataset.ASSET
    dataset.check(asset)
    with closing(dataset.connect(asset)) as db:
        drafts = list(draft_windows(db, league, all_turns=all_turns))
    if league == EVALUATION_HOLDOUT:
        expected = STARTS if all_turns else turns
        if any(tuple(windows) != expected for _, windows in drafts):
            raise ValueError("年总窗口顺序或数量不符")
    order = list(range(len(drafts)))
    random.Random(SEED).shuffle(order)
    if all_turns:
        order.reverse()  # 从另一端取题，优先保留未参与双选调试的小局。
    questions = []
    names = None
    for i in range(offset + size):
        turn = turns[i % len(turns)]
        start = turn - 1 if turn in CONTINUATIONS else turn
        while order:
            index = order.pop()
            game, windows = drafts[index]
            request = windows.get(start)
            if request is None:
                continue
            if turn in CONTINUATIONS:
                request = continuation(request)
                if request is None:
                    continue
            prepared = prepare_review(request)
            audit(request, prepared)
            if prepared.options:
                break
        else:
            raise ValueError(f"可用独立小局不足，当前顺序仅能选出 {i} 题，请减小题数或起点")
        if i >= offset:
            roster = {h.id: h.name for h in request.roster}
            if names is None:
                names = roster
            elif names != roster:
                raise ValueError("抽样题的赛前图鉴不一致")
            dual = review_route(turn, request.strategy, prepared).execution == "dual"
            source = None
            if league != EVALUATION_HOLDOUT:
                source = Source(league=league, cutoff=request.context.bp_reference.decision_date,
                                match=game.match, game_id=game.id)
            questions.append(Question(number=i + 1, game=index + 1, turn=turn, prepared=prepared,
                                      dual=dual, source=source))
    return questions, names


class Call(Record):
    ms: int = Field(ge=0)
    tokens: int | None = Field(ge=0)
    usage: TokenUsage | None = None


class Result(Record):
    requests: int = Field(ge=0, le=2)
    ms: int | None = Field(ge=0)
    tokens: int | None = Field(ge=0)
    reviews: list[PairOpinion] = Field(max_length=2)
    failures: dict[PairRole, str]
    calls: dict[Literal["combined", "lineup", "opponent"], Call] = {}

    @classmethod
    def interrupted(cls, arm):
        return cls(requests=COST[arm], ms=None, tokens=None, reviews=[],
                   failures={"lineup": "interrupted", "opponent": "interrupted"})

    @property
    def full(self):
        return len(self.reviews) == 2

    @property
    def split(self):
        return self.full and self.reviews[0].option_id != self.reviews[1].option_id

    def check(self, q: Question, arm: Arm):
        roles = [v.role for v in self.reviews] + list(self.failures)
        if sorted(roles) != ["lineup", "opponent"] or self.requests > COST[arm]:
            raise ValueError("会商意见、缺失原因或请求数异常")
        if self.ms is None and self != Result.interrupted(arm):
            raise ValueError("中断占用与整组预算不符")
        if self.reviews and self.requests < (1 if arm == "single" else len(self.reviews)):
            raise ValueError("有效意见与请求数不符")
        if self.calls:
            allowed = {"combined"} if arm == "single" else {"lineup", "opponent"}
            if self.calls.keys() - allowed or len(self.calls) != self.requests:
                raise ValueError("模型分项与评审角色不符")
            for call in self.calls.values():
                if call.usage and call.tokens != call.usage.input + call.usage.output:
                    raise ValueError("请求用量与明细不符")
            totals = [c.tokens for c in self.calls.values()]
            if self.tokens != (None if None in totals else sum(totals)):
                raise ValueError("模型请求与总用量不符")
        check_citations(q.prepared, self.reviews)


class Batch(Record):
    version: Literal[1] = 1
    run: str
    model: str
    provider: str
    mode: Literal["mock", "live"]
    created: str
    revision: str
    code: str
    dataset_key: str
    plan: str
    limits: dict[Arm, int]
    effort: Literal["none", "low"] | None
    menu: bool
    common_prompt: bool = False
    questions: list[Question] = Field(min_length=1)
    results: dict[str, dict[Arm, Result]] = {}
    budget: int | None

    @property
    def league(self) -> str:
        return self.questions[0].league

    @property
    def cutoff(self) -> str:
        return LEAGUE_START[self.league]

    @model_validator(mode="after")
    def check_sources(self):
        if self.common_prompt and (self.menu or self.mode != "live" or self.effort != "none"):
            raise ValueError("通用提示词对照需使用真实模型，关闭思考并停用独立Prompt")
        if len({q.league for q in self.questions}) != 1:
            raise ValueError("评审题库混入不同赛事")
        ids = {q.source.game_id if q.source else q.game for q in self.questions}
        if len(ids) != len(self.questions):
            raise ValueError("评审小局 ID 重复")
        return self

    @classmethod
    def create(cls, run, questions, arms, connection, budget, *, low_effort=False, common_prompt=False):
        code, revision = records.source_version()
        live = connection is not None
        if live != (budget is not None) or (live and budget < 1):
            raise ValueError("真实批次必须指定正数累计上限")
        if low_effort and (not live or connection.model != "gpt-6-luna"):
            raise ValueError("低推理对照仅用于已验证的 gpt-6-luna 真实模式")
        effort = connection.review_effort if live else None
        uses_menu = live and review_choices.enabled(connection.model, effort)
        if common_prompt and not uses_menu:
            raise ValueError("通用提示词对照仅用于默认使用独立Prompt 的模型连接")
        return cls(run=run, mode="live" if live else "mock", budget=budget, effort="low" if low_effort else effort,
                   menu=uses_menu and not common_prompt, common_prompt=common_prompt,
                   model=connection.model if live else "offline-script",
                   provider=connection.provider + "-" + records.digest(connection.endpoint)[:16] if live else "mock",
                   created=datetime.now().astimezone().isoformat(), code=code, revision=revision,
                   dataset_key=records.data_key("replay"), plan=plan_key(questions), questions=questions,
                   limits={arm: LIMITS[arm] for arm in arms})

    @property
    def used(self):
        return sum(row.requests for group in self.results.values() for row in group.values())

    @property
    def complete(self):
        return len(self.results) == len(self.questions)

    def save(self):
        value = self.model_dump(mode="json", by_alias=True)
        records.atomic(records.directory(self.run) / "pairs.json",
                       json.dumps({"sha256": records.digest(value), "batch": value}, ensure_ascii=False))

    def resume(self):
        path = records.directory(self.run)
        if not (path / "pairs.json").exists():
            if any(path.iterdir()) or records.directory(self.run, reports=True).exists():
                raise ValueError("批次目录已有其他资料，请使用新批次")
        else:
            old = read(self.run)
            for field in ("code", "dataset_key", "mode", "model", "provider", "plan", "limits", "effort", "menu",
                          "common_prompt"):
                if getattr(old, field) != getattr(self, field):
                    raise ValueError("模型、代码、预算配置或题目不符，请使用新批次")
            if self.budget is not None and self.budget < old.used:
                raise ValueError("上限低于批次已使用请求数")
            self.created, self.results = old.created, old.results
        self.save()


def plan_key(questions):
    # 不把是否启用双路的派生决策当成题面，允许比较不同调度策略。
    # 正式年总使用原始题面指纹，补充赛事额外绑定首日、系列赛和小局 ID。
    return records.digest([q.model_dump(by_alias=True, exclude={"dual"} if q.source else {"dual", "source"})
                           for q in questions])


def ban_subset(batch: Batch):
    """只筛选已核验的完整批次，不改动原题号、分流和答卷。"""
    if not batch.complete:
        raise ValueError("批次未完成，不能筛选禁用题")
    questions = [q for q in batch.questions if q.turn in BAN_TURNS]
    if not questions:
        raise ValueError("批次没有禁用题")
    return batch.model_copy(update={"questions": questions, "plan": plan_key(questions),
                                    "results": {str(q.number): batch.results[str(q.number)] for q in questions}})


def read(run):
    """调用者持有目录锁。复算不读连接、不下载或重新构建局面。"""
    path = records.directory(run) / "pairs.json"
    if path.is_symlink():
        raise ValueError("答卷不能是符号链接")
    obj = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(obj, dict) or records.digest(obj.get("batch")) != obj.get("sha256"):
        raise ValueError("答卷摘要不匹配")
    batch = Batch.model_validate(obj["batch"])
    numbers = {str(q.number) for q in batch.questions}
    if (not numbers or len(numbers) != len(batch.questions) or batch.run != run
            or len({q.game for q in batch.questions}) != len(numbers)
            or not batch.limits or any(n < 1 for n in batch.limits.values())
            or batch.results.keys() - numbers or batch.plan != plan_key(batch.questions)
            or (batch.mode == "live") != (batch.budget is not None)
            or (batch.budget is not None and batch.used > batch.budget)):
        raise ValueError("批次、题面或预算不匹配")
    for q in batch.questions:
        q.check()
        group = batch.results.get(str(q.number))
        if group is None:
            continue
        if group.keys() != batch.limits.keys():
            raise ValueError("答卷缺少评审组")
        for arm, row in group.items():
            row.check(q, arm)
    return batch
