"""用合成局面核对前端模拟器与后端的禁选规则和请求协议。"""

import json
import subprocess
from pathlib import Path

from bpmind.draft.checks import LaneCheck
from bpmind.draft.lanes import double_pick
from bpmind.draft.rules import TURNS, blocked_by_pick
from bpmind.schemas import FinishedPosition
from bpmind.services.analysis import AnalysisRequest


def test_simulator_matches_backend_rules_and_assistant():
    output = subprocess.check_output(
        ["node", "--experimental-strip-types", "syntheticDraft.ts"],
        cwd=Path(__file__).parent,
    )
    *turns, final = json.loads(output)
    assert len(turns) == len(TURNS) == 20
    available = {hero["id"] for hero in turns[0]["context"]["legalHeroes"]}
    assert blocked_by_pick("582") <= available
    finished = AnalysisRequest.model_validate(final)
    assert isinstance(finished.context, FinishedPosition)
    assert finished.win_estimate and not finished.recommendations
    for index, (payload, (camp, kind), action) in enumerate(
        zip(turns, TURNS, finished.context.history, strict=True)
    ):
        pair = payload.pop("pair")
        request = AnalysisRequest.model_validate(payload)
        position = LaneCheck.model_validate({"context": payload["context"], "check": "lineups"}).context
        assert request.recommendations and request.win_estimate == (index >= 5)
        assert position.turn == index + 1
        assert position.history == finished.context.history[:index]
        assert position.side == action.side == {1: "blue", 2: "red"}[camp]
        assert position.kind == action.kind == kind
        assert pair == double_pick(position)
        assert {hero.id for hero in position.legal_heroes} == available
        assert action.hero_id in available
        available -= blocked_by_pick(action.hero_id) if kind == "pick" else {action.hero_id}
