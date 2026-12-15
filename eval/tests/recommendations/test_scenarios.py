"""模拟只使用已呈现的动作与短期参考信息。"""

import json
import sqlite3
from contextlib import closing

import pytest

from bpmind.draft.rules import TURNS, blocked_by_pick
from bpmind.services.analysis import AnalysisRequest
from kpl_core.dataset import connect

from eval.datasets.records import Draft
from eval.recommendations.scenarios import occupied, scenarios, simulated, valid_list


def test_side_and_turn_do_not_depend_on_source_order():
    # 在合成局面里，一种元流形态已禁，另一种稍后可以选取。
    fake = Draft((("581", "2", "3", "4", "5"), tuple("67890")),
                 (("582", "10", "11", "12", "13"), ("14", "15", "16", "17", "18")))
    actions = simulated("example", fake)
    assert actions.index("582") < actions.index("581")
    assert simulated("example", Draft(tuple(p[::-1] for p in fake.picks), fake.bans)) == actions
    with pytest.raises(ValueError, match="形态"):
        occupied(("1", "2", "3", "4", "581", "582"))


def test_current_outcome_hero_associations_and_hidden_name_cannot_change_a_request():
    with closing(connect()) as db, closing(sqlite3.connect(":memory:")) as copy:
        db.backup(copy)
        copy.row_factory = sqlite3.Row
        first = next(scenarios(db, "development"))
        gid = first.game.id
        visible = [action.hero_id for action in first.context.history]
        changed = copy.execute("""
            UPDATE bp_actions SET hero_name='hidden' WHERE game_id=?
            AND hero_id NOT IN (SELECT value FROM json_each(?))
        """, (gid, json.dumps(visible)))
        assert changed.rowcount == 1
        copy.execute("UPDATE lineups SET position_name=NULL, player_name='private' WHERE game_id=?", (gid,))
        copy.execute("UPDATE games SET win_camp=3-win_camp WHERE game_id=?", (gid,))
        assert next(scenarios(copy, "development")) == first


@pytest.mark.parametrize("turn", [16, 18, 20])
def test_visible_state_is_provider_safe_and_respects_usage(turn):
    with closing(connect()) as db:
        rows = list(scenarios(db, "development", turn))
        assert len(rows) == 129
        for row in rows:
            ctx = row.context
            request = AnalysisRequest(context=ctx, recommendations=True, winEstimate=False)
            assert ctx.turn == turn and (("blue", "red").index(ctx.side) + 1, ctx.kind) == TURNS[turn - 1]
            assert ctx.bp_reference is None and row.game.id not in request.model_dump_json()
            played = occupied(tuple(a.hero_id for a in ctx.history))
            assert not set(row.frequency).intersection(played)
            assert set(row.frequency) == {h.id for h in ctx.legal_heroes}
            team = row.game.blue if turn == 18 else row.game.red
            for hero, in db.execute("""
                SELECT hero_id FROM games JOIN bp_actions USING(game_id)
                WHERE match_id=? AND game_number<? AND action='pick'
                AND CASE camp WHEN 1 THEN blue_team_id ELSE red_team_id END=?
            """, (row.game.match, row.game.number, team)):
                assert not blocked_by_pick(hero).intersection(row.frequency)


def test_recommendations_must_be_distinct_and_in_scope():
    assert valid_list(["1", "2"], {"1", "2"})
    assert not valid_list(["1", "2", "1"], {"1", "2", "3"})
    assert not valid_list(["1", "2", "3"], {"1", "2", "4"})
