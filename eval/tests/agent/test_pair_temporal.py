"""跨届补充评估只读固定发布库，禁止读取模型连接。"""

from collections import Counter
from contextlib import closing

import pytest

from analytics.events import events
from bpmind.model import store
from kpl_core import dataset
from kpl_core.competitions import EVALUATION_HOLDOUT

from eval.agent import records
from eval.agent.pair_review import LEAGUE_START, draft_windows
from eval.agent.pairs import batch, report
from eval.agent.pairs.__main__ import main
from eval.agent.pairs.stages import STARTS


@pytest.fixture(scope="module")
def summer():
    questions, _ = batch.sample(40, 0, all_turns=True, league="20250002")
    return questions


def test_cross_year_positions_bind_to_the_real_draft_and_do_not_overlap(summer):
    tail, _ = batch.sample(20, 20, all_turns=True, league="20250002")
    assert batch.plan_key(tail) == batch.plan_key(summer[20:])
    assert len({q.game for q in summer}) == len({q.source.game_id for q in summer}) == 40
    assert [q.turn for q in summer] == list(range(1, 21)) * 2
    with closing(dataset.connect()) as db:
        tournament, = events(db, "20250002")
    drafts = tournament.drafts
    for q in summer:
        game = drafts[q.game - 1]
        assert (q.source.league, q.source.match, q.source.game_id) == (game.league, game.match, game.id)
        assert q.source.cutoff == "2025-06-05" <= game.day


def test_summer_evidence_uses_only_completed_matches_before_opening_day():
    with closing(dataset.connect()) as db:
        prior = db.execute("""
            SELECT DISTINCT hero_id FROM bp_actions JOIN games USING(game_key) JOIN matches USING(match_key)
            WHERE start_time >= '2026-01-01' AND end_time < '2026-06-17' AND end_time > start_time
              AND order_status='turn_ranges' AND hero_id IS NOT NULL
        """)
        roster = {row[0] for row in prior}
        truncated = {}
        for game, windows in draft_windows(db, "20260003", all_turns=True):
            if len(windows) != len(STARTS):
                truncated[game.id] = list(windows)
            first = windows[1]
            assert first.context.bp_reference.decision_date == "2026-06-17"
            assert {h.id for h in first.roster} == roster
            assert first.context.lane_sample["games"] == 758
            assert len(first.blue_spent) == len(first.red_spent) == 5 * (game.number - 1)
            for i, (turn, request) in enumerate(windows.items()):
                prefix = [hid for action in game.turns[:i] for hid in action.heroes]
                assert [h.hero_id for h in request.context.history] == prefix
                assert request.context.turn == turn == len(prefix) + 1
        # 三次空禁、一次已失效禁用。问题可以取到该轮，不能按真实结果猜补下一轮。
        assert len(truncated) == 4
        assert truncated["48251408_38_1784972928"] == [1]


def test_source_is_part_of_plan_and_cannot_be_mixed_or_relabelled(summer):
    a, b = summer[:2]
    released = a.model_copy(update={"source": None})
    original = records.digest([released.model_dump(by_alias=True, exclude={"source", "dual"})])
    assert released.league == EVALUATION_HOLDOUT
    assert batch.plan_key([released]) == original != batch.plan_key([a])
    with pytest.raises(ValueError, match="冻结日期"):
        batch.Source(league=a.league, cutoff="2025-06-06", match=a.source.match, game_id=a.source.game_id)
    with pytest.raises(ValueError, match="不同赛事"):
        batch.Batch.create("mixed", [released, b], ["single"], None, None)
    with pytest.raises(ValueError, match="小局 ID 重复"):
        batch.Batch.create("duplicate", [a, b.model_copy(update={"source": a.source})], ["dual"], None, None)
    before = batch.Batch.create("before", [a], ["single"], None, None)
    after = batch.Batch.create("after", [released], ["single"], None, None)
    for run in (before, after):
        run.results = {"1": {"single": batch.Result.interrupted("single")}}
    with pytest.raises(ValueError, match="题面"):
        report.groups(before, after, arm="single")


def test_preview_and_replay_do_not_read_credentials(monkeypatch, capsys):
    monkeypatch.setattr(store, "current", lambda: pytest.fail("不应访问凭据"))
    main(["--league", "20250003", "--all-turns"])
    text = capsys.readouterr().out
    assert "跨届补充检验" in text and LEAGUE_START["20250003"] in text and "60 次请求" in text
    for args in (["--league", "20260002"], ["--league", "20260003", "--run", "example"],
                 ["--league", "20260003", "--compare", "a", "b"]):
        with pytest.raises(SystemExit):
            main(args)


@pytest.mark.parametrize("cutoff", ["2025-02-12", "2026-01-14", "2026-10-02"])
def test_rolling_evidence_matches_sql_days_and_pick_counts(cutoff):
    from datetime import date

    from bpmind.history.advice import season

    with closing(dataset.connect()) as db:
        rows = db.execute("""
            SELECT julianday(?) - julianday(date(m.start_time)), l.hero_id, COUNT(*)
            FROM matches m JOIN games g USING(match_key) JOIN lineups l USING(game_key)
            WHERE date(m.start_time) >= date(?, '-90 day') AND date(m.end_time) < ?
              AND datetime(m.end_time) > datetime(m.start_time) AND g.order_status='turn_ranges'
            GROUP BY date(m.start_time), l.hero_id
        """, (cutoff, cutoff, cutoff)).fetchall()
    data = season(date.fromisoformat(cutoff))
    assert (date.fromisoformat(cutoff) - data.start).days == 90
    observed = Counter((age, key[1]) for key, ages in data.ages.items() if key[0] == "pick" for age in ages)
    assert observed == {(days, hero): n for days, hero, n in rows}
    assert sum(observed.values()) == 10 * data.games
    assert all(1 <= d <= 90 for ages in data.ages.values() for d in ages)
