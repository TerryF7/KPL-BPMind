"""双选候选的分母、配对与固定样本边界。"""

import json
from collections import Counter
from contextlib import closing
from datetime import date

import pytest

from backend.tests.test_pair_evidence import request_at
from bpmind.history.advice import calendar_season, season, weight
from eval.agent.pairs import late, ranking
from kpl_core import dataset


def test_counts_use_only_prior_games_in_the_same_double_pick_window():
    cutoff = date(2026, 1, 14)
    with closing(dataset.connect()) as db:
        rows = db.execute("""
            SELECT turn_number, min(hero_id), max(hero_id), date(start_time)
            FROM matches JOIN games USING(match_key) JOIN bp_actions USING(game_key)
            WHERE start_time >= '2026-01-01' AND end_time < ? AND end_time > start_time
              AND order_status='turn_ranges' AND action='pick' AND order_min < order_max
            GROUP BY game_key, turn_number HAVING count(*)=2
        """, (cutoff.isoformat(),)).fetchall()
    raw, weighted = Counter(), Counter()
    for n, a, b, day in rows:
        raw[n, (a, b)] += 1
        weighted[n, (a, b)] += weight(date.fromisoformat(day), cutoff)
    snapshot = calendar_season(cutoff)
    assert len(rows) == 15
    assert snapshot.double_games == raw
    assert dict(snapshot.double_picks) == pytest.approx(dict(weighted))


@pytest.mark.parametrize("year", [2025, 2026])
def test_rolling_snapshot_includes_prior_year_but_excludes_decision_day(year):
    cutoff = date(year, 1, 1)
    prior = season(cutoff)
    assert 1 <= (cutoff - prior.start).days <= 365
    with closing(dataset.connect()) as db:
        rows = db.execute("""
            SELECT hero_id, position_name, count(*) FROM matches
            JOIN games USING(match_key) JOIN lineups USING(game_key)
            WHERE start_time >= ? AND end_time < ? AND end_time > start_time
              AND order_status='turn_ranges'
            GROUP BY hero_id, position_name
        """, (prior.start.isoformat(), cutoff.isoformat())).fetchall()
    assert prior.games == sum(n for _, _, n in rows) // 10
    assert {(hero, lane): n for hero, counts in prior.lane_games.items() for lane, n in counts.items()} == {
        (hero, lane): n for hero, lane, n in rows
    }
    assert calendar_season(cutoff).games == 0


def test_team_pairs_and_responses_exclude_future_picks():
    cutoff = date(2026, 1, 14)
    with closing(dataset.connect()) as db:
        pairs = db.execute("""
            SELECT a.team_id, a.hero_id, b.hero_id
            FROM matches JOIN games USING(match_key)
            JOIN lineups a USING(game_key) JOIN lineups b USING(game_key)
            WHERE start_time >= '2026-01-01' AND end_time < ? AND end_time > start_time
              AND order_status='turn_ranges' AND a.camp=b.camp AND a.hero_id<b.hero_id
        """, (cutoff.isoformat(),)).fetchall()
        responses = db.execute("""
            SELECT a.turn_number, a.hero_id, b.hero_id, date(start_time)
            FROM matches JOIN games USING(match_key)
            JOIN bp_actions a USING(game_key) JOIN bp_actions b USING(game_key)
            WHERE start_time >= '2026-01-01' AND end_time < ? AND end_time > start_time
              AND order_status='turn_ranges' AND a.action='pick' AND b.action='pick'
              AND a.order_min<a.order_max AND a.camp<>b.camp AND b.order_max<a.order_min
        """, (cutoff.isoformat(),)).fetchall()
    targets, counts = Counter(), Counter()
    for n, hero, target, day in responses:
        w = weight(date.fromisoformat(day), cutoff)
        targets[n, target] += w / 2  # 同一个对手在两名候选的记录中各出现一次。
        counts[n, hero, target] += w
    snapshot = calendar_season(cutoff)
    assert len(pairs) == 100 and len(responses) == 70
    assert snapshot.team_pair_games == Counter((team, (a, b)) for team, a, b in pairs)
    assert dict(snapshot.double_targets) == pytest.approx(dict(targets))
    assert dict(snapshot.double_responses) == pytest.approx(dict(counts))


def test_diversity_only_counts_complete_triples():
    rows = [dict(pairs=[["a", "b"], ["a", "c"], ["a", "d"]]),
            dict(pairs=[["a", "b"], ["c", "d"], ["e", "f"]]),
            dict(pairs=[["a", "b"]]), dict(pairs=[])]
    assert ranking.diversity(rows) == [2, "5.00", "1/2"]
    assert ranking.diversity(rows[2:]) == [0, "—", "—"]


def test_original_sample_is_frozen_by_game_and_turn(tmp_path, monkeypatch):
    groups = dict(ranking.samples())
    assert len(groups["20260004"]) == 30 and sum(map(len, groups.values())) == 90
    data = json.loads(ranking.SAMPLES.read_text())
    data["20260004"]["8"][0] = data["20260004"]["6"][0]
    bad = tmp_path / "invalid.json"
    bad.write_text(json.dumps(data))
    monkeypatch.setattr(ranking, "SAMPLES", bad)
    with pytest.raises(ValueError, match="小局重复"):
        list(ranking.samples())


def test_transfer_keeps_every_recoverable_prefix_including_empty_plans(monkeypatch):
    assert late.TRANSFER.keys().isdisjoint(dict(ranking.samples()))

    def check(game, request):
        ctx = request.context
        assert ctx.bp_reference.decision_date == late.TRANSFER[game.league]
        assert ctx.turn == 18 and len(ctx.history) == 17
        assert game.pool_known and game.timed
        assert len(request.blue_spent) == len(request.red_spent) == 5 * (game.number - 1)
        return {"league": game.league, "pairs": []}

    monkeypatch.setattr(ranking, "evaluate", check)
    with closing(dataset.connect()) as db:
        result = late.collect(db)
    assert Counter(r["league"] for r in result["rows"]) == {"20250001": 571, "20250004": 92, "20260002": 103}
    assert {league: (len(e["unknown"]), len(e["truncated"])) for league, e in result["excluded"].items()} == {
        "20250001": (0, 1), "20250004": (76, 0), "20260002": (81, 0),
    }


def test_transfer_separates_newly_reachable_targets_from_reranking():
    row = dict(league="20250001", match="1", game="2", turn=18, fixed=False, context="a",
               target=["a", "d"], reachable=True, pairs=[["a", "b"], ["a", "c"], ["a", "d"]])
    baseline = dict(rows=[row], excluded={})
    current = dict(rows=[dict(row, pairs=[*row["pairs"][:2], ["b", "e"]])], excluded={})
    comparison = late.compare(current, baseline)
    assert "Recall@3 新增命中 0 题、失去 1 题" in comparison
    assert "两版都有三组的 1 题，变化 -100.00" in comparison
    early = dict(row, turn=8)
    assert "两版都有三组的 0 题" in ranking.late_overlap_change([early], [early])
    with pytest.raises(ValueError, match="排除范围"):
        late.compare(dict(current, excluded={"extra": []}), baseline)
    empty = dict(rows=[dict(row, pairs=[], reachable=False)], excluded={})
    recovered = late.compare(baseline, empty)
    assert "新增可入选 1 题" in recovered and "其中 1 题" in recovered
    assert "两版都有三组的 0 题" in recovered
    assert "其中 0 题" in late.compare(baseline, current)
    with pytest.raises(ValueError, match="不能配对"):
        late.compare(dict(current, rows=[dict(row, context="b")]), baseline)


def test_reachable_checks_pool_and_lanes_without_changing_request():
    ctx = request_at(18).context
    assert ranking.reachable(ctx, ["101", "102"])
    assert not ranking.reachable(ctx, ["101", "103"])
    assert not ranking.reachable(ctx, ["101", "999"])
    assert len(ctx.legal_heroes) == 4


def test_only_whole_pair_counts_and_empty_windows_remain_in_denominator():
    rows = [dict(target=["101", "102"], pairs=pairs, ns=1000000, reachable=bool(pairs)) for pairs in (
        [], [["101", "103"], ["102", "104"]], [["101", "103"], ["101", "102"]])]
    assert ranking.summary(rows) == [3, 2, 2, 0, 1, "33.33%", "4/6", "1.00", "1.00"]


def test_recall_change_separates_reordering_from_new_hits_and_keeps_empty_windows():
    target, other = ["a", "b"], ["a", "c"]
    row = dict(league="20250001", match="1", target=target, pairs=[other, target])
    empty = dict(row, league="20260002", pairs=[])
    before = [row, empty]
    after = [dict(row, pairs=[target, other]), empty]
    assert ranking.recall_change(after, before, 1) == "Recall@1 新增命中 1 题、失去 0 题，变化 +50.00 [0.00, +100.00]"
    assert ranking.recall_change(after, before, 3) == "Recall@3 新增命中 0 题、失去 0 题，变化 0.00 [0.00, 0.00]"


@pytest.mark.parametrize("field", ["context", "match", "game", "target", "turn", "fixed"])
def test_pairing_rejects_mismatched_inputs(field):
    row = dict(league="20260004", match="1", game="2", turn=6, fixed=True,
               context="original", target=["101", "102"])
    with pytest.raises(ValueError, match="不能配对"):
        ranking.report([row], [{**row, field: "changed"}])
