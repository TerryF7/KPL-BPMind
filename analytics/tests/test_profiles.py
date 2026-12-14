import pytest

from analytics.decisions import exposures
from analytics.heroes import profiles
from analytics.models.retrospective import analyze, attach_effects
from analytics.players.profiles import profiles as player_profiles
from analytics.relations import conditional, pairs
from analytics.teams.strength import profiles as team_profiles


def test_finals_opportunities(finals):
    turns = list(exposures(finals.games, finals.heroes))
    heroes, windows, lanes = profiles(finals, turns)
    by_name = {h["name"]: h for h in heroes}
    assert (len(heroes), len(windows)) == (95, 95 * 17)
    assert sum(h["games"] for h in lanes) == 2380
    assert by_name["貂蝉"]["win_rate"] is None
    master = by_name["鲁班大师"]
    assert (master["picks"], master["bans"]) == (24, 213)
    assert master["bp_rate"] == pytest.approx(237/238)
    assert (master["eligible_first_picks"], master["available_first"]) == (24, 24)
    assert sum(h["blind_picks"] for h in heroes) == 60
    evidence = {(r["context"], r["turn"], r["hero"]): (r["chosen"], r["available"],
                 r["other_chosen"], r["other_available"]) for r in conditional(turns)
                if r["trigger"] == "509"}
    assert evidence["own", 7, "155"] == (37, 39, 4, 143)
    assert evidence["enemy", 6, "175"] == (13, 21, 8, 112)
    assert any(k == 0 for k, n, *_ in evidence.values())


def test_pairs_are_symmetric_only_where_appropriate(finals):
    allies, opponents = pairs(finals)
    assert sum(r["games"] for r in allies) == 238*20
    assert sum(r["games"] for r in opponents) == 238*50
    same = {(r["hero"], r["partner"]): r for r in allies}
    vs = {(r["hero"], r["opponent"]): r for r in opponents}
    assert ("509", "155") not in same
    pair = same["155", "509"]
    assert (pair["games"], pair["wins"], pair["simultaneous"], pair["series"]) == (47, 26, 10, 40)
    response = vs["175", "509"]
    assert (response["games"], response["wins"], response["picked_later"]) == (22, 10, 22)
    attach_effects(analyze(finals, 8), [], allies, opponents)
    back = vs["509", "175"]
    assert back["adjusted"] == pytest.approx(-response["adjusted"])
    assert back["p95"] == pytest.approx(-response["p05"])
    assert all(r["adjusted"] is None for r in allies if r["games"] < 10)


def test_player_comparison_requires_replacements(finals):
    review = analyze(finals, 0)
    players, mastery, swaps = player_profiles(finals, review)
    assert (len(players), len(review.expected)) == (74, 238)
    assert sum(r["same_count"] > 1 for r in players) == 55
    assert sum(r["relative_to_peers"] is not None for r in players) == 8
    assert all(r["relative_to_peers"] is None for r in players if r["same_count"] > 1)
    assert sum(r["games"] for r in mastery) == 2380
    assert sum(r["games"] for r in players) == 2440
    assert all(r["used_series"] <= r["available_series"] and r["chosen"] <= r["available"] for r in mastery)
    for r in swaps:
        if r["adjusted_a_minus_b"] is not None:
            assert min(r["games_a"], r["games_b"]) >= 3
            assert min(r["series_a"], r["series_b"]) >= 2


def test_cup_mixed_population(tournaments):
    cup = tournaments["20260002"]
    teams, _ = team_profiles(cup, 0)
    players, usage, swaps = player_profiles(cup, analyze(cup, 0))
    ids = {s.id for g in cup.games for s in g.teams if s.kpl}
    assert ids == {r["team"] for r in teams} == {r["team"] for r in players}
    assert all(r["team"] in ids for r in usage + swaps)
    assert sum(t["vs_other"] for t in teams) == sum(sum(s.kpl for s in g.teams) == 1 for g in cup.games) > 0
    assert sum(t["games"] for t in teams) == sum(s.kpl for g in cup.games for s in g.teams)
    ranked, _, _ = profiles(cup, exposures(cup.games, cup.heroes))
    assert sum(h["picks"] for h in ranked) == len(cup.drafts)*10


def test_group_evidence_is_stage_specific(tournaments):
    summer = tournaments["20260003"]
    assert {s.group for g in summer.games if g.stage == "常规赛第二轮" for s in g.teams} == {"S", "A", "B"}
    assert {s.group for g in summer.games if g.stage == "常规赛第三轮" for s in g.teams} == {"S", "A"}
    assert all(s.group is None for g in summer.games if g.stage == "季后赛" for s in g.teams)
