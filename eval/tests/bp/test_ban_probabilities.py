"""跨局概率题只发送开局时的英雄信息。合成响应检查失败分母和概率条数。"""

from collections import defaultdict
from contextlib import closing

import pytest

from kpl_core.dataset import connect

from eval.bp import ban_probabilities as study


@pytest.fixture(scope="module")
def samples():
    with closing(connect()) as db:
        return study.plans(db, "development")


def test_request_body_is_blind_to_target_and_exclusive_flags_are_the_only_difference(samples):
    tasks, labels, missing = samples
    assert not missing and len(tasks) == 2*len(labels) == 388
    index = defaultdict(dict)
    for t in tasks:
        assert set(t.payload) == {"camp", "pairs"} and t.payload["camp"] in ("蓝方", "红方")
        index[t.key][t.label] = t.payload["pairs"]
        names = []
        for row in t.payload["pairs"]:
            assert set(row) == ({"left", "right", "prior", "exclusive"} if t.label == "context"
                                else {"left", "right", "prior"})
            assert 0 < row["prior"] < 100 and row["left"] and row["right"]
            names += [row["left"], row["right"]]
        assert len(names) == len(set(names))
    for key, pair in index.items():
        assert set(pair) == set(study.ARMS)
        for prior, visible in zip(pair["prior"], pair["context"], strict=True):
            assert prior.items() <= visible.items() and visible["exclusive"] in ("left", "right")
        assert len(pair["prior"]) == labels[key]["pairs"]
    assert len({study.Protocol.digest(t) for t in tasks}) == len(tasks)


def test_pairing_and_base_probability_do_not_use_a_ban_label():
    w = {"1": 3, "2": 4, "3": 3, "4": 2, "5": 5}
    pairs = study.match(w, {"5"}, {"1", "2"}, ("g", 1))
    assert {frozenset(p) for p in pairs} == {frozenset("23"), frozenset("14")}
    assert study.probability(w, "2", "3") == 4/7
    assert study.match(w, set(), set(), ("g", 1)) == []


def test_invalid_slots_fail_closed_and_empty_predictions_fall_back_to_same_prior(samples):
    tasks, labels, _ = samples
    answers = {}
    for t in tasks:
        valid = t.label == "context"
        n = len(t.payload["pairs"])
        answers[study.Protocol.digest(t)] = study.Response(
            status="ok" if valid else "timeout", probabilities=[50]*n if valid else [], ids=[], ms=1)
    data = study.grade(tasks, labels, answers)
    out = data["overall"]
    assert data["by_group"].keys() == {"编号组", "S", "A", "B"}
    assert sum(g["gain"]["n"] for g in data["by_group"].values()) == out["gain"]["n"]
    assert out["sides"] == out["prior_valid"]["n"] == 194 and out["prior_valid"]["mean"] == 0
    assert out["both"] + out["neither"] + out["scorable"] == out["pairs"]
    assert out["prior"] == out["frequency"]
    assert out["context"]["mean"] == 0.25
    assert out["gain"]["n"] == 181 and out["valid_gain"]["n"] == 0
    for vals in ([50], [101], [True]):
        with pytest.raises(ValueError):
            study.Protocol.read(tasks[0], {"status": "ok", "probabilities": vals, "ids": [], "ms": 123})


def test_pair_choice_and_prompt_are_unchanged_when_target_bans_are_replaced(monkeypatch, samples):
    source = study.states

    def swapped(db, batch):
        for g, played, used in source(db, batch):
            yield g, type(played)(played.picks, played.bans[::-1]), used

    monkeypatch.setattr(study, "states", swapped)
    with closing(connect()) as db:
        trials, targets, _ = study.plans(db, "development")
    assert trials == samples[0] and targets != samples[1]


def test_conditional_odds_equal_the_ratio_from_enumerating_valid_five_sets():
    from itertools import combinations
    from math import prod

    weights = {"a": 0.3, "b": 0.6, "c": 1.1, "d": 0.5, "e": 1.3, "f": 2.0, "g": 1.1}
    allowed = {s: prod(weights[h] for h in s) for s in combinations(weights, 5) if ("a" in s) != ("b" in s)}
    expected = sum(x for s, x in allowed.items() if "a" in s) / sum(allowed.values())
    assert study.probability(weights, "a", "b") == pytest.approx(expected)
