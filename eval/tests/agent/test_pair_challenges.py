"""合成故障必须被正确分类。正常的同题意见也必须能交付。"""

import pytest

from eval.agent.pairs import challenges
from eval.tests.agent.test_pair_review import sample


def test_challenges_cover_all_windows_and_only_the_final_pick_checks_last():
    result = challenges.exercise([(sample(t), None) for t in (6, 8, 18)])
    assert set(result["checked_by_turn"]) == {6, 8, 18}
    controls, failures = result["accepted"], result["rejected"]
    assert controls["lineup"] == controls["opponent"] > 0
    assert failures["banned_as_enemy"] == failures["candidate_as_enemy"] == controls["opponent"]
    assert failures["cross_role"] == 2 * controls["opponent"]
    assert 0 < failures["missing_last"] == failures["late_pick"] < failures["own_as_enemy"]


def test_challenges_detect_a_validator_that_accepts_unconfirmed_targets(monkeypatch):
    verify = challenges.verify_opinion

    def faulty(prepared, role, proposal, names):
        if role == "opponent":
            proposal = proposal.model_copy(update={"enemy": prepared._enemies[0]})
        return verify(prepared, role, proposal, names)

    monkeypatch.setattr(challenges, "verify_opinion", faulty)
    with pytest.raises(ValueError, match="candidate_as_enemy"):
        challenges.exercise([(sample(6), None)])


def test_challenges_detect_a_renderer_that_swaps_an_actor(monkeypatch):
    verify = challenges.verify_opinion

    def faulty(prepared, role, proposal, names):
        opinion = verify(prepared, role, proposal, names)
        if role == "opponent":
            opinion.judgment = opinion.judgment.replace(proposal.enemy, "其他英雄")
        return opinion

    monkeypatch.setattr(challenges, "verify_opinion", faulty)
    with pytest.raises(ValueError, match="动作执行者"):
        challenges.exercise([(sample(8), None)])
