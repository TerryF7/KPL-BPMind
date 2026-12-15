"""模拟末禁与第四选的双方选择空间、最坏回复和形态规则。"""

from contextlib import closing
from types import SimpleNamespace

from kpl_core.dataset import connect

from eval.bp.structure import states
from eval.datasets.cohorts import cohorts
from eval.recommendations.endgame import Board, Point, dominates, evaluate, gaps, points, score
from eval.recommendations.options import alternatives, graphs, responses
from eval.recommendations.responses import Reply
from eval.recommendations.scenarios import occupied, scenarios


def test_blue_replies_respect_red_first_pick_and_shared_forms():
    red = {"1": {"2", "3"}, "4": {"2", "583", "6"}}
    blue = {"1": {"2"}, "2": {"1", "3", "581"}, "3": {"2"}, "581": {"2"}}
    outcomes = responses(red, blue)
    assert outcomes["1"].replies == 2 and outcomes["1"].worst == 0
    assert outcomes["4"].replies == 3 and outcomes["4"].worst == 1
    assert responses({"581": {"3"}}, {"582": {"2"}, "2": {"582"}}) == {}


def test_pre_pick_blue_pool_uses_its_own_previous_games():
    with closing(connect()) as db:
        cases = list(scenarios(db, "development", turn=17))
        usage = {g.id: used for batch in cohorts(db, "development") for g, _, used in states(db, batch)}
        differences = 0
        for case in cases:
            ctx = case.context
            assert ctx.turn == 17 and ctx.side == "red" and ctx.kind == "pick"
            taken = occupied([a.hero_id for a in ctx.history])
            blue = {h.id for h in case.opposing_pool}
            red = set(case.frequency)
            before = usage[case.game.id]
            assert not blue & (taken | before[0])
            assert not red & (taken | before[1])
            assert red - blue <= before[0] and blue - red <= before[1]
            differences += int(red != blue)
        assert differences > 0


def test_current_partners_can_be_taken_and_failed_answers_keep_the_same_denominator(monkeypatch):
    # 合成图中，两个首选各有三个搭档，蓝方能同时拿走热门英雄的两个搭档。
    red = {"1": {"3", "4", "5"}, "2": {"5", "6", "7"}}
    blue = {"3": {"4"}, "4": {"3"}}
    case = SimpleNamespace(context=SimpleNamespace(turn=17), frequency={"1": 10, "2": 1},
                           game=SimpleNamespace(id="g", match="m"))
    board = Board(case, red, blue, responses(red, blue))
    assert board.baseline() == board.outcome("1") == 1
    assert board.outcome("2") == 3 and board.outcome("6") == 0
    monkeypatch.setattr("eval.recommendations.endgame.key", lambda t: t.label)
    name = board.task().label
    best = {name: Reply(status="ok", ids=["2", "1"], ms=1)}
    failure = {name: Reply(status="invalid", ids=[], ms=1)}
    assert evaluate([board], best)[0] == [(1, 3)]
    rows, frontier = evaluate([board], failure)
    assert rows == [(1, None)]
    assert frontier[0]["valid"] == frontier[0]["delivered"] == 0


def test_two_gaps_need_not_have_the_same_witness():
    choices = {"1": Point(4, 4), "2": Point(3, 7), "3": Point(3, 4), "4": Point(3, 4)}
    assert gaps(choices.values(), choices["3"]) == (1, 3)
    assert not dominates(choices["1"], choices["2"])
    assert not dominates(choices["3"], choices["4"])
    assert dominates(choices["1"], choices["3"])
    assert not any(p.held == 4 and p.denied == 7 for p in choices.values())
    assert score(choices, Reply(status="ok", ids=["3", "1", "2"], ms=4))["better_listed"] == 1
    assert score(choices, Reply(status="ok", ids=["9", "2", "3"], ms=4))["viable"] == 0
    assert score(choices, Reply(status="invalid", ids=[], ms=1)) == {"delivered": 0, "valid": 0}


def test_frontier_matches_exhaustive_pair_comparisons():
    with closing(connect()) as db:
        for turn in (16, 17):
            counted = 0
            for c in scenarios(db, "development", turn=turn):
                table = points(*graphs(c), turn)
                if not table:
                    continue
                counted += 1
                for point in table.values():
                    efficient = not any(dominates(other, point) for other in table.values())
                    assert (gaps(table.values(), point) == (0, 0)) == efficient
                if counted == 5:
                    break
            assert counted == 5


def test_ban_only_removes_one_form_and_pick_closes_all_forms():
    red = {"581": {"2"}, "2": {"581", "582"}, "582": {"2"}}
    blue = {"581": {"3"}, "582": {"4"}, "3": {"581", "4"}, "4": {"582", "3"}}
    ban, pick = (alternatives(red, blue, turn) for turn in (16, 17))
    assert len(ban["581"].keep) == 2 and len(ban["581"].deny) == 1
    assert len(pick["581"].deny) == 2 and pick["581"].keep == {"2"}
    assert ban["2"].deny == {("2", "581"), ("2", "582")} and not pick["2"].deny


def test_final_ban_and_next_pick_use_separate_pools():
    with closing(connect()) as db:
        boards = list(scenarios(db, "development", turn=16))
        usage = {g.id: used for b in cohorts(db, "development") for g, _, used in states(db, b)}
    assert len(boards) == 129
    differs = False
    for c in boards:
        seen = occupied([a.hero_id for a in c.context.history])
        blue, red = {h.id for h in c.opposing_pool}, set(c.frequency)
        prior = usage[c.game.id]
        assert not (blue & (seen | prior[0]) or red & (seen | prior[1]))
        assert red - blue <= prior[0] and blue - red <= prior[1]
        differs |= red != blue
    assert differs
