"""在正式留出集的模拟前缀上，用独立最大匹配核对本地助手的可行集合。"""

from contextlib import closing

import pytest

from bpmind.draft.lanes import fitting_choices, side_gaps
from kpl_core.dataset import connect

from eval.recommendations.options import finishers, pairs
from eval.recommendations.scenarios import scenarios


@pytest.mark.parametrize("turn", [18, 20])
def test_local_options_match_independent_lane_assignment(turn):
    assessed = 0
    with closing(connect()) as db:
        for case in scenarios(db, "finals", turn=turn):
            ctx = case.context
            gaps = side_gaps(ctx, ctx.side)
            expected = pairs(ctx, ctx.side) if turn == 18 else finishers(ctx)
            if expected is None:
                assert gaps in ("分路资料不足", "图鉴分路冲突")
                continue
            assert isinstance(gaps, list)
            if turn == 18:
                choices = {frozenset((a, b)) for a, partners in expected.items() for b in partners}
            else:
                choices = {frozenset((a,)) for a in expected}
            results = [frozenset(hero.id for hero, _ in choice) for choice in fitting_choices(ctx, gaps)]
            assert set(results) == choices and len(results) == len(choices)
            assessed += 1
    assert assessed > 0
