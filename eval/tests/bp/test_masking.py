"""遮盖后不能从实际使用或分路中取候选。"""

from contextlib import closing

from kpl_core.dataset import connect

from eval.bp.masking import masks, pool
from eval.bp.structure import LANES
from eval.datasets.cohorts import cohorts


def test_visible_sets_and_series_depletion():
    evidence = {str(i + 1): {lane: 1} for i, lane in enumerate(LANES)}
    for h in ("6", "7", "581", "582"):
        evidence[h] = {LANES[-1]: 1}
    allied = ("1", "2", "3", "4")
    choices = pool(allied, ("8", "9", "10", "11", "12"), ("6", "581"), {"5"}, evidence)
    assert choices == ("7", "582")
    assert pool(allied, ("8", "9", "10", "11", "583"), ("6",), {"5"}, evidence) == ("7",)
    assert pool(("0", "2", "3", "4"), tuple("56789"), (), set(), evidence) is None


def test_each_mask_is_accounted_for_with_no_answer_in_the_visible_nine():
    with closing(connect()) as db:
        for b in cohorts(db, "development"):
            questions = list(masks(db, b))
            assert len(questions) == 10 * len(b.target)
            for q in questions:
                assert q.hidden not in q.board.allies + q.board.enemies
                if q.reason is None:
                    assert q.hidden in q.board.choices and len(q.board.choices) > 1
