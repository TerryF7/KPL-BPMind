"""用合成动作核对评审历史一致性。测试不请求外部服务。"""

from types import SimpleNamespace

import pytest

from analytics.events import Turn
from backend.tests.test_draft_review import turn_request
from bpmind.draft.pair_review import prepare_review
from eval.agent.pairs import batch, historical
from eval.agent.pairs.stages import STARTS
from kpl_core.rules import TURNS, WINDOWS


def _question(number, turn):
    return batch.Question(number=number, game=number, turn=turn, dual=True,
                          prepared=prepare_review(turn_request(turn)))


def _game(turn, heroes):
    index = STARTS.index(turn)
    turns = [None] * len(WINDOWS)
    side, kind = TURNS[turn - 1]
    turns[index] = Turn(index + 1, side - 1, kind, heroes)
    teams = [SimpleNamespace(spent=set()) for _ in range(2)]
    return SimpleNamespace(turns=turns, pool_known=True, match="1", id="2", teams=teams)


def test_ban_of_an_already_spent_hero_is_excluded():
    q = _question(1, 1)
    game = _game(1, ("101",))
    game.teams[1 - game.turns[0].side].spent.add("101")
    groups, _, excluded = historical._targets([q], [game])
    assert excluded == 1 and not groups["合计"]


def test_matching_ignores_pair_order_but_requires_both_and_never_scores_simulated_turns():
    q = _question(1, 6)
    selected = q.prepared.options[1]
    first, second = selected.hero_ids
    questions = [q, _question(2, 6), _question(3, 1), _question(4, 7)]
    games = [_game(6, (second, first)), _game(6, (first, "999")), _game(1, ()), None]
    groups, simulated, empty = historical._targets(questions, games)
    assert simulated == empty == 1
    assert groups["合计"] == groups["整组双选"]
    assert [target.option for target in groups["合计"]] == [selected.id, None]


def test_role_missing_is_not_a_hit_when_actual_choice_is_outside_candidates(monkeypatch):
    qs = [_question(1, 1), _question(2, 5), _question(3, 6)]
    games = [_game(1, ("999",)), _game(5, tuple(qs[1].prepared.options[0].hero_ids)),
             _game(6, tuple(qs[2].prepared.options[1].hero_ids))]
    run = batch.Batch.create("test", qs, ["dual"], None, None)
    run.results = {str(q.number): {"dual": batch.Result.interrupted("dual")} for q in qs}
    run.results["3"]["dual"] = SimpleNamespace(reviews=[
        SimpleNamespace(role="lineup", option_id=qs[2].prepared.options[1].id),
        SimpleNamespace(role="opponent", option_id=qs[2].prepared.options[0].id),
    ])
    monkeypatch.setattr(historical, "_verify_sample", lambda r: None)
    monkeypatch.setattr(historical.dataset, "connect", lambda _: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(historical, "events", lambda *_: [SimpleNamespace(name="合成", drafts=games)])
    text = historical.render(run)
    assert "| 合计 | 1/3（33.3%） | 2/3（66.7%） |" in text
    assert "| 合计 | 双 Agent | 阵容 | 1/3（33.3%） | 1/2（50.0%） | 2 |" in text
    assert "| 合计 | 双 Agent | 对手 | 0/3（0.0%） | 0/2（0.0%） | 2 |" in text
    assert "| 禁用 | 双 Agent | 阵容 | 0/1（0.0%） | — | 1 |" in text


def test_rebuild_requires_complete_batch_correct_dataset_and_identical_question(monkeypatch):
    qs = [_question(4, 6)]
    run = batch.Batch.create("test", qs, ["single"], None, None)
    with pytest.raises(ValueError, match="未完成"):
        historical._verify_sample(run)
    run.results = {"4": {"single": batch.Result.interrupted("single")}}
    with pytest.raises(ValueError, match="赛事库"):
        historical._verify_sample(run.model_copy(update={"dataset_key": "other"}))

    def regenerate(size, offset, *, all_turns, league):
        assert (size, offset, all_turns, league) == (1, 3, False, "20260004")
        return [_question(4, 6)], {}

    monkeypatch.setattr(batch, "sample", regenerate)
    historical._verify_sample(run)
    qs[0].game += 1
    run.plan = batch.plan_key(qs)
    with pytest.raises(ValueError, match="题面"):
        historical._verify_sample(run)


def test_bad_history_cannot_be_silently_skipped():
    q = _question(1, 18)
    with pytest.raises(ValueError, match="超出"):
        historical._targets([q], [])
    with pytest.raises(ValueError, match="不完整"):
        historical._targets([q], [_game(18, ("101",))])
    q.source = batch.Source(league="20260003", cutoff="2026-06-17", match="1", game_id="2")
    game = _game(18, ("101", "102"))
    game.match, game.id = "1", "3"
    with pytest.raises(ValueError, match="题源"):
        historical._targets([q], [game])
