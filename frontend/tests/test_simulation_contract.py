"""用合成局面核对前端模拟器与后端的禁选规则、请求和响应协议。"""

import json
import subprocess
from pathlib import Path

import pytest

from bpmind.draft.checks import LaneCheck
from bpmind.draft.decision import decision
from bpmind.draft.lanes import double_pick
from bpmind.draft.pair_review import prepare_review
from bpmind.draft.rules import TURNS, blocked_by_pick
from bpmind.model.round import RoundChoice, selected_plan
from bpmind.schemas import DraftReviewRequest, FinishedPosition
from bpmind.services.analysis import AnalysisRequest, BPAnalysis, Recommendation

TESTS = Path(__file__).parent
NODE = ["node", "--experimental-strip-types"]


@pytest.fixture(scope="module")
def draft():
    output = subprocess.check_output([*NODE, "syntheticDraft.ts"], cwd=TESTS)
    return json.loads(output)


def test_simulator_matches_backend_rules_and_assistant(draft):
    *turns, final = draft["positions"]
    assert len(turns) == len(TURNS) == 20
    available = {hero["id"] for hero in turns[0]["context"]["legalHeroes"]}
    assert blocked_by_pick("582") <= available
    finished = AnalysisRequest.model_validate(final)
    assert isinstance(finished.context, FinishedPosition)
    assert finished.win_estimate and not finished.recommendations
    for index, (payload, (camp, kind), action) in enumerate(
        zip(turns, TURNS, finished.context.history, strict=True)
    ):
        request = AnalysisRequest.model_validate({k: v for k, v in payload.items() if k != "pair"})
        position = LaneCheck.model_validate({"context": payload["context"], "check": "lineups"}).context
        assert request.recommendations and request.win_estimate == (index >= 5)
        assert position.turn == index + 1
        assert position.history == finished.context.history[:index]
        assert position.side == action.side == {1: "blue", 2: "red"}[camp]
        assert position.kind == action.kind == kind
        assert payload["pair"] == double_pick(position)
        assert {hero.id for hero in position.legal_heroes} == available
        assert action.hero_id in available
        available -= blocked_by_pick(action.hero_id) if kind == "pick" else {action.hero_id}


def test_frontend_accepts_verified_recommendations_and_reviews(draft):
    replies = []
    for payload in draft["positions"][:-1]:
        # 合成局面固定使用题面分路，不读取当年赛事或调用真实模型。
        context = {**payload["context"], "bpReference": None}
        request = DraftReviewRequest(mode="draftReview", strategy="dual", context=context, **draft["inputs"])
        plan = decision(request.context)
        assert plan.options
        if double_pick(request.context):
            # 刻意选择末组，验证客户端接受服务端重新置顶的组合。
            assert len(plan.options) > 1
            option = plan.options[-1]
            choice = RoundChoice(
                heroIds=option.hero_ids, lanes=option.lanes, reason="合成理由", risk="合成风险", response="合成应对",
            )
            plan = selected_plan(plan, choice)
        result = BPAnalysis(
            recommendations=[Recommendation(heroId=hero, reason="合成理由") for hero in plan.shortlist],
            decision=plan, winEstimate=None,
        )
        replies.append({
            "context": payload["context"],
            "analysis": result.model_dump(by_alias=True),
            "review": prepare_review(request).model_dump(by_alias=True, exclude_none=True),
        })
    subprocess.run([*NODE, "checkDraftReplies.ts"], input=json.dumps(replies), text=True, cwd=TESTS, check=True)
