from collections import Counter
from dataclasses import replace

import pytest

from analytics.decisions import replay
from analytics.events import events
from analytics.facts import audit
from analytics.models.outcome import freeze
from kpl_core.dataset import connect
from kpl_core.rules import blocked_by_pick


def test_release_boundary(tournaments):
    assert len(tournaments) == 33
    assert min(e.year for e in tournaments.values()) == 2019
    winter = tournaments["20200005"]
    assert winter.year == 2020 and winter.games[0].day.startswith("2021-")
    totals = Counter()
    for event in tournaments.values():
        a = audit(event)
        assert a["slots18"] + a["slots20"] == a["regular"]
        assert a["blind"] + a["regular"] == a["games"]
        totals.update({k: v for k, v in a.items() if isinstance(v, int)})
    assert (totals["series"], totals["games"], totals["regular"], totals["blind"]) == (2906, 11269, 11178, 91)
    assert (totals["slots18"], totals["slots20"], totals["empty_bans"]) == (7635, 3543, 58)
    assert (totals["pool_known"], totals["reused"], totals["invalid_time_series"]) == (10995, 45, 77)
    assert (totals["version_known"], totals["grouped"]) == (0, 741)
    assert (totals["kpl_vs_kpl"], totals["kpl_vs_other"], totals["other_vs_other"]) == (10506, 553, 210)


def test_report_only_games_are_distinct_and_untimed(tournaments):
    games = [g for g in tournaments["202100201"].games if g.id.startswith("report:")]
    assert len(games) == len({g.id for g in games}) == 21
    assert len({g.match for g in games}) == 4
    assert all(g.end is None and not g.timed for g in games)
    assert sum(g.blind for g in games) == 1


def test_2019_tournaments_include_report_only_games_and_swapped_sides(tournaments):
    season = [e for e in tournaments.values() if e.year == 2019]
    assert {e.id: len(e.games) for e in season} == {
        "20190001": 489, "20190002": 54, "20190003": 145, "20190004": 467, "20190006": 67,
    }
    games = [game for event in season for game in event.games]
    assert len({g.match for g in games}) == 318
    assert sum(g.blind for g in games) == 7
    assert len({g.id for g in games if g.id.startswith("report:")}) == 23
    series = [g for g in games if g.match == "report:411791"]
    assert len(series) == 4
    for i, game in enumerate(series):
        esg = game.teams[1 - i % 2]
        assert (esg.id, esg.name, esg.kpl, esg.known) == ("series-report-411791", "ESG", False, False)
        assert len(esg.spent) == 5 * i


def test_unknown_tournament_cannot_enter():
    db = connect()
    try:
        with pytest.raises(ValueError, match="没有范围内的赛事"):
            list(events(db, "20190000"))
    finally:
        db.close()


def test_past_identity_does_not_use_later_league(tournaments):
    cases = Counter()
    for event in tournaments.values():
        for g in event.games:
            before = freeze(g)
            for team, masked in zip(g.teams, (before.blue, before.red), strict=True):
                if team.kpl and not team.known:
                    cases[g.league, team.id] += 1
                if not team.known:
                    assert not masked.roster and masked.team is None
                    assert masked.picks == team.picks
    assert cases == {("20210003", "10036"): 9, ("20260002", "10910"): 9, ("20260002", "12202"): 10}


def test_replay_is_pre_turn_and_uses_team_not_camp(tournaments):
    seen = set()
    for event in tournaments.values():
        for game in event.games:
            if not game.pool_known:
                assert not list(replay(game))
                continue
            picks = [set(), set()]
            for pos, actual in replay(game):
                assert set(pos.own) == picks[pos.side]
                assert set(pos.enemy) == picks[1-pos.side]
                if pos.kind == "pick":
                    assert not pos.blocked.intersection(actual)
                    assert game.teams[pos.side].spent <= pos.blocked
                    picks[pos.side].update(actual)
                    if len(actual) == 2:
                        seen.add((pos.ban_slots, pos.number))
            assert all(set(s.picks) == picks[i] for i, s in enumerate(game.teams))
    assert seen == {(8, 6), (8, 7), (8, 14), (10, 6), (10, 7), (10, 16)}


def test_shapes_and_earlier_lineup(tournaments):
    games = [g for g in tournaments["20260003"].games if g.match == "2026072502"]
    assert set(blocked_by_pick("581")) <= games[1].teams[1].spent
    pos, actual = next(replay(games[1]))
    assert actual == ("585",) and "585" in pos.blocked
    original = games[0]
    changed = replace(original, teams=tuple(replace(s, lineup=()) for s in original.teams),
                      winner=1-original.winner)
    assert list(replay(changed)) == list(replay(original))
