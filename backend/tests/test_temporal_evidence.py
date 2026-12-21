"""合成 BP 时效边界、冷启动和角色引用。"""

import asyncio
from datetime import date

import pytest
from pydantic import ValidationError

from backend.tests.test_pair_evidence import request_at
from bpmind.agent.review_prompts import build_request
from bpmind.agent.review_validation import RejectedOpinion, _Lineup, verify_opinion
from bpmind.draft.decision import decision
from bpmind.draft.pair_review import prepare_review
from bpmind.history.advice import Season
from bpmind.history.lanes import with_match_lanes
from bpmind.history.temporal import effective_games, support
from bpmind.model.round import tactical_reason
from bpmind.schemas import BPReference, PairReviewResult


@pytest.mark.parametrize(("days", "tier"), [(1, "S"), (30, "S"), (31, "A"), (90, "A"),
                                            (91, "B"), (180, "B"), (181, "C"), (365, "C")])
def test_tier_and_sample_size_are_separate(days, tier):
    one = support([days])
    assert one.tier == tier and not one.reliable and one.effective == 1
    many = support([days] * 64)
    assert many.tier == tier and many.reliable == (tier != "C")
    assert many.effective == pytest.approx(64)


@pytest.mark.parametrize("days", [-1, 0, 366])
def test_invalid_age_never_reaches_weight_lookup(days):
    for measure in (support, effective_games):
        with pytest.raises(ValueError):
            measure([days])


def test_minimal_window_expands_only_until_enough_weight_and_keeps_raw_counts():
    ages = [270, 90, 90, 90, 90, 90, 1]
    evidence = support(ages)
    assert evidence.days == 90 and evidence.games == 6 and evidence.latest == 1
    assert evidence.mass == pytest.approx(2.5 + 2 ** (-1 / 90))
    assert evidence.effective == pytest.approx(evidence.mass ** 2 / (1.25 + 2 ** (-2 / 90)))
    assert effective_games(ages) != evidence.effective
    assert support([]) is None and effective_games([]) == 0
    assert not support([1, 365, 365, 365]).reliable


def test_window_includes_day_365_and_never_moves_back_with_explicit_cutoff():
    ref = BPReference(decisionDate="2025-01-01", before="2024-10-01")
    assert ref.since == date(2024, 1, 2) and not ref.uses_season
    with pytest.raises(ValidationError):
        BPReference(decisionDate="2025-01-01", before="2024-10-01", start="2024-01-01")


def test_no_calendar_games_only_allows_supported_primary_lanes(monkeypatch):
    ctx = request_at(6).context
    ctx.bp_reference = BPReference(decisionDate="2026-01-01")
    data = Season(games=100, names={h.id: h.name for h in ctx.legal_heroes})
    for hero, age in (("101", 30), ("102", 181), ("103", 7)):
        data.appearances["20", hero, "中路", "甲"] = 20
        data.pick_games[hero] = 40 if hero == "103" else 20
        data.ages["lane", hero, "中路"] = [age] * 20
    monkeypatch.setattr("bpmind.history.lanes.current_lanes",
                        lambda _: dict(league="2026", name="合成", games=0, counts={}))
    monkeypatch.setattr("bpmind.history.lanes.season_for", lambda _: data)
    updated = asyncio.run(with_match_lanes(ctx))
    assert updated.lane_sample["counts"] == {"101": {"中路": 20}}
    assert updated.legal_heroes[0].lanes == ["中路"] and "推断" in updated.lane_source
    assert ctx.lane_sample["games"] == 100


def test_weak_facts_survive_storage_but_cannot_be_sent_or_cited(monkeypatch):
    request = request_at()
    ctx = request.context
    ctx.bp_reference = BPReference(decisionDate="2026-10-02")
    ctx.phase = "合成时效"
    names = {h.id: h.name for h in request.roster}
    data = Season(games=100, names=names)
    data.together["101", "102"] = 40
    data.ages["duo", "101", "102"] = [200] * 40
    data.ages["pick", "101"] = [1] * 10
    monkeypatch.setattr("bpmind.history.advice.season", lambda _: data)
    prepared = prepare_review(request)
    option = next(o for o in prepared.options if "101" in o.hero_ids)
    weak = option.id + "_duo"
    assert any(f.id == weak and f.background_only and "时效 C" in f.text for f in option.facts)
    stored = PairReviewResult.model_validate_json(prepared.model_dump_json(by_alias=True))
    for review in (prepared, stored):
        for menu in (True, False):
            prompt = build_request(review, ("lineup",), names, concise=True, menu=menu)
            assert weak not in prompt.messages[-1].content and weak not in str(prompt.response_format)
        choice = _Lineup(optionId=option.id, refs=[option.id + "_fit", weak], focus="中路",
                         setup="主动压线", follow="掩护转线", risk="容易落单", response="收缩阵型")
        with pytest.raises(RejectedOpinion, match="invalid_reference"):
            verify_opinion(review, "lineup", choice, names.values())
        choice.refs.pop()
        choice.setup = "当前版本主流"
        with pytest.raises(RejectedOpinion, match="stat_restatement"):
            verify_opinion(review, "lineup", choice, names.values())
    first = decision(ctx).options[0]
    assert tactical_reason(first, "近期热门") == first.reason


@pytest.mark.parametrize(("known", "expected"), [([60], 90), ([59, 60], 180), ([0, 59, 59], 365)])
def test_preference_window_stops_at_first_adequate_sample(monkeypatch, known, expected):
    from bpmind.history import advice

    cutoff = date(2026, 4, 5)
    calls = []

    def load(before, days, half_life):
        assert before == cutoff and half_life == 90
        calls.append(days)
        return Season(known=known[len(calls) - 1])

    monkeypatch.setattr(advice, "snapshot", load)
    result = advice.season.__wrapped__(cutoff)
    assert result.known == known[-1]
    assert calls == [days for days in (90, 180, 365) if days <= expected]


def test_relation_search_expands_without_overriding_explicit_scope(monkeypatch):
    from bpmind.tools import bp_relations

    calls = []

    def query(**options):
        days = (options["decision"] - options["start"]).days
        calls.append(days)
        rows = [] if days < 180 else [dict(kind="partner", heroIds=["101"], anchorIds=["102"], sufficient=True)]
        return dict(rows=rows, heroes={})

    monkeypatch.setattr(bp_relations, "query_hero_relations", query)
    args = bp_relations.RelationLookup(hero="甲", turn=None)
    ref = BPReference(decisionDate="2026-10-02")
    assert bp_relations.hero_relations(ref, args)["rows"]
    assert calls == [90, 180]
    calls.clear()
    limited = BPReference(decisionDate="2026-10-02", start="2026-09-28")
    assert not bp_relations.hero_relations(limited, args)["rows"]
    assert calls == [4]
