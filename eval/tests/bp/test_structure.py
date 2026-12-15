"""阵容互换、跨局消耗、合成位置冲突和随机对照。"""

import sqlite3
from contextlib import closing
from itertools import islice, permutations

import pytest

from kpl_core.dataset import connect

from eval.bp.structure import LANES, alternatives, assign, comparisons, compatibility, lane_reference, states
from eval.datasets.cohorts import cohorts


def test_flexible_hero_can_move_to_release_a_single_lane():
    counts = {str(i): {lane: 1} for i, lane in enumerate(LANES)}
    counts["0"][LANES[1]] = 4
    for order in permutations("01234"):
        assert assign(order, counts).status == "covered"
    with pytest.raises(ValueError):
        assign("0012", counts)


def test_a_missing_record_cannot_mask_a_known_conflict():
    counts = {"a": {"中路": 2}, "b": {"中路": 1}}
    partial = assign("acd", counts)
    assert partial.status == "incomplete" and partial.missing == 2
    conflict = assign("abc", counts)
    assert conflict.status == "conflict" and conflict.deficit == 1 and conflict.missing == 1
    assert compatibility(("abcde", "fghij"), counts) is None


def test_swapping_sides_or_reordering_lane_evidence_cannot_change_deficit():
    counts = {str(i): {LANES[i % 5]: 1} for i in range(8)}
    picks = ("01534", "62789")
    assert compatibility(picks, counts) == compatibility(picks[::-1], counts) == -2
    assert compatibility(("01234", "56789"), counts) == 0


def test_scrambling_roles_does_not_change_the_evaluable_population():
    with closing(connect()) as db:
        batch = cohorts(db, "development")[0]
        correct, _ = comparisons(db, batch, compatibility)
        scrambled, _ = comparisons(db, batch, compatibility, shuffle=Reverse())
        assert [(r["game"], r["scorable"]) for r in correct] == [
            (r["game"], r["scorable"]) for r in scrambled]
        assert any(a["actual"] != b["actual"] for a, b in zip(correct, scrambled, strict=True))


class Reverse:
    @staticmethod
    def shuffle(values):
        values.reverse()


def test_swaps_preserve_the_ten_and_avoid_previous_picks():
    picks = (tuple("abcde"), tuple("fghij"))
    options = list(alternatives(picks, ({"f", "g"}, {"e"})))
    assert len(options) == 12
    for left, right, (blue, red) in options:
        assert set(blue + red) == set("abcdefghij")
        assert right in blue and left in red
        assert "e" in blue and {"f", "g"} <= set(red)


def test_current_global_usage_belongs_to_team_across_swaps():
    with closing(connect()) as db:
        group, = cohorts(db, "finals")
        first = list(islice(states(db, group), 5))
        records = {}
        for game, draft, used in first:
            for i, team in enumerate((game.blue, game.red)):
                assert records.setdefault(team, set()) <= used[i]
                records[team].update(draft.picks[i])
        assert len(records) == 2


def test_target_roles_are_never_used_to_build_reference():
    with closing(connect()) as db, closing(sqlite3.connect(":memory:")) as copy:
        db.backup(copy)
        copy.row_factory = sqlite3.Row
        group = cohorts(db, "development")[0]
        copy.executemany("UPDATE lineups SET position_name=NULL WHERE game_id=?", [(g.id,) for g in group.target])
        assert lane_reference(copy, group) == lane_reference(db, group)
