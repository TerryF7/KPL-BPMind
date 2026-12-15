"""已知五人身份和赛前公开字段的边界。"""

import sqlite3
from contextlib import closing
from dataclasses import replace

import pytest

from kpl_core.dataset import connect

from eval.datasets import records
from eval.datasets.cohorts import cohorts
from eval.shared.estimates import interval


def test_same_nickname_is_scoped_by_team_and_not_by_side():
    with closing(connect()) as db:
        group, = cohorts(db, "finals")
        records.verify_public(db, group)
        counts = records.roster_coverage(db, group)
        assert len(counts) == 70 and sum(counts) == 345
        game = group.target[0]
        anonymized = replace(game, blue="unseen", red="other")
        assert records.roster_coverage(db, replace(group, target=(anonymized,))) == [0, 0]


def test_reference_data_tampering_fails_and_players_do_not_expose_current_choices():
    with closing(connect()) as db, closing(sqlite3.connect(":memory:")) as copy:
        db.backup(copy)
        copy.row_factory = sqlite3.Row
        group, = cohorts(db, "finals")
        game = group.target[0]
        current = records.squads(db, game)
        copy.execute("UPDATE lineups SET position_name=NULL WHERE game_id=?", (game.id,))
        assert records.squads(copy, game) == current
        gid = group.reference[0].id
        copy.execute("UPDATE games SET win_camp=3-win_camp WHERE game_id=?", (gid,))
        with pytest.raises(ValueError, match="战报核对版本"):
            records.verify_public(copy, group)


def test_uncertainty_needs_distinct_series_and_preserves_pairing():
    assert interval([])["mean"] is None
    assert interval([("m", 1), ("m", -1)])["ci95"] is None
    equal = interval([("m", 0), ("n", 0), ("n", 0)])
    assert equal["mean"] == 0 and equal["ci95"] == [0, 0]
